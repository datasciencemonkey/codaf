"""TDD tests for Issue #35: scoped consented OAuth broker, INTERACTIVE_OBO_ONLY & audit gate."""

from __future__ import annotations

from pathlib import Path

import httpx
import psycopg
import pytest
import yaml
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from scripts.audit_marketplace_build import audit_repo

from codaf.app import create_main_app
from codaf.auth.broker import DatabricksCredentialBroker, OAuthTokenBundle
from codaf.auth.cred_store import EncryptedCredentialStore
from codaf.auth.databricks_oidc import (
    DEFAULT_DEVICE_SCOPES,
    DatabricksDeviceCodeClient,
    DatabricksOIDCError,
    validate_oauth_client_and_scopes,
)
from codaf.auth.middleware import issue_csrf_token
from codaf.config import ConfigurationError, load_settings
from codaf.protocols import FakeCredentialBroker, InMemoryWebAuthnStore

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_oauth_validation_rejects_public_cli_and_all_apis_scope() -> None:
    assert "all-apis" not in DEFAULT_DEVICE_SCOPES
    assert "model-serving" in DEFAULT_DEVICE_SCOPES

    with pytest.raises(DatabricksOIDCError, match="client_id"):
        validate_oauth_client_and_scopes("", DEFAULT_DEVICE_SCOPES)

    with pytest.raises(DatabricksOIDCError, match="client_id"):
        validate_oauth_client_and_scopes("databricks-cli", DEFAULT_DEVICE_SCOPES)

    with pytest.raises(DatabricksOIDCError, match="scope"):
        validate_oauth_client_and_scopes("codaf-custom-oauth-app", "all-apis offline_access")

    # Custom registered OAuth app with minimal consented scopes passes
    cid, scopes = validate_oauth_client_and_scopes(
        "codaf-custom-oauth-app", "model-serving genie offline_access"
    )
    assert cid == "codaf-custom-oauth-app"
    assert scopes == ("model-serving", "genie", "offline_access")


def test_marketplace_defaults_to_interactive_obo_only_and_gates_offline_oauth() -> None:
    cfg = load_settings(
        {
            "CODAF_DEV_MODE": "false",
            "CODAF_BUILD_VARIANT": "marketplace",
            "CODAF_OWNER_USER": "owner-42",
            "CODAF_APP_HOST": "codaf.cloud.databricksapps.com",
            "CODAF_PEER_POLICY": "off",
            "CODAF_ALLOW_IN_MEMORY_WEBAUTHN": "true",
        }
    )
    assert cfg.enable_offline_oauth is False
    assert cfg.oauth_client_id is None

    # Enabling offline OAuth without custom CODAF_OAUTH_CLIENT_ID fails startup
    with pytest.raises(ConfigurationError, match="CODAF_OAUTH_CLIENT_ID"):
        load_settings(
            {
                "CODAF_DEV_MODE": "false",
                "CODAF_BUILD_VARIANT": "marketplace",
                "CODAF_OWNER_USER": "owner-42",
                "CODAF_APP_HOST": "codaf.cloud.databricksapps.com",
                "CODAF_ENABLE_OFFLINE_OAUTH": "true",
            }
        )

    # Enabling offline OAuth with forbidden client_id fails startup
    with pytest.raises(ConfigurationError, match="CODAF_OAUTH_CLIENT_ID"):
        load_settings(
            {
                "CODAF_DEV_MODE": "false",
                "CODAF_BUILD_VARIANT": "marketplace",
                "CODAF_OWNER_USER": "owner-42",
                "CODAF_APP_HOST": "codaf.cloud.databricksapps.com",
                "CODAF_ENABLE_OFFLINE_OAUTH": "true",
                "CODAF_OAUTH_CLIENT_ID": "databricks-cli",
            }
        )

    # Enabling offline OAuth with forbidden all-apis scope fails startup
    with pytest.raises(ConfigurationError, match="CODAF_OAUTH_SCOPES"):
        load_settings(
            {
                "CODAF_DEV_MODE": "false",
                "CODAF_BUILD_VARIANT": "marketplace",
                "CODAF_OWNER_USER": "owner-42",
                "CODAF_APP_HOST": "codaf.cloud.databricksapps.com",
                "CODAF_ENABLE_OFFLINE_OAUTH": "true",
                "CODAF_OAUTH_CLIENT_ID": "codaf-registered-app",
                "CODAF_OAUTH_SCOPES": "all-apis offline_access",
            }
        )


async def test_device_code_start_endpoint_gated_by_offline_oauth_and_uses_custom_client_id(
) -> None:
    cfg_off = load_settings(
        {
            "CODAF_DEV_MODE": "true",
            "CODAF_BUILD_VARIANT": "marketplace",
            "CODAF_OWNER_USER": "owner-42",
        }
    )
    app_off = create_main_app(
        settings=cfg_off,
        webauthn_store=InMemoryWebAuthnStore(),
        broker=FakeCredentialBroker(state="INTERACTIVE_OBO_ONLY"),
    )
    csrf = issue_csrf_token(cfg_off.csrf_secret, "owner-42")
    hdrs = {
        "X-Forwarded-User": "owner-42",
        "Origin": "http://localhost:8000",
        "X-CoDAF-CSRF": csrf,
    }
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app_off, client=("203.0.113.5", 44444)),
        base_url="http://localhost:8000",
    ) as client:
        r_disabled = await client.post("/api/auth/device-code/start", headers=hdrs)
        assert r_disabled.status_code == 503

    cfg_on = load_settings(
        {
            "CODAF_DEV_MODE": "true",
            "CODAF_BUILD_VARIANT": "marketplace",
            "CODAF_OWNER_USER": "owner-42",
            "CODAF_ENABLE_OFFLINE_OAUTH": "true",
            "CODAF_OAUTH_CLIENT_ID": "codaf-registered-app-99",
        }
    )
    app_on = create_main_app(
        settings=cfg_on,
        webauthn_store=InMemoryWebAuthnStore(),
        broker=FakeCredentialBroker(),
    )
    csrf2 = issue_csrf_token(cfg_on.csrf_secret, "owner-42")
    hdrs2 = {
        "X-Forwarded-User": "owner-42",
        "Origin": "http://localhost:8000",
        "X-CoDAF-CSRF": csrf2,
    }
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app_on, client=("203.0.113.5", 44444)),
        base_url="http://localhost:8000",
    ) as client:
        r_ok = await client.post("/api/auth/device-code/start", headers=hdrs2)
        assert r_ok.status_code == 200
        assert r_ok.json()["client_id"] == "codaf-registered-app-99"
        assert "all-apis" not in r_ok.json()["scopes"]


async def test_broker_issues_short_lived_model_serving_scoped_token(
    db_conn: psycopg.AsyncConnection,
) -> None:
    now = 1_700_000_000.0
    key = AESGCM.generate_key(bit_length=256)
    store = EncryptedCredentialStore(db_conn, active_key_id="v1", keys={"v1": key})
    await store.save(
        "databricks_oauth",
        OAuthTokenBundle(
            access_token="broad-user-token",
            refresh_token="refresh-1",
            access_expires_at=now + 1800,
            session_expires_at=now + 40000,
        ).to_dict(),
    )

    requested_scopes: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        body = req.content.decode("utf-8")
        requested_scopes.append(body)
        return httpx.Response(
            200,
            json={
                "access_token": "scoped-model-serving-tok",
                "refresh_token": "refresh-2",
                "expires_in": 3600,
            },
        )

    broker = DatabricksCredentialBroker(
        conn=db_conn,
        cred_store=store,
        token_endpoint="https://ws.cloud.databricks.com/oidc/v1/token",
        client_id="codaf-custom-app",
        transport=httpx.MockTransport(handler),
        clock=lambda: now,
    )
    tok = await broker.get_model_serving_token()
    assert tok == "scoped-model-serving-tok"
    assert requested_scopes and "scope=model-serving" in requested_scopes[0]

    # Cached within TTL (<= 1h)
    tok2 = await broker.get_model_serving_token()
    assert tok2 == "scoped-model-serving-tok"
    assert len(requested_scopes) == 1

    # Verify DatabricksDeviceCodeClient requires explicit client_id
    with pytest.raises(DatabricksOIDCError, match="client_id"):
        DatabricksDeviceCodeClient(
            workspace_host="https://ws.cloud.databricks.com",
            cred_store=store,
            client_id="databricks-cli",
        )


def test_databricks_yml_scopes_trimmed_and_marketplace_audit_blocks_all_apis_and_cli(
    tmp_path: Path,
) -> None:
    dab = yaml.safe_load((REPO_ROOT / "databricks.yml").read_text(encoding="utf-8"))
    targets = dab["targets"]
    scopes = targets["marketplace"]["resources"]["apps"]["codaf_app"]["user_api_scopes"]
    assert set(scopes) == {"model-serving", "ai-gateway", "genie", "files"}
    assert "vector-search" not in scopes
    # unity-catalog is a dev-only, terminal-only scope (#131).
    dev_scopes = targets["dev"]["resources"]["apps"]["codaf_app"]["user_api_scopes"]
    assert set(dev_scopes) == {"model-serving", "ai-gateway", "unity-catalog", "genie", "files"}

    # Real repo passes Marketplace audit
    assert audit_repo(REPO_ROOT) == []

    # Synthetic repo with all-apis or databricks-cli in backend/codaf fails audit
    (tmp_path / "databricks.yml").write_text(
        (REPO_ROOT / "databricks.yml").read_text(encoding="utf-8"), encoding="utf-8"
    )
    (tmp_path / "app.yaml").write_text(
        (REPO_ROOT / "app.yaml").read_text(encoding="utf-8"), encoding="utf-8"
    )
    bad = tmp_path / "backend" / "codaf" / "bad.py"
    bad.parent.mkdir(parents=True)
    bad.write_text('SCOPE = "all-apis"\nCLIENT = "databricks-cli"\n', encoding="utf-8")
    errs = audit_repo(tmp_path)
    assert any("all_apis" in e for e in errs)
    assert any("databricks_cli" in e for e in errs)
