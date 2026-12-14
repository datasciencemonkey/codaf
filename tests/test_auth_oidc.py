"""TDD tests for Databricks OIDC device-code wiring and ephemeral CLI token handoff (#15)."""

from __future__ import annotations

from pathlib import Path

import httpx
import psycopg
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from codaf.auth.cred_store import EncryptedCredentialStore
from codaf.auth.databricks_oidc import DatabricksDeviceCodeClient, build_ephemeral_cli_env


async def test_oidc_device_flow_persists_encrypted_and_writes_no_plaintext_cache(
    db_conn: psycopg.AsyncConnection,
    tmp_path: Path,
    monkeypatch,
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    polls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal polls
        u = str(request.url)
        if u.endswith("/.well-known/oauth-authorization-server"):
            return httpx.Response(
                200,
                json={
                    "device_authorization_endpoint": "https://ws.cloud.databricks.com/oidc/v1/device/code",
                    "token_endpoint": "https://ws.cloud.databricks.com/oidc/v1/token",
                },
            )
        if u.endswith("/oidc/v1/device/code"):
            return httpx.Response(
                200,
                json={
                    "device_code": "dc-1",
                    "user_code": "WXYZ-9876",
                    "verification_uri": "https://ws.cloud.databricks.com/device",
                    "expires_in": 600,
                },
            )
        if u.endswith("/oidc/v1/token"):
            polls += 1
            if polls == 1:
                return httpx.Response(400, json={"error": "authorization_pending"})
            return httpx.Response(
                200,
                json={
                    "access_token": "dbx-access-1",
                    "refresh_token": "dbx-refresh-1",
                    "expires_in": 3600,
                },
            )
        return httpx.Response(404)

    key = AESGCM.generate_key(bit_length=256)
    store = EncryptedCredentialStore(db_conn, active_key_id="k1", keys={"k1": key})
    client = DatabricksDeviceCodeClient(
        workspace_host="https://ws.cloud.databricks.com",
        cred_store=store,
        client_id="codaf-custom-oauth-app",
        transport=httpx.MockTransport(handler),
        clock=lambda: 1_000_000.0,
    )

    started = await client.start_device_login()
    assert started["user_code"] == "WXYZ-9876"

    p1 = await client.poll_device_login(
        device_code="dc-1",
        token_endpoint=started["token_endpoint"],
    )
    assert p1["status"] == "pending"

    p2 = await client.poll_device_login(
        device_code="dc-1",
        token_endpoint=started["token_endpoint"],
    )
    assert p2["status"] == "authenticated"
    loaded, ver = await store.load("databricks_oauth")
    assert ver == 1
    assert loaded is not None and loaded["access_token"] == "dbx-access-1"
    # Zero plaintext token-cache.json written to HOME
    assert list(tmp_path.rglob("*")) == []


def test_build_ephemeral_cli_env_strips_secrets_and_disables_config_file(tmp_path: Path) -> None:
    cfg = tmp_path / "dbx" / "databrickscfg"
    env = build_ephemeral_cli_env(
        workspace_host="https://ws.cloud.databricks.com/",
        access_token="short-lived-tok",
        base_env={
            "PATH": "/usr/bin",
            "DATABRICKS_CLIENT_SECRET": "app-sp-secret",
            "GH_TOKEN": "gho_secret",
            "CODAF_CRED_KEY": "aes-key",
        },
        config_file=cfg,
    )
    assert env["DATABRICKS_HOST"] == "https://ws.cloud.databricks.com"
    assert "DATABRICKS_TOKEN" not in env
    assert env["DATABRICKS_CONFIG_FILE"] == str(cfg)
    assert "short-lived-tok" in cfg.read_text(encoding="utf-8")
    assert "DATABRICKS_CLIENT_SECRET" not in env
    assert "GH_TOKEN" not in env
    assert "CODAF_CRED_KEY" not in env
