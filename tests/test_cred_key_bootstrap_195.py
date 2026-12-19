"""Credential-encryption key bootstrap (#195, PartyFact spec §6.5, §4 prerequisite 6).

The app service principal keeps the AEAD key in its own secret scope: created and generated on
first boot, read (never regenerated) after that. A bound ``codaf-cred-key`` resource wins; with
neither, boot stops in an admin-error state. The secrets API is a fake here; the advisory lock
that serialises two booting instances is real Postgres.
"""

from __future__ import annotations

import asyncio
import logging

import psycopg
import pytest

from codaf.auth.cred_key import (
    APP_KEY_ID,
    CRED_KEY_RESOURCE,
    CredKeyUnavailableError,
    SecretForbidden,
    SecretNotFound,
    postgres_advisory_lock,
    resolve_cred_key,
)
from codaf.auth.cred_store import derive_keyring

APP = "codaf"
SCOPE = f"partyfact-{APP}"


class FakeSecrets:
    """In-memory Secrets + Apps API with the failure modes the resolver handles."""

    def __init__(
        self,
        store: dict[str, dict[str, bytes]] | None = None,
        *,
        bound: tuple[str, str] | None = None,
        can_create: bool = True,
        read_error: Exception | None = None,
        delay_s: float = 0.0,
    ) -> None:
        self.store = {} if store is None else store
        self.bound = bound
        self.can_create = can_create
        self.read_error = read_error
        self.delay_s = delay_s
        self.puts: list[tuple[str, str]] = []
        self.created: list[str] = []

    async def bound_resource(self, resource_name: str) -> tuple[str, str] | None:
        assert resource_name == CRED_KEY_RESOURCE
        return self.bound

    async def get_secret(self, scope: str, key: str) -> bytes:
        await asyncio.sleep(self.delay_s)
        if self.read_error is not None and scope == SCOPE:
            raise self.read_error
        try:
            return self.store[scope][key]
        except KeyError:
            raise SecretNotFound(f"{scope}/{key}") from None

    async def create_scope(self, scope: str) -> None:
        if not self.can_create:
            raise SecretForbidden("403 PERMISSION_DENIED")
        self.created.append(scope)
        self.store.setdefault(scope, {})

    async def put_secret(self, scope: str, key: str, value: bytes) -> None:
        await asyncio.sleep(self.delay_s)  # widen the check-then-put window for the race test
        self.puts.append((scope, key))
        self.store[scope][key] = value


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
