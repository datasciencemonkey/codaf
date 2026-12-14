"""TDD tests for Issue #41: HKDF keyring, Lakebase SP OAuth, TLS verify-full, grants & row HMAC."""

from __future__ import annotations

import hashlib

import httpx
import psycopg
import pytest

from codaf.auth.cred_store import (
    EncryptedCredentialStore,
    RowIntegrityError,
    derive_keyring,
)
from codaf.config import ConfigurationError, load_settings
from codaf.db.lakebase import (
    LakebaseOAuthCredentialProvider,
    enforce_tls_conninfo,
    redact_dsn,
)
from codaf.db.migrations import apply_and_verify_grants, run_migrations
from codaf.db.webauthn_store import PostgresWebAuthnStore
from codaf.genie.client import GenieOneClient
from codaf.protocols import FakeCredentialBroker, WebAuthnCredential
from codaf.runtime import bootstrap_runtime


async def test_hkdf_multi_key_ring_rotates_and_decrypts_legacy_rows(
    db_conn: psycopg.AsyncConnection,
) -> None:
    # HKDF output must differ from bare SHA-256
    active_v1, aead_v1, hmac_v1 = derive_keyring("v1:secret-alpha")
    assert active_v1 == "v1"
    assert len(aead_v1["v1"]) == 32
    assert aead_v1["v1"] != hashlib.sha256(b"secret-alpha").digest()
    assert hmac_v1["v1"] != aead_v1["v1"]

    store_v1 = EncryptedCredentialStore(db_conn, active_key_id=active_v1, keys=aead_v1)
    await store_v1.save("databricks_oauth", {"access_token": "tok-1"})

    # Rotate to v2 while retaining v1 for reading existing ciphertext
    active_v2, aead_v2, _ = derive_keyring("v2:secret-beta,v1:secret-alpha")
    assert active_v2 == "v2"
    store_v2 = EncryptedCredentialStore(db_conn, active_key_id=active_v2, keys=aead_v2)

    loaded, ver = await store_v2.load("databricks_oauth")
    assert ver == 1
    assert loaded == {"access_token": "tok-1"}

    # Re-saving upgrades row to key_id='v2'
    await store_v2.save("databricks_oauth", {"access_token": "tok-2"})
    cur = await db_conn.execute(
        "SELECT key_id FROM codaf.credentials WHERE key = 'databricks_oauth'"
    )
    row = await cur.fetchone()
    assert row is not None and row[0] == "v2"


async def test_lakebase_sp_oauth_provider_tls_verify_full_and_redacted_repr(
    pg_dsn: str,
) -> None:
    # Remote prod DSN enforces sslmode=verify-full and rejects weak sslmodes
    hardened = enforce_tls_conninfo(
        "host=lakebase.cloud.databricks.com port=5432 dbname=databricks_postgres user=sp",
        dev_mode=False,
    )
    assert "sslmode=verify-full" in hardened

    with pytest.raises(ConfigurationError, match="verify-full"):
        enforce_tls_conninfo(
            "host=lakebase.cloud.databricks.com dbname=db user=sp sslmode=disable",
            dev_mode=False,
        )
    with pytest.raises(ConfigurationError, match="verify-full"):
        enforce_tls_conninfo(
            "host=lakebase.cloud.databricks.com dbname=db user=sp sslmode=require",
            dev_mode=False,
        )

    # Loopback / local embedded Postgres is permitted without verify-full
    local = enforce_tls_conninfo(pg_dsn, dev_mode=False)
    assert local

    # Redact passwords from DSN and verify repr(runtime) never leaks secret
    from psycopg.conninfo import make_conninfo

    sample_dsn = make_conninfo(
        host="lakebase.example", port="5432", dbname="db", user="sp", password="sample-value"
    )
    redacted = redact_dsn(sample_dsn)
    assert "sample-value" not in redacted
    assert "***" in redacted

    # SP OAuth credential refresh provider caches and refreshes before expiry
    now = 1_700_000_000.0
    calls = 0

    def handler(req: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        assert "client_credentials" in req.content.decode("utf-8")
        return httpx.Response(
            200,
            json={"access_token": f"sp-lakebase-tok-{calls}", "expires_in": 300},
        )

    provider = LakebaseOAuthCredentialProvider(
        workspace_host="https://ws.cloud.databricks.com",
        client_id="sp-client-id",
        client_secret="sp-client-secret",
        transport=httpx.MockTransport(handler),
        clock=lambda: now,
    )
    assert "sp-client-secret" not in repr(provider)
    t1 = await provider.get_password()
    t2 = await provider.get_password()
    assert t1 == "sp-lakebase-tok-1" and t2 == t1 and calls == 1
    now += 280.0
    t3 = await provider.get_password()
    assert t3 == "sp-lakebase-tok-2" and calls == 2

    # BootstrappedRuntime repr redacts password
    settings = load_settings(
        {
            "CODAF_DEV_MODE": "true",
            "CODAF_OWNER_USER": "owner-42",
        }
    )
    async with bootstrap_runtime(settings, dsn=pg_dsn, cred_key="v1:top-secret-cred-key") as rt:
        r_str = repr(rt)
        assert "top-secret-cred-key" not in r_str


async def test_apply_and_verify_grants_enforces_app_sp_only_on_real_postgres(
    db_conn: psycopg.AsyncConnection,
) -> None:
    await run_migrations(db_conn)
    role = "codaf_test_sp_role"
    await db_conn.execute(
        """
        DO $$
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'codaf_test_sp_role') THEN
                CREATE ROLE "codaf_test_sp_role" NOLOGIN;
            END IF;
        END $$;
        """
    )
    summary = await apply_and_verify_grants(db_conn, role)
    assert summary["app_sp_role"] == role
    assert summary["public_table_grants"] == 0
    assert summary["sp_tables_verified"] >= 14


async def test_row_hmac_detects_tampering_on_webauthn_credentials_and_mcp_approvals(
    db_conn: psycopg.AsyncConnection,
) -> None:
    _, _, hmac_ring = derive_keyring("v1:hmac-test-secret")
    hmac_key = hmac_ring["v1"]

    # 1. WebAuthn credentials HMAC integrity
    store = PostgresWebAuthnStore(db_conn, hmac_key=hmac_key)
    await store.save_credential(
        WebAuthnCredential(
            cred_id="cred-hmac-1",
            owner_user="owner-42",
            public_key_pem=b"-----BEGIN PUBLIC KEY-----\nTEST\n-----END PUBLIC KEY-----\n",
            sign_count=0,
        )
    )
    fetched = await store.get_credential("cred-hmac-1")
    assert fetched is not None and fetched.owner_user == "owner-42"

    # Direct DB tampering of public_key MUST raise RowIntegrityError
    await db_conn.execute(
        "UPDATE codaf.webauthn_credentials SET public_key = %s WHERE cred_id = %s",
        (b"-----BEGIN PUBLIC KEY-----\nEVIL\n-----END PUBLIC KEY-----\n", "cred-hmac-1"),
    )
    with pytest.raises(RowIntegrityError, match="HMAC"):
        await store.get_credential("cred-hmac-1")

    # 2. MCP write approvals HMAC integrity
    genie = GenieOneClient(
        conn=db_conn,
        workspace_host="https://ws.cloud.databricks.com",
        broker=FakeCredentialBroker(),
        hmac_key=hmac_key,
    )
    req = await genie.invoke_tool(
        tool_name="create_ticket",
        arguments={"title": "Safe title"},
        team_id="t1",
        owner_user="owner-42",
        factory_id="f1",
    )
    # Tamper tool_name in Postgres directly
    await db_conn.execute(
        "UPDATE codaf.mcp_write_approvals SET tool_name = 'drop_table' WHERE approval_id = %s",
        (req["approval_id"],),
    )
    with pytest.raises(RowIntegrityError, match="HMAC"):
        await genie.approve_and_execute_write(
            approval_id=req["approval_id"],
            approver="owner-42",
            fresh_obo_token="obo-tok",
            expected_args_sha256=req["args_sha256"],
        )
