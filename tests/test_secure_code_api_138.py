"""TDD (#138): /api/auth/secure-code routes behind owner + JWKS + Origin + CSRF.

The app runs in production mode (not dev) with a JWKS verifier, so the real trust-boundary
middleware guards every route. The IdP is the mock two-code ``SecureCodeIdP``.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from types import SimpleNamespace

import httpx
import psycopg
import pytest
import pytest_asyncio
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from codaf.app import create_main_app
from codaf.auth.broker import DatabricksCredentialBroker
from codaf.auth.cred_store import EncryptedCredentialStore
from codaf.auth.middleware import issue_csrf_token
from codaf.auth.secure_code import (
    NOT_ENABLED_MESSAGE,
    SECURE_CODE_CLIENT_ID,
    SECURE_CODE_ROW_KEY,
    SecureCodeSignIn,
)
from codaf.config import load_settings
from codaf.protocols import FakeCredentialBroker
from secure_code_idp import SecureCodeIdP

HOST = "https://ws-138.cloud.databricks.com"
APP = "https://codaf-138.cloud.databricksapps.com"
OWNER = "owner-138@example.com"
GOOD_JWT = "header.payload.signature-owner"


class _Env:
    def __init__(self, client: httpx.AsyncClient, idp: SecureCodeIdP, store, csrf: str) -> None:  # type: ignore[no-untyped-def]
        self.client = client
        self.idp = idp
        self.store = store
        self.csrf = csrf
        self.woken: list[bool] = []  # FactoryWorker.wake() calls

    def headers(self, *, mutating: bool = True) -> dict[str, str]:
        h = {"X-Forwarded-User": OWNER, "X-Forwarded-Access-Token": GOOD_JWT}
        if mutating:
            h.update({"Origin": APP, "X-CoDAF-CSRF": self.csrf})
        return h


def _settings():  # type: ignore[no-untyped-def]
    return load_settings(
        {
            "CODAF_DEV_MODE": "false",
            "CODAF_BUILD_VARIANT": "dev",
            "CODAF_DEVELOPER_MODE": "true",
            "CODAF_OWNER_USER": OWNER,
            "CODAF_APP_HOST": "codaf-138.cloud.databricksapps.com",
            "CODAF_PEER_POLICY": "off",
        }
    )


@pytest_asyncio.fixture
async def env(db_conn: psycopg.AsyncConnection) -> AsyncIterator[_Env]:
    idp = SecureCodeIdP(HOST)
    transport = httpx.MockTransport(idp)
    key = AESGCM.generate_key(bit_length=256)
    store = EncryptedCredentialStore(db_conn, active_key_id="k1", keys={"k1": key})
    broker = DatabricksCredentialBroker(
        conn=db_conn,
        cred_store=store,
        token_endpoint=f"{HOST}/oidc/v1/token",
        client_id=SECURE_CODE_CLIENT_ID,
        credential_key=SECURE_CODE_ROW_KEY,
        transport=transport,
    )
    SecureCodeSignIn(workspace_host=HOST, broker=broker, transport=transport)
    cfg = _settings()

    async def jwks(token: str) -> dict[str, str] | None:
        return {"sub": OWNER} if token == GOOD_JWT else None

    app = create_main_app(
        settings=cfg,
        broker=broker,
        jwks_verifier=jwks,
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, client=("203.0.113.5", 44444)), base_url=APP
    ) as client:
        env = _Env(client, idp, store, issue_csrf_token(cfg.csrf_secret, OWNER))
        app.state.worker = SimpleNamespace(wake=lambda: env.woken.append(True))
        yield env


async def test_full_sign_in_over_http_never_returns_a_token(env: _Env) -> None:
    c = env.client
    r = await c.get("/api/auth/secure-code", headers=env.headers(mutating=False))
    assert r.status_code == 200 and r.json()["state"] == "signed_out"

    r = await c.post("/api/auth/secure-code/start", headers=env.headers())
    assert r.status_code == 200, r.text
    started = r.json()
    assert started["state"] == "code_shown"
    assert started["verification_uri"] == f"{HOST}/device/verification"

    r = await c.post(
        "/api/auth/secure-code/confirm",
        json={"flow_id": started["flow_id"], "confirmation_code": "WRONG1"},
        headers=env.headers(),
    )
    assert r.status_code == 400
    assert r.json()["error"]["code"] == "invalid_confirmation_code"
    assert r.json()["error"]["tries_left"] == 2

    code = env.idp.confirmation_code_for(started["user_code"])
    r = await c.post(
        "/api/auth/secure-code/confirm",
        json={"flow_id": started["flow_id"], "confirmation_code": code},
        headers=env.headers(),
    )
    assert r.status_code == 200, r.text
    assert r.json()["state"] == "signed_in"
    assert r.json()["renews_until"] > 0

    r = await c.get("/api/auth/secure-code", headers=env.headers(mutating=False))
    assert r.json()["state"] == "signed_in"

    r = await c.post("/api/auth/secure-code/sign-out", headers=env.headers())
    assert r.status_code == 200 and r.json()["state"] == "signed_out"
    assert (await env.store.load(SECURE_CODE_ROW_KEY))[0] is None


async def test_signing_in_wakes_the_worker(env: _Env) -> None:
    # #302: Gate #6 holds queued runs until the sign-in outlasts them; start them now, not on
    # the next 60 s tick (as connecting GitHub does, #258)
    started = (await env.client.post("/api/auth/secure-code/start", headers=env.headers())).json()
    assert env.woken == []
    r = await env.client.post(
        "/api/auth/secure-code/confirm",
        json={
            "flow_id": started["flow_id"],
            "confirmation_code": env.idp.confirmation_code_for(started["user_code"]),
        },
        headers=env.headers(),
    )
    assert r.json()["state"] == "signed_in" and env.woken == [True]


async def test_responses_never_carry_secrets(env: _Env) -> None:
    c = env.client
    bodies: list[str] = []
    r = await c.post("/api/auth/secure-code/start", headers=env.headers())
    bodies.append(r.text)
    started = r.json()
    device_codes = list(env.idp.devices)
    code = env.idp.confirmation_code_for(started["user_code"])
    r = await c.post(
        "/api/auth/secure-code/confirm",
        json={"flow_id": started["flow_id"], "confirmation_code": code},
        headers=env.headers(),
    )
    bodies.append(r.text)
    bodies.append((await c.get("/api/auth/secure-code", headers=env.headers())).text)
    bodies.append((await c.get("/api/auth/status", headers=env.headers())).text)
    for secret in [*env.idp.issued, *device_codes]:
        for body in bodies:
            assert secret not in body


async def test_not_enabled_is_a_409_naming_the_admin_setting(env: _Env) -> None:
    env.idp.advertise_device_code = False
    r = await env.client.post("/api/auth/secure-code/start", headers=env.headers())
    assert r.status_code == 409
    assert r.json()["error"] == {
        "code": "not_enabled",
        "message": NOT_ENABLED_MESSAGE,
        "tries_left": None,
        "restart": False,
    }


async def test_confirm_rejects_unknown_fields_and_bad_codes(env: _Env) -> None:
    c = env.client
    r = await c.post(
        "/api/auth/secure-code/confirm",
        json={"flow_id": "x" * 22, "confirmation_code": "A1", "device_code": "forged"},
        headers=env.headers(),
    )
    assert r.status_code == 422
    r = await c.post(
        "/api/auth/secure-code/confirm",
        json={"flow_id": "x" * 22, "confirmation_code": "A1; rm -rf /"},
        headers=env.headers(),
    )
    assert r.status_code == 422
    r = await c.post(
        "/api/auth/secure-code/confirm",
        json={"flow_id": "x" * 22, "confirmation_code": "A1B2"},
        headers=env.headers(),
    )
    assert r.status_code == 400 and r.json()["error"]["code"] == "unknown_flow"
    assert r.json()["error"]["restart"] is True


@pytest.mark.parametrize(
    ("path", "drop"),
    [
        ("/api/auth/secure-code/start", "X-CoDAF-CSRF"),
        ("/api/auth/secure-code/start", "Origin"),
        ("/api/auth/secure-code/start", "X-Forwarded-Access-Token"),
        ("/api/auth/secure-code/sign-out", "X-CoDAF-CSRF"),
        ("/api/auth/secure-code/confirm", "Origin"),
    ],
)
async def test_mutating_routes_need_owner_jwks_origin_and_csrf(
    env: _Env, path: str, drop: str
) -> None:
    hdrs = env.headers()
    hdrs.pop(drop)
    r = await env.client.post(
        path, json={"flow_id": "x" * 22, "confirmation_code": "A1B2"}, headers=hdrs
    )
    assert r.status_code == 403
    assert env.idp.device_starts == []


async def test_a_non_owner_cannot_read_or_start(env: _Env) -> None:
    hdrs = env.headers()
    hdrs["X-Forwarded-User"] = "someone-else@example.com"
    assert (await env.client.get("/api/auth/secure-code", headers=hdrs)).status_code == 403
    r = await env.client.post("/api/auth/secure-code/start", headers=hdrs)
    assert r.status_code == 403
    assert env.idp.device_starts == []


async def test_without_a_secure_code_broker_the_routes_report_unavailable() -> None:
    cfg = load_settings({"CODAF_DEV_MODE": "true", "CODAF_DEVELOPER_MODE": "true",
                         "CODAF_OWNER_USER": OWNER})
    app = create_main_app(
        settings=cfg, broker=FakeCredentialBroker()
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, client=("203.0.113.5", 44444)),
        base_url="http://localhost:8000",
    ) as client:
        # A 200 so the browser logs no failed-resource console error on every page load.
        r = await client.get("/api/auth/secure-code", headers={"X-Forwarded-User": OWNER})
        assert r.status_code == 200
        assert r.json() == {"state": "unavailable", "renews_until": None, "scopes": []}
        csrf = issue_csrf_token(cfg.csrf_secret, OWNER)
        r = await client.post(
            "/api/auth/secure-code/start",
            headers={"X-Forwarded-User": OWNER, "Origin": "http://localhost:8000",
                     "X-CoDAF-CSRF": csrf},
        )
        assert r.status_code == 503
        assert r.json()["error"]["code"] == "unavailable"


async def test_a_non_ascii_flow_id_is_rejected_cleanly(env: _Env) -> None:
    r = await env.client.post(
        "/api/auth/secure-code/confirm",
        json={"flow_id": "flöw-ïd-ünicode-xx", "confirmation_code": "A1B2"},
        headers=env.headers(),
    )
    assert r.status_code in {400, 422}
