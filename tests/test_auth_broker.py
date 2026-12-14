"""TDD tests for AEAD cred_store (key_id, no GitHub keys) and DB-serialized CredentialBroker."""

from __future__ import annotations

import asyncio
import json

import httpx
import psycopg
import pytest
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from codaf.auth.broker import (
    AuthState,
    DatabricksCredentialBroker,
    OAuthTokenBundle,
    compute_auth_state,
)
from codaf.auth.cred_store import CredentialStoreError, EncryptedCredentialStore


def _gen_key() -> bytes:
    return AESGCM.generate_key(bit_length=256)


async def test_encrypted_cred_store_supports_key_rotation_and_rejects_github_keys(
    db_conn: psycopg.AsyncConnection,
) -> None:
    k1 = _gen_key()
    k2 = _gen_key()
    store_v1 = EncryptedCredentialStore(db_conn, active_key_id="k1", keys={"k1": k1})

    # GitHub keys are STRICTLY rejected from Lakebase codaf.credentials
    for forbidden in ("github", "gh_token", "github_oauth", "GH_TOKEN"):
        with pytest.raises(CredentialStoreError, match="GitHub"):
            await store_v1.save(forbidden, {"token": "nope"})

    v = await store_v1.save("databricks_oauth", {"access_token": "a1", "refresh_token": "r1"})
    assert v == 1

    # Key rotation: store with active k2 + old k1 can decrypt k1 ciphertext and re-encrypt under k2
    store_v2 = EncryptedCredentialStore(db_conn, active_key_id="k2", keys={"k1": k1, "k2": k2})
    loaded, ver = await store_v2.load("databricks_oauth")
    assert loaded == {"access_token": "a1", "refresh_token": "r1"}
    assert ver == 1

    v2 = await store_v2.save(
        "databricks_oauth",
        {"access_token": "a2", "refresh_token": "r2"},
        expected_version=1,
    )
    assert v2 == 2


def test_expiry_warning_fires_at_t_minus_wall_clock_plus_2h() -> None:
    # With 4h (14400s) max wall-clock limit, warning fires at T-6h (21600s)!
    assert (
        compute_auth_state(
            has_session=True,
            remaining_ttl_seconds=22000,
            max_wall_clock_seconds=14400,
        )
        is AuthState.RUNNING
    )
    assert (
        compute_auth_state(
            has_session=True,
            remaining_ttl_seconds=21599,
            max_wall_clock_seconds=14400,
        )
        is AuthState.EXPIRING_SOON
    )
    assert (
        compute_auth_state(
            has_session=True,
            remaining_ttl_seconds=0,
            max_wall_clock_seconds=14400,
        )
        is AuthState.PAUSED_AUTH
    )
    assert (
        compute_auth_state(
            has_session=False,
            remaining_ttl_seconds=0,
            max_wall_clock_seconds=14400,
            obo_available=True,
        )
        is AuthState.INTERACTIVE_OBO_ONLY
    )


async def test_broker_serializes_concurrent_refreshes_and_handles_invalid_grant_backoff(
    pg_dsn: str,
    db_conn: psycopg.AsyncConnection,
) -> None:
    key = _gen_key()
    now = 1_000_000.0
    refresh_calls = 0

    def idp_handler(request: httpx.Request) -> httpx.Response:
        nonlocal refresh_calls
        refresh_calls += 1
        return httpx.Response(
            200,
            json={
                "access_token": f"fresh-tok-{refresh_calls}",
                "refresh_token": f"rot-ref-{refresh_calls}",
                "expires_in": 3600,
            },
        )

    store = EncryptedCredentialStore(db_conn, active_key_id="k1", keys={"k1": key})
    initial = OAuthTokenBundle(
        access_token="expired-tok",
        refresh_token="ref-0",
        access_expires_at=now - 10,
        session_expires_at=now + 80_000,
    )
    await store.save("databricks_oauth", initial.to_dict())

    # Two concurrent callers using separate Postgres connections -> SELECT FOR UPDATE serializes!
    async def caller() -> str:
        async with await psycopg.AsyncConnection.connect(pg_dsn, autocommit=True) as c:
            s = EncryptedCredentialStore(c, active_key_id="k1", keys={"k1": key})
            broker = DatabricksCredentialBroker(
                conn=c,
                cred_store=s,
                token_endpoint="https://ws.cloud.databricks.com/oidc/v1/token",
                client_id="codaf-custom-oauth-app",
                transport=httpx.MockTransport(idp_handler),
                clock=lambda: now,
            )
            return await broker.get_access_token()

    toks = await asyncio.gather(caller(), caller())
    assert toks == ["fresh-tok-1", "fresh-tok-1"]
    assert refresh_calls == 1

    # invalid_grant re-reads DB before transitioning to PAUSED_AUTH
    def invalid_grant_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json={"error": "invalid_grant"})

    now += 4000.0
    broker_bad = DatabricksCredentialBroker(
        conn=db_conn,
        cred_store=store,
        token_endpoint="https://ws.cloud.databricks.com/oidc/v1/token",
        client_id="codaf-custom-oauth-app",
        transport=httpx.MockTransport(invalid_grant_handler),
        clock=lambda: now,
        invalid_grant_backoff_seconds=0.01,
    )
    with pytest.raises(RuntimeError, match="PAUSED_AUTH"):
        await broker_bad.get_access_token()
    assert await broker_bad.auth_state() == AuthState.PAUSED_AUTH.value


async def test_broker_retains_rotated_token_in_memory_when_db_write_fails(
    db_conn: psycopg.AsyncConnection,
) -> None:
    key = _gen_key()
    now = 2_000_000.0

    class FlakySaveStore(EncryptedCredentialStore):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.fail_next_save = False

        async def save(self, key_name: str, payload: dict, *, expected_version: int | None = None):
            if self.fail_next_save:
                self.fail_next_save = False
                raise OSError("transient Lakebase write blip")
            return await super().save(key_name, payload, expected_version=expected_version)

    store = FlakySaveStore(db_conn, active_key_id="k1", keys={"k1": key})
    await store.save(
        "databricks_oauth",
        OAuthTokenBundle(
            access_token="old",
            refresh_token="r0",
            access_expires_at=now - 5,
            session_expires_at=now + 50_000,
        ).to_dict(),
    )
    store.fail_next_save = True

    def idp_ok(request: httpx.Request) -> httpx.Response:
        body = request.content.decode("utf-8")
        assert "refresh_token=r0" in body or json.loads(body).get("refresh_token") == "r0"
        return httpx.Response(
            200,
            json={"access_token": "precious-new-tok", "refresh_token": "r1", "expires_in": 3600},
        )

    broker = DatabricksCredentialBroker(
        conn=db_conn,
        cred_store=store,
        token_endpoint="https://ws.cloud.databricks.com/oidc/v1/token",
        client_id="codaf-custom-oauth-app",
        transport=httpx.MockTransport(idp_ok),
        clock=lambda: now,
    )
    # Must NOT discard the rotated token on transient DB write failure; retries & succeeds!
    tok = await broker.get_access_token()
    assert tok == "precious-new-tok"
    persisted, _ = await store.load("databricks_oauth")
    assert persisted is not None and persisted["refresh_token"] == "r1"
