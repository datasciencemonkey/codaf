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


async def test_oidc_discovery_detects_9cefok_device_code_disabled_and_falls_back_to_obo(
    db_conn: psycopg.AsyncConnection,
) -> None:
    """Matches live 9cefok `/oidc/.well-known/oauth-authorization-server` without device_code."""
    import pytest

    from codaf.auth.databricks_oidc import (
        DeviceCodeUnsupportedError,
        discover_oidc_capabilities,
    )

    live_9cefok_payload = {
        "authorization_endpoint": "https://fevm-serverless-9cefok.cloud.databricks.com/oidc/v1/authorize",
        "token_endpoint": "https://fevm-serverless-9cefok.cloud.databricks.com/oidc/v1/token",
        "issuer": "https://fevm-serverless-9cefok.cloud.databricks.com/oidc",
        "jwks_uri": "https://nvirginia.cloud.databricks.com/oidc/jwks.json",
        "scopes_supported": [
            "ai-gateway",
            "files",
            "genie",
            "model-serving",
            "offline_access",
            "sandbox",
        ],
        "grant_types_supported": [
            "client_credentials",
            "authorization_code",
            "refresh_token",
        ],
    }

    def handler(req: httpx.Request) -> httpx.Response:
        if str(req.url).endswith("/oidc/.well-known/oauth-authorization-server"):
            return httpx.Response(200, json=live_9cefok_payload)
        return httpx.Response(404)

    caps = await discover_oidc_capabilities(
        "https://fevm-serverless-9cefok.cloud.databricks.com",
        transport=httpx.MockTransport(handler),
    )
    assert caps.device_code_supported is False
    assert caps.device_authorization_endpoint is None
    assert caps.token_endpoint == live_9cefok_payload["token_endpoint"]
    assert caps.jwks_uri == live_9cefok_payload["jwks_uri"]
    assert "offline_access" in caps.scopes_supported
    assert "sandbox" in caps.scopes_supported

    key = AESGCM.generate_key(bit_length=256)
    store = EncryptedCredentialStore(db_conn, active_key_id="k1", keys={"k1": key})
    client = DatabricksDeviceCodeClient(
        workspace_host="https://fevm-serverless-9cefok.cloud.databricks.com",
        cred_store=store,
        client_id="codaf-custom-oauth-app",
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(DeviceCodeUnsupportedError, match="INTERACTIVE_OBO_ONLY"):
        await client.start_device_login()


async def test_24h_refresh_persists_across_app_restart_and_pauses_after_ceiling(
    db_conn: psycopg.AsyncConnection,
) -> None:
    """Device-code bundle survives App restart, rotates refresh within 24h, then pauses."""
    import pytest

    from codaf.auth.broker import DatabricksCredentialBroker

    now = [2_000_000.0]

    def oidc_handler(req: httpx.Request) -> httpx.Response:
        body = req.content.decode("utf-8")
        if "grant_type=urn%3Aietf%3Aparams%3Aoauth%3Agrant-type%3Adevice_code" in body:
            return httpx.Response(
                200,
                json={
                    "access_token": "tok-initial",
                    "refresh_token": "ref-1",
                    "expires_in": 3600,
                },
            )
        if "grant_type=refresh_token" in body:
            assert "refresh_token=ref-1" in body
            return httpx.Response(
                200,
                json={
                    "access_token": "tok-after-restart",
                    "refresh_token": "ref-2",
                    "expires_in": 3600,
                },
            )
        return httpx.Response(404)

    key = AESGCM.generate_key(bit_length=256)
    store1 = EncryptedCredentialStore(db_conn, active_key_id="k1", keys={"k1": key})
    device_client = DatabricksDeviceCodeClient(
        workspace_host="https://ws.cloud.databricks.com",
        cred_store=store1,
        client_id="codaf-custom-oauth-app",
        transport=httpx.MockTransport(oidc_handler),
        clock=lambda: now[0],
    )
    res = await device_client.poll_device_login(
        device_code="dc-restart",
        token_endpoint="https://ws.cloud.databricks.com/oidc/v1/token",
    )
    assert res["status"] == "authenticated"
    assert res["version"] == 1

    # Simulate full App restart: fresh store + fresh broker, empty in-memory cache
    now[0] += 4000.0  # Past 1h access_token expiry, well within 24h session ceiling
    store2 = EncryptedCredentialStore(db_conn, active_key_id="k1", keys={"k1": key})
    restarted_broker = DatabricksCredentialBroker(
        conn=db_conn,
        cred_store=store2,
        token_endpoint="https://ws.cloud.databricks.com/oidc/v1/token",
        client_id="codaf-custom-oauth-app",
        transport=httpx.MockTransport(oidc_handler),
        clock=lambda: now[0],
    )
    tok = await restarted_broker.get_access_token()
    assert tok == "tok-after-restart"
    reloaded, ver = await store2.load("databricks_oauth")
    assert ver == 2
    assert reloaded is not None and reloaded["refresh_token"] == "ref-2"

    # Past 24h ceiling -> PAUSED_AUTH
    now[0] += 86_400.0
    assert await restarted_broker.auth_state() == "PAUSED_AUTH"
    with pytest.raises(RuntimeError, match="PAUSED_AUTH"):
        await restarted_broker.get_access_token()


def test_ephemeral_cli_env_isolates_home_and_xdg_from_real_user_home(tmp_path: Path) -> None:
    """ephemeral_cli_env isolates HOME & XDG paths so CLI never writes ~/.databricks cache."""
    from codaf.auth.databricks_oidc import ephemeral_cli_env

    real_home = tmp_path / "real-home"
    real_home.mkdir()
    with ephemeral_cli_env(
        workspace_host="https://ws.cloud.databricks.com",
        access_token="short-lived-access",
        base_env={"PATH": "/usr/bin", "HOME": str(real_home)},
    ) as env:
        assert env["HOME"] != str(real_home)
        tmp_home = Path(env["HOME"])
        assert tmp_home.exists()
        assert Path(env["DATABRICKS_CONFIG_FILE"]).parent == tmp_home
        assert env["XDG_CONFIG_HOME"].startswith(str(tmp_home))
        assert env["XDG_CACHE_HOME"].startswith(str(tmp_home))
        # Simulate CLI writing cache under HOME — must never touch real_home
        (tmp_home / ".databricks").mkdir()
        (tmp_home / ".databricks" / "token-cache.json").write_text("{}", encoding="utf-8")

    assert list(real_home.rglob("*")) == []
    assert not tmp_home.exists()


async def test_auth_api_wires_live_device_code_start_poll_and_obo_fallback(
    db_conn: psycopg.AsyncConnection,
) -> None:
    """API wires DatabricksDeviceCodeClient for start/poll and degrades cleanly on 9cefok."""
    from codaf.app import create_main_app
    from codaf.auth.middleware import issue_csrf_token
    from codaf.config import load_settings
    from codaf.protocols import FakeCredentialBroker, InMemoryWebAuthnStore

    def supported_handler(req: httpx.Request) -> httpx.Response:
        u = str(req.url)
        if u.endswith("/.well-known/oauth-authorization-server"):
            return httpx.Response(
                200,
                json={
                    "device_authorization_endpoint": "https://ws.cloud.databricks.com/oidc/v1/device/code",
                    "token_endpoint": "https://ws.cloud.databricks.com/oidc/v1/token",
                    "grant_types_supported": [
                        "urn:ietf:params:oauth:grant-type:device_code",
                        "refresh_token",
                    ],
                    "scopes_supported": ["model-serving", "genie", "files", "offline_access"],
                },
            )
        if u.endswith("/oidc/v1/device/code"):
            return httpx.Response(
                200,
                json={
                    "device_code": "dc-api-1",
                    "user_code": "ABCD-1234",
                    "verification_uri": "https://ws.cloud.databricks.com/device",
                    "expires_in": 600,
                    "interval": 5,
                },
            )
        if u.endswith("/oidc/v1/token"):
            return httpx.Response(
                200,
                json={
                    "access_token": "secret-access-should-not-echo",
                    "refresh_token": "secret-refresh-should-not-echo",
                    "expires_in": 3600,
                },
            )
        return httpx.Response(404)

    cfg = load_settings(
        {
            "CODAF_DEV_MODE": "true",
            "CODAF_BUILD_VARIANT": "marketplace",
            "CODAF_OWNER_USER": "owner-42",
            "CODAF_ENABLE_OFFLINE_OAUTH": "true",
            "CODAF_OAUTH_CLIENT_ID": "codaf-custom-oauth-app",
        }
    )
    key = AESGCM.generate_key(bit_length=256)
    store = EncryptedCredentialStore(db_conn, active_key_id="k1", keys={"k1": key})
    oidc_client = DatabricksDeviceCodeClient(
        workspace_host="https://ws.cloud.databricks.com",
        cred_store=store,
        client_id="codaf-custom-oauth-app",
        transport=httpx.MockTransport(supported_handler),
    )

    app = create_main_app(
        settings=cfg,
        webauthn_store=InMemoryWebAuthnStore(),
        broker=FakeCredentialBroker(),
    )
    app.state.oidc_client = oidc_client
    csrf = issue_csrf_token(cfg.csrf_secret, "owner-42")
    hdrs = {
        "X-Forwarded-User": "owner-42",
        "Origin": "http://localhost:8000",
        "X-CoDAF-CSRF": csrf,
    }
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, client=("203.0.113.5", 44444)),
        base_url="http://localhost:8000",
    ) as client:
        caps_r = await client.get("/api/auth/oidc/capabilities", headers=hdrs)
        assert caps_r.status_code == 200
        assert caps_r.json()["device_code_supported"] is True

        start_r = await client.post("/api/auth/device-code/start", headers=hdrs)
        assert start_r.status_code == 200
        start_body = start_r.json()
        assert start_body["user_code"] == "ABCD-1234"
        assert start_body["client_id"] == "codaf-custom-oauth-app"
        # #122 review: device_code and the token endpoint stay server-side (opaque flow id).
        assert "device_code" not in start_body and "token_endpoint" not in start_body
        assert start_body["flow_id"]

        # A client can no longer point the poll at its own token endpoint or device code.
        for forged in (
            {"flow_id": start_body["flow_id"], "token_endpoint": "https://evil.example/t"},
            {"device_code": "dev-code-xyz"},
        ):
            r = await client.post("/api/auth/device-code/poll", json=forged, headers=hdrs)
            assert r.status_code == 422, forged
        r = await client.post(
            "/api/auth/device-code/poll", json={"flow_id": "not-a-flow"}, headers=hdrs
        )
        assert r.status_code == 404

        poll_r = await client.post(
            "/api/auth/device-code/poll",
            json={"flow_id": start_body["flow_id"]},
            headers=hdrs,
        )
        assert poll_r.status_code == 200
        poll_body = poll_r.json()
        assert poll_body["status"] == "authenticated"
        # Tokens MUST NEVER be echoed in HTTP response
        assert "secret-access-should-not-echo" not in poll_r.text
        assert "secret-refresh-should-not-echo" not in poll_r.text

    # Now swap in a 9cefok-like workspace without device_code grant -> clean 503 OBO fallback
    def unsupported_handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "token_endpoint": "https://fevm-serverless-9cefok.cloud.databricks.com/oidc/v1/token",
                "grant_types_supported": ["authorization_code", "refresh_token"],
                "scopes_supported": ["model-serving", "genie", "files", "offline_access"],
            },
        )

    app.state.oidc_client = DatabricksDeviceCodeClient(
        workspace_host="https://fevm-serverless-9cefok.cloud.databricks.com",
        cred_store=store,
        client_id="codaf-custom-oauth-app",
        transport=httpx.MockTransport(unsupported_handler),
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, client=("203.0.113.5", 44444)),
        base_url="http://localhost:8000",
    ) as client:
        caps_r2 = await client.get("/api/auth/oidc/capabilities", headers=hdrs)
        assert caps_r2.status_code == 200
        assert caps_r2.json()["device_code_supported"] is False
        assert caps_r2.json()["fallback_mode"] == "INTERACTIVE_OBO_ONLY"

        start_r2 = await client.post("/api/auth/device-code/start", headers=hdrs)
        assert start_r2.status_code == 503
        assert "INTERACTIVE_OBO_ONLY" in start_r2.text



async def test_device_code_errors_carry_the_oauth_error_code_for_next_step_copy() -> None:
    """#127: callers map the IdP's `error` to next-step copy; the raw text is for logs only."""
    import pytest

    from codaf.auth.databricks_oidc import DatabricksOIDCError

    replies: dict[str, httpx.Response] = {}

    def handler(request: httpx.Request) -> httpx.Response:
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
            return replies["start"]
        if u.endswith("/oidc/v1/token"):
            return replies["poll"]
        return httpx.Response(404)

    class _Store:
        async def save(self, *_: object) -> int:
            raise AssertionError("no token is ever stored on an error")

    client = DatabricksDeviceCodeClient(
        workspace_host="https://ws.cloud.databricks.com",
        cred_store=_Store(),  # type: ignore[arg-type]
        client_id="codaf-custom-oauth-app",
        transport=httpx.MockTransport(handler),
    )

    replies["start"] = httpx.Response(
        400, json={"error": "invalid_scope", "error_description": "ai-gateway not allowed"}
    )
    with pytest.raises(DatabricksOIDCError) as start_err:
        await client.start_device_login("model-serving ai-gateway offline_access")
    assert start_err.value.error == "invalid_scope"
    assert start_err.value.error_description == "ai-gateway not allowed"

    replies["start"] = httpx.Response(401, json={"error": "invalid_client"})
    with pytest.raises(DatabricksOIDCError) as client_err:
        await client.start_device_login()
    assert client_err.value.error == "invalid_client"

    replies["start"] = httpx.Response(500, text="<html>boom</html>")
    with pytest.raises(DatabricksOIDCError) as html_err:
        await client.start_device_login()
    assert html_err.value.error is None

    poll_errors = ((400, "access_denied"), (400, "expired_token"), (401, "unauthorized_client"))
    for status, code in poll_errors:
        replies["poll"] = httpx.Response(status, json={"error": code})
        with pytest.raises(DatabricksOIDCError) as poll_err:
            await client.poll_device_login(device_code="dc-err")
        assert poll_err.value.error == code

    replies["poll"] = httpx.Response(400, json={"error": "slow_down"})
    assert await client.poll_device_login(device_code="dc-err") == {
        "status": "pending",
        "error": "slow_down",
    }


async def test_device_code_error_messages_never_embed_odd_idp_error_text() -> None:
    """#127 review: core's legacy route returns str(exc); only a plain OAuth code may appear."""
    import pytest

    from codaf.auth.databricks_oidc import DatabricksOIDCError

    replies: dict[str, httpx.Response] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        u = str(request.url)
        if u.endswith("/.well-known/oauth-authorization-server"):
            return httpx.Response(
                200,
                json={
                    "device_authorization_endpoint": "https://ws.cloud.databricks.com/oidc/v1/device/code",
                    "token_endpoint": "https://ws.cloud.databricks.com/oidc/v1/token",
                },
            )
        return replies["start" if u.endswith("/device/code") else "poll"]

    client = DatabricksDeviceCodeClient(
        workspace_host="https://ws.cloud.databricks.com",
        cred_store=object(),  # type: ignore[arg-type]
        client_id="codaf-custom-oauth-app",
        transport=httpx.MockTransport(handler),
    )
    odd = "<script>alert(1)</script> " * 20
    replies["start"] = httpx.Response(400, json={"error": odd})
    with pytest.raises(DatabricksOIDCError) as start_err:
        await client.start_device_login()
    assert "script" not in str(start_err.value) and start_err.value.error == odd.strip()

    replies["poll"] = httpx.Response(400, json={"error": odd})
    with pytest.raises(DatabricksOIDCError) as poll_err:
        await client.poll_device_login(device_code="dc")
    assert "script" not in str(poll_err.value)

    replies["poll"] = httpx.Response(502, text="<html>bad gateway</html>")
    with pytest.raises(DatabricksOIDCError) as html_err:
        await client.poll_device_login(device_code="dc")
    assert html_err.value.error is None and "html" not in str(html_err.value)
