"""TDD tests for auto-router registry, /api/health, /api/me, behavioural route audit, and Path A."""

from __future__ import annotations

import base64
import hashlib
import json
import struct

import httpx
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi import APIRouter, FastAPI
from starlette.routing import BaseRoute, Route

from codaf.api.path_a_app import PATH_A_ROUTES, create_path_a_app
from codaf.app import create_main_app
from codaf.auth.cbor import cbor_encode
from codaf.auth.middleware import MUTATING_METHODS, issue_csrf_token
from codaf.auth.webauthn import WEBAUTHN_EXEMPT_ROUTES
from codaf.config import load_settings
from codaf.protocols import FakeCredentialBroker, InMemoryWebAuthnStore

BASE_URL = "https://codaf.cloud.databricksapps.com"


def _prod_settings(**overrides: str):
    env = {
        "CODAF_DEV_MODE": "false",
        "CODAF_OWNER_USER": "owner-42",
        "CODAF_APP_HOST": "codaf.cloud.databricksapps.com",
        "CODAF_CSRF_SECRET": "secret-for-tests-only-32-bytes!!",
        "CODAF_ALLOW_IN_MEMORY_WEBAUTHN": "true",
        "CODAF_WEBAUTHN_SETUP_CODE": "boot-setup-code",
    }
    env.update(overrides)
    return load_settings(env)


def _b64u(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _sign_header(
    priv: ec.EllipticCurvePrivateKey,
    *,
    cred_id: str,
    challenge: str,
    rp_id: str,
    origin: str,
    sign_count: int = 0,
) -> str:
    client_data = json.dumps(
        {"type": "webauthn.get", "challenge": challenge, "origin": origin}
    ).encode("utf-8")
    rp_hash = hashlib.sha256(rp_id.encode("utf-8")).digest()
    auth_data = rp_hash + bytes([0x05]) + struct.pack(">I", sign_count)
    sig = priv.sign(auth_data + hashlib.sha256(client_data).digest(), ec.ECDSA(hashes.SHA256()))
    payload = {
        "credential_id": cred_id,
        "client_data_json": _b64u(client_data),
        "authenticator_data": _b64u(auth_data),
        "signature": _b64u(sig),
    }
    return _b64u(json.dumps(payload).encode("utf-8"))


async def test_health_me_and_end_to_end_webauthn_ws_ticket_flow() -> None:
    settings = _prod_settings()
    store = InMemoryWebAuthnStore()
    app = create_main_app(settings=settings, webauthn_store=store, broker=FakeCredentialBroker())
    transport = httpx.ASGITransport(app=app, client=("203.0.113.5", 44444))

    async with httpx.AsyncClient(transport=transport, base_url=BASE_URL) as client:
        # 1. Health is unauthenticated
        h = await client.get("/api/health")
        assert h.status_code == 200
        assert h.json()["status"] == "ok"

        # 2. /api/me returns owner + CSRF token + build_variant
        me = await client.get("/api/me", headers={"X-Forwarded-User": "owner-42"})
        assert me.status_code == 200
        me_data = me.json()
        assert me_data["owner_user"] == "owner-42"
        assert me_data["principal"] == "owner_browser"
        assert me_data["build_variant"] == "marketplace"
        csrf = me_data["csrf_token"]

        # 3. Register TOFU WebAuthn key via real attestation ceremony (exempt route)
        priv = ec.generate_private_key(ec.SECP256R1())
        opt = await client.post(
            "/api/auth/webauthn/register/options",
            headers={"X-Forwarded-User": "owner-42", "Origin": BASE_URL, "X-CoDAF-CSRF": csrf},
        )
        assert opt.status_code == 200
        reg_challenge = opt.json()["challenge"]
        nums = priv.public_key().public_numbers()
        cose_key = cbor_encode(
            {
                1: 2,
                3: -7,
                -1: 1,
                -2: nums.x.to_bytes(32, "big"),
                -3: nums.y.to_bytes(32, "big"),
            }
        )
        cred_id_bytes = b"passkey-1"
        rp_hash = hashlib.sha256(b"codaf.cloud.databricksapps.com").digest()
        auth_data = (
            rp_hash
            + bytes([0x45])
            + struct.pack(">I", 0)
            + (b"\x00" * 16)
            + struct.pack(">H", len(cred_id_bytes))
            + cred_id_bytes
            + cose_key
        )
        att_obj = cbor_encode({"fmt": "none", "attStmt": {}, "authData": auth_data})
        cdj = json.dumps(
            {"type": "webauthn.create", "challenge": reg_challenge, "origin": BASE_URL}
        ).encode("utf-8")
        reg = await client.post(
            "/api/auth/webauthn/register",
            json={
                "client_data_json": _b64u(cdj),
                "attestation_object": _b64u(att_obj),
                "setup_code": "boot-setup-code",
            },
            headers={
                "X-Forwarded-User": "owner-42",
                "Origin": BASE_URL,
                "X-CoDAF-CSRF": csrf,
            },
        )
        assert reg.status_code == 200
        registered_cred_id = reg.json()["credential_id"]

        # 4. Calling privileged POST /api/auth/webauthn/ws-ticket WITHOUT WebAuthn fails 403
        ws_body = json.dumps({"session_id": "term-1"}).encode("utf-8")
        no_wa = await client.post(
            "/api/auth/webauthn/ws-ticket",
            content=ws_body,
            headers={
                "Content-Type": "application/json",
                "X-Forwarded-User": "owner-42",
                "Origin": BASE_URL,
                "X-CoDAF-CSRF": csrf,
            },
        )
        assert no_wa.status_code == 403

        # 5. Request challenge bound to exact method, path, and body_sha256
        body_hash = hashlib.sha256(ws_body).hexdigest()
        ch_resp = await client.post(
            "/api/auth/webauthn/challenge",
            json={
                "method": "POST",
                "path_with_query": "/api/auth/webauthn/ws-ticket",
                "body_sha256": body_hash,
            },
            headers={
                "X-Forwarded-User": "owner-42",
                "Origin": BASE_URL,
                "X-CoDAF-CSRF": csrf,
            },
        )
        assert ch_resp.status_code == 200
        challenge = ch_resp.json()["challenge"]

        # 6. Call ws-ticket WITH valid WebAuthn assertion -> succeeds!
        wa_header = _sign_header(
            priv,
            cred_id=registered_cred_id,
            challenge=challenge,
            rp_id="codaf.cloud.databricksapps.com",
            origin=BASE_URL,
        )
        ok = await client.post(
            "/api/auth/webauthn/ws-ticket",
            content=ws_body,
            headers={
                "Content-Type": "application/json",
                "X-Forwarded-User": "owner-42",
                "Origin": BASE_URL,
                "X-CoDAF-CSRF": csrf,
                "X-CoDAF-WebAuthn": wa_header,
            },
        )
        assert ok.status_code == 200
        assert ok.json()["ws_ticket"]


def _iter_routes(routes: list[BaseRoute], prefix: str = ""):
    for route in routes:
        # FastAPI >=0.166 wraps include_router() entries in _IncludedRouter
        orig_router = getattr(route, "original_router", None)
        if orig_router is not None:
            inc_ctx = getattr(route, "include_context", None)
            inc_prefix = getattr(inc_ctx, "prefix", "") or ""
            yield from _iter_routes(orig_router.routes, prefix=prefix + inc_prefix)
            continue
        sub_routes = getattr(route, "routes", None)
        if sub_routes is not None:
            sub_prefix = prefix + (getattr(route, "path", "") or "")
            yield from _iter_routes(sub_routes, prefix=sub_prefix)
        elif isinstance(route, Route):
            yield prefix + route.path, route.methods or set()


async def test_behavioural_route_audit_enforces_default_deny_webauthn() -> None:
    """Every mutating route (including include_router & Mount) must reject without WebAuthn."""
    settings = _prod_settings()
    app = create_main_app(
        settings=settings,
        webauthn_store=InMemoryWebAuthnStore(),
        broker=FakeCredentialBroker(),
    )

    # Add both an unguarded router route AND a mounted sub-app mutating route
    extra = APIRouter()

    @extra.post("/api/test-unguarded-mutation")
    async def test_mutation():
        return {"should": "never run without webauthn"}

    app.include_router(extra)

    sub = FastAPI()

    @sub.delete("/item")
    async def sub_delete():
        return {"deleted": True}

    app.mount("/api/sub", sub)

    csrf = issue_csrf_token(settings.csrf_secret, settings.owner_user)
    transport = httpx.ASGITransport(app=app, client=("203.0.113.5", 44444))
    headers = {
        "X-Forwarded-User": "owner-42",
        "Origin": BASE_URL,
        "X-CoDAF-CSRF": csrf,
    }

    async with httpx.AsyncClient(transport=transport, base_url=BASE_URL) as client:
        checked_paths: list[tuple[str, str]] = []
        for path, methods in _iter_routes(app.routes):
            for method in methods:
                if method not in MUTATING_METHODS:
                    continue
                if (method, path) in WEBAUTHN_EXEMPT_ROUTES:
                    continue
                concrete_path = path.replace("{run_id}", "r1").replace("{id}", "1")
                resp = await client.request(method, concrete_path, json={}, headers=headers)
                assert resp.status_code == 403, (
                    f"Mutating route {method} {path} bypassed WebAuthn (status={resp.status_code})"
                )
                checked_paths.append((method, path))
        assert ("POST", "/api/auth/webauthn/ws-ticket") in checked_paths
        assert ("POST", "/api/test-unguarded-mutation") in checked_paths
        assert ("DELETE", "/api/sub/item") in checked_paths
        # Browser delivery loop (#95): Approve & Launch and Sync GitHub Issues both enqueue or
        # mutate factory state, so they must stay behind default-deny step-up
        for delivery_route in (
            ("POST", "/api/tickets/{factory_id}/{issue_number}/approve"),
            ("POST", "/api/github/factories/{factory_id}/sync"),
        ):
            assert delivery_route in checked_paths
            assert delivery_route not in WEBAUTHN_EXEMPT_ROUTES


async def test_approve_and_launch_rejects_without_step_up_and_launches_nothing() -> None:
    """A concrete approve request with a valid CSRF token but no assertion is refused (403)."""
    settings = _prod_settings()
    app = create_main_app(
        settings=settings,
        webauthn_store=InMemoryWebAuthnStore(),
        broker=FakeCredentialBroker(),
    )
    csrf = issue_csrf_token(settings.csrf_secret, settings.owner_user)
    transport = httpx.ASGITransport(app=app, client=("203.0.113.5", 44444))
    async with httpx.AsyncClient(transport=transport, base_url=BASE_URL) as client:
        resp = await client.post(
            "/api/tickets/f1/95/approve",
            json={"expected_body_hash": "h"},
            headers={"X-Forwarded-User": "owner-42", "Origin": BASE_URL, "X-CoDAF-CSRF": csrf},
        )
        sync = await client.post(
            "/api/github/factories/f1/sync",
            headers={"X-Forwarded-User": "owner-42", "Origin": BASE_URL, "X-CoDAF-CSRF": csrf},
        )
    assert resp.status_code == 403
    assert sync.status_code == 403


async def test_path_a_app_exposes_only_6_routes_and_ignores_forwarded_headers() -> None:
    settings = _prod_settings()
    path_a = create_path_a_app(settings=settings, broker=FakeCredentialBroker())
    assert len(PATH_A_ROUTES) == 6

    transport = httpx.ASGITransport(app=path_a)
    async with httpx.AsyncClient(transport=transport, base_url="http://path-a.local") as client:
        # Privileged routes MUST NOT EXIST (404) even with forged X-Forwarded-User!
        for forbidden in (
            ("GET", "/api/me"),
            ("POST", "/api/auth/webauthn/ws-ticket"),
            ("POST", "/api/tickets/f1/1/approve"),
            ("POST", "/api/runs/r1/input"),
            ("POST", "/api/preferences/global"),
        ):
            resp = await client.request(
                forbidden[0],
                forbidden[1],
                headers={"X-Forwarded-User": "owner-42"},
            )
            assert resp.status_code == 404, f"{forbidden} returned {resp.status_code}"

        # Non-privileged Path A routes respond cleanly
        factories = await client.get(
            "/path-a/factories",
            headers={"X-Forwarded-User": "attacker-forged"},
        )
        assert factories.status_code == 200
        assert factories.json()["principal"] == "loopback_cli"
