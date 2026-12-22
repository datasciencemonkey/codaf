"""Credential-encryption key bootstrap (#195, PartyFact spec §6.5, §4 prerequisite 6).

The app service principal keeps the AEAD key in its own secret scope: created and generated on
first boot, read (never regenerated) after that. A bound ``codaf-cred-key`` resource wins; with
neither, boot stops in an admin-error state. The secrets API is a fake here; the advisory lock
that serialises two booting instances is real Postgres.
"""

from __future__ import annotations

import asyncio
import logging
import time
from types import SimpleNamespace

import psycopg
import pytest
from tests.cred_key_support import APP, SCOPE, FakeSecrets

from codaf.auth.cred_key import (
    APP_KEY_ID,
    CRED_KEY_RESOURCE,
    CredKeyUnavailableError,
    SecretForbidden,
    postgres_advisory_lock,
    resolve_cred_key,
)
from codaf.auth.cred_store import derive_csrf_secret, derive_key_checks, derive_keyring


async def _resolve(backend: FakeSecrets, **kwargs):
    kwargs.setdefault("env", {})
    return await resolve_cred_key(app_name=APP, backend=backend, **kwargs)


async def test_first_boot_generates_the_key_once_and_later_boots_read_it(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    backend = FakeSecrets()
    first = await _resolve(backend)
    assert first.source == "app_scope"
    assert backend.created == [SCOPE] and backend.puts == [(SCOPE, "cred-key")]
    stored = backend.store[SCOPE]["cred-key"]
    assert len(stored) == 32
    assert first.spec == f"{APP_KEY_ID}:{stored.hex()}"
    assert derive_keyring(first.spec)[0] == APP_KEY_ID

    again = await _resolve(FakeSecrets(backend.store))
    assert again.spec == first.spec and again.source == "app_scope"
    assert backend.puts == [(SCOPE, "cred-key")]  # read, never regenerated

    # The key never reaches a log line or a repr
    assert stored.hex() not in caplog.text and stored.hex() not in repr(first)


@pytest.mark.parametrize(
    "read_error",
    [SecretForbidden("403"), RuntimeError("503 TEMPORARILY_UNAVAILABLE")],
    ids=["forbidden", "transient"],
)
async def test_a_key_that_cannot_be_read_is_never_regenerated(read_error: Exception) -> None:
    """Only a positive 'not found' may create a key; anything else locks the install."""
    backend = FakeSecrets({SCOPE: {"cred-key": b"k" * 32}}, read_error=read_error)
    with pytest.raises(CredKeyUnavailableError) as info:
        await _resolve(backend, retry_delays_s=())
    assert backend.puts == [] and backend.created == []
    assert SCOPE in info.value.reason


async def test_a_malformed_stored_key_is_refused_not_overwritten() -> None:
    backend = FakeSecrets({SCOPE: {"cred-key": b"short"}})
    with pytest.raises(CredKeyUnavailableError) as info:
        await _resolve(backend)
    assert backend.puts == []
    assert "32-byte" in info.value.reason
    assert "short" not in info.value.reason


async def test_no_scope_permission_and_no_bound_secret_names_the_admin_prerequisite() -> None:
    backend = FakeSecrets(can_create=False)
    with pytest.raises(CredKeyUnavailableError) as info:
        await _resolve(backend)
    reason = info.value.reason
    assert CRED_KEY_RESOURCE in reason and SCOPE in reason and "admin" in reason
    assert backend.puts == []


async def test_a_bound_secret_resource_wins_and_keeps_the_app_scope_key_readable() -> None:
    """§6.5: a bound resource always wins; rows sealed under the app-scope key still open."""
    app_key = b"a" * 32
    backend = FakeSecrets(
        {"admin": {"k": b"v7:admin-chosen-secret"}, SCOPE: {"cred-key": app_key}},
        bound=("admin", "k"),
        can_create=False,
    )
    resolved = await _resolve(backend)
    assert resolved.source == "bound_resource"
    active, aead, _hmac = derive_keyring(resolved.spec)
    assert active == "v7" and set(aead) == {"v7", APP_KEY_ID}
    assert backend.created == [] and backend.puts == []


async def test_a_bound_secret_that_cannot_be_read_never_falls_back_to_another_key() -> None:
    backend = FakeSecrets(bound=("admin", "k"))  # bound, but the secret is missing
    with pytest.raises(CredKeyUnavailableError) as info:
        await _resolve(backend)
    assert CRED_KEY_RESOURCE in info.value.reason
    assert backend.created == [] and backend.puts == []


async def test_codaf_cred_key_env_wins_over_the_secrets_api() -> None:
    """A DAB deploy binds the resource and wires CODAF_CRED_KEY; nothing is created."""
    backend = FakeSecrets()
    resolved = await _resolve(backend, env={"CODAF_CRED_KEY": "v1:from-dab"})
    assert resolved.spec == "v1:from-dab" and resolved.source == "env"
    assert backend.created == [] and backend.puts == []


def test_the_csrf_secret_is_its_own_key_per_app() -> None:
    """#336: derived from the active key, never equal to a key Lakebase or the keyring holds."""
    ring = "pf1:" + "aa" * 32
    secret = derive_csrf_secret(ring, "codaf")
    _, aead, hmac_keys = derive_keyring(ring)
    others = {aead["pf1"].hex(), hmac_keys["pf1"].hex(), *derive_key_checks(ring).values()}
    assert secret not in others and "aa" * 32 not in secret
    assert derive_csrf_secret(ring + ",v0:older", "codaf") == secret  # only the active key
    # Two apps bound to one secret (the DAB targets' default scope) still get their own tokens
    assert derive_csrf_secret(ring, "codaf-dev") != secret


async def test_two_booting_workers_agree_on_one_key(pg_dsn: str) -> None:
    """Redeploy overlap: both see no key; the advisory lock lets exactly one generate it."""
    store: dict[str, dict[str, bytes]] = {}
    backends = [FakeSecrets(store, delay_s=0.05), FakeSecrets(store, delay_s=0.05)]
    async with (
        await psycopg.AsyncConnection.connect(pg_dsn, autocommit=True) as c1,
        await psycopg.AsyncConnection.connect(pg_dsn, autocommit=True) as c2,
    ):
        results = await asyncio.gather(
            _resolve(backends[0], lock=lambda: postgres_advisory_lock(c1)),
            _resolve(backends[1], lock=lambda: postgres_advisory_lock(c2)),
        )
    assert results[0].spec == results[1].spec
    assert sum(len(b.puts) for b in backends) == 1
    assert results[0].spec == f"{APP_KEY_ID}:{store[SCOPE]['cred-key'].hex()}"


async def test_an_unreadable_older_app_scope_key_locks_instead_of_being_dropped() -> None:
    """With an env or bound key winning, the app-scope key joins the ring or boot stops."""
    backend = FakeSecrets(
        {SCOPE: {"cred-key": b"a" * 32}}, read_error=RuntimeError("503 TEMPORARILY_UNAVAILABLE")
    )
    with pytest.raises(CredKeyUnavailableError):
        await _resolve(backend, env={"CODAF_CRED_KEY": "v1:from-dab"})


# --- The SDK adapter: what counts as "not found", and writes outlive the read timeout ---------


class _SdkSecrets:
    def __init__(self, get_error: Exception | None = None, put_delay_s: float = 0.0) -> None:
        self.get_error = get_error
        self.put_delay_s = put_delay_s
        self.stored: list[str] = []

    def get_secret(self, *, scope: str, key: str):
        if self.get_error is not None:
            raise self.get_error
        return SimpleNamespace(value=None)

    def put_secret(self, *, scope: str, key: str, bytes_value: str) -> None:
        time.sleep(self.put_delay_s)
        self.stored.append(key)


async def test_sdk_adapter_treats_only_resource_does_not_exist_as_absent() -> None:
    from databricks.sdk.errors import NotFound, ResourceDoesNotExist

    from codaf.auth.cred_key import SdkSecretsBackend, SecretNotFound

    def backend(err: Exception) -> SdkSecretsBackend:
        return SdkSecretsBackend(lambda: SimpleNamespace(secrets=_SdkSecrets(err)), "codaf")

    with pytest.raises(SecretNotFound):
        await backend(ResourceDoesNotExist("no such secret")).get_secret(SCOPE, "cred-key")
    with pytest.raises(NotFound) as other:  # e.g. ENDPOINT_NOT_FOUND from a proxy: not "absent"
        await backend(NotFound("endpoint not found")).get_secret(SCOPE, "cred-key")
    assert not isinstance(other.value, SecretNotFound)


async def test_sdk_adapter_waits_for_a_write_past_the_read_timeout() -> None:
    """A timed-out await must not release the creation lock while the write is in flight."""
    from codaf.auth.cred_key import SdkSecretsBackend

    sdk = _SdkSecrets(get_error=None, put_delay_s=0.3)
    backend = SdkSecretsBackend(
        lambda: SimpleNamespace(secrets=sdk), "codaf", read_timeout_s=0.05
    )
    await backend.put_secret(SCOPE, "cred-key", b"k" * 32)
    assert sdk.stored == ["cred-key"]


# --- The key check: a different key for data already sealed locks the install ---------------


async def test_a_changed_key_for_sealed_data_locks_the_install(
    db_conn: psycopg.AsyncConnection,
) -> None:
    from codaf.auth.cred_key import verify_key_checks

    await verify_key_checks(db_conn, "pf1:" + "aa" * 32)
    await verify_key_checks(db_conn, "pf1:" + "aa" * 32)  # same key: fine
    await verify_key_checks(db_conn, "v2:rotated,pf1:" + "aa" * 32)  # rotation keeps the old id
    for spec in ("pf1:" + "bb" * 32, "v2:rotated"):  # replaced, or the sealing key dropped
        with pytest.raises(CredKeyUnavailableError) as info:
            await verify_key_checks(db_conn, spec)
        assert "codaf.cred_key_checks" in info.value.reason and "pf1" in info.value.reason
    rows = await (await db_conn.execute("SELECT kcv FROM codaf.cred_key_checks")).fetchall()
    assert all("aa" * 32 not in r[0] for r in rows)  # a check value, never the key


async def test_two_instances_with_different_first_keys_cannot_both_boot(pg_dsn: str) -> None:
    from codaf.auth.cred_key import verify_key_checks
    from codaf.db.migrations import run_migrations

    async with (
        await psycopg.AsyncConnection.connect(pg_dsn, autocommit=True) as c1,
        await psycopg.AsyncConnection.connect(pg_dsn, autocommit=True) as c2,
    ):
        await c1.execute("DROP SCHEMA IF EXISTS codaf CASCADE")
        await run_migrations(c1)
        results = await asyncio.gather(
            verify_key_checks(c1, "pf1:" + "aa" * 32),
            verify_key_checks(c2, "pf1:" + "bb" * 32),
            return_exceptions=True,
        )
    assert sum(isinstance(r, CredKeyUnavailableError) for r in results) == 1, results
