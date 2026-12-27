"""TDD tests for PeerPolicyMiddleware and TrustBoundaryMiddleware."""

from __future__ import annotations

import ipaddress

import httpx
import pytest
from fastapi import FastAPI, Request

from codaf.auth.middleware import (
    TrustBoundaryMiddleware,
    build_csp_header,
    issue_csrf_token,
    verify_csrf_token,
)
from codaf.auth.peer import PeerPolicyMiddleware, is_rejected_local, normalize_ip
from codaf.config import load_settings
from codaf.terminal.bearer_sidecar import OboTokenCache


def _prod_settings(**overrides: str):
    env = {
        "CODAF_DEV_MODE": "false",
        "CODAF_OWNER_USER": "owner-uid-42",
        "CODAF_APP_HOST": "codaf.cloud.databricksapps.com",
        "CODAF_CSRF_SECRET": "test-csrf-secret-32-bytes-minimum",
    }
    env.update(overrides)
    return load_settings(env)


def _build_test_app(settings, *, local_ips=None, jwks_verifier=None) -> FastAPI:
    app = FastAPI()

    @app.get("/api/health")
    async def health():
        return {"status": "ok"}

    @app.get("/api/me")
    async def me(request: Request):
        return {"principal": request.scope["state"]["principal"]}

    @app.post("/api/echo")
    async def echo(request: Request):
        body = await request.body()
        return {
            "len": len(body),
            "sha256": request.scope["state"]["raw_body_sha256"],
        }

    app.add_middleware(TrustBoundaryMiddleware, settings=settings, jwks_verifier=jwks_verifier)
    app.add_middleware(PeerPolicyMiddleware, settings=settings, local_ips=local_ips)
    return app


def test_normalize_ip_and_reject_local_covers_all_loopback_and_local_interfaces() -> None:
    local_if_ip = ipaddress.ip_address("10.20.30.40")
    local_ips = frozenset({local_if_ip})

    assert normalize_ip("::ffff:127.0.0.1") == ipaddress.ip_address("127.0.0.1")
    assert normalize_ip("::ffff:10.20.30.40") == local_if_ip

    for blocked in (
        "127.0.0.1",
        "127.0.0.2",
        "127.255.255.254",
        "::1",
        "::ffff:127.0.0.2",
        "169.254.169.254",
        "fe80::1",
        "10.20.30.40",
        "::ffff:10.20.30.40",
    ):
        assert is_rejected_local(normalize_ip(blocked), local_ips) is True, blocked

    assert is_rejected_local(normalize_ip("198.51.100.7"), local_ips) is False


async def test_peer_policy_rejects_local_and_non_loopback_interface_ips() -> None:
    settings = _prod_settings()
    local_ips = frozenset({ipaddress.ip_address("10.42.0.9")})
    app = _build_test_app(settings, local_ips=local_ips)

    for peer in ("127.0.0.1", "127.0.0.2", "::1", "::ffff:127.0.0.1", "10.42.0.9"):
        transport = httpx.ASGITransport(app=app, client=(peer, 54321))
        async with httpx.AsyncClient(
            transport=transport, base_url="https://codaf.cloud.databricksapps.com"
        ) as client:
            # Forged X-Forwarded-For must NOT fool PeerPolicyMiddleware
            resp = await client.get(
                "/api/me",
                headers={
                    "X-Forwarded-User": "owner-uid-42",
                    "X-Forwarded-For": "203.0.113.10",
                },
            )
            assert resp.status_code == 403, f"expected 403 for peer={peer}, got {resp.status_code}"

    # External proxy IP succeeds
    transport = httpx.ASGITransport(app=app, client=("203.0.113.10", 54321))
    async with httpx.AsyncClient(
        transport=transport, base_url="https://codaf.cloud.databricksapps.com"
    ) as client:
        resp = await client.get("/api/me", headers={"X-Forwarded-User": "owner-uid-42"})
        assert resp.status_code == 200
        assert resp.json() == {"principal": "owner_browser"}


async def test_peer_policy_allow_cidrs_mode() -> None:
    settings = _prod_settings(
        CODAF_PEER_POLICY="allow_cidrs",
        CODAF_ALLOWED_PEER_CIDRS="198.51.100.0/24",
    )
    app = _build_test_app(settings, local_ips=frozenset())

    bad = httpx.ASGITransport(app=app, client=("203.0.113.9", 50000))
    async with httpx.AsyncClient(
        transport=bad, base_url="https://codaf.cloud.databricksapps.com"
    ) as client:
        r = await client.get("/api/me", headers={"X-Forwarded-User": "owner-uid-42"})
        assert r.status_code == 403

    good = httpx.ASGITransport(app=app, client=("198.51.100.42", 50000))
    async with httpx.AsyncClient(
        transport=good, base_url="https://codaf.cloud.databricksapps.com"
    ) as client:
        r = await client.get("/api/me", headers={"X-Forwarded-User": "owner-uid-42"})
        assert r.status_code == 200


async def test_trust_boundary_enforces_owner_origin_csrf_body_limit_and_csp() -> None:
    settings = _prod_settings(CODAF_PEER_POLICY="off")
    app = _build_test_app(settings, local_ips=frozenset())
    csrf = issue_csrf_token(settings.csrf_secret, settings.owner_user)
    assert verify_csrf_token(settings.csrf_secret, settings.owner_user, csrf) is True
    assert verify_csrf_token(settings.csrf_secret, settings.owner_user, "bad") is False

    transport = httpx.ASGITransport(app=app, client=("203.0.113.10", 50000))
    async with httpx.AsyncClient(
        transport=transport, base_url="https://codaf.cloud.databricksapps.com"
    ) as client:
        # Health is unauthenticated and carries strict CSP
        h = await client.get("/api/health")
        assert h.status_code == 200
        csp = h.headers["content-security-policy"]
        assert csp == build_csp_header("codaf.cloud.databricksapps.com")
        assert "connect-src 'self' wss://codaf.cloud.databricksapps.com" in csp
        assert "base-uri 'none'" in csp
        assert "form-action 'self'" in csp
        assert "script-src 'self'" in csp
        assert "style-src 'self' 'unsafe-inline'" in csp

        # Wrong owner rejected
        r = await client.get("/api/me", headers={"X-Forwarded-User": "attacker"})
        assert r.status_code == 403

        # Missing Origin rejected on POST
        r = await client.post(
            "/api/echo",
            content=b'{"x":1}',
            headers={"X-Forwarded-User": "owner-uid-42", "X-CoDAF-CSRF": csrf},
        )
        assert r.status_code == 403

        # Wrong Origin rejected on POST
        r = await client.post(
            "/api/echo",
            content=b'{"x":1}',
            headers={
                "X-Forwarded-User": "owner-uid-42",
                "Origin": "https://evil.example.com",
                "X-CoDAF-CSRF": csrf,
            },
        )
        assert r.status_code == 403

        # Missing CSRF rejected on POST
        r = await client.post(
            "/api/echo",
            content=b'{"x":1}',
            headers={
                "X-Forwarded-User": "owner-uid-42",
                "Origin": "https://codaf.cloud.databricksapps.com",
            },
        )
        assert r.status_code == 403

        # Valid POST succeeds and hashes raw body
        r = await client.post(
            "/api/echo",
            content=b'{"x":1}',
            headers={
                "X-Forwarded-User": "owner-uid-42",
                "Origin": "https://codaf.cloud.databricksapps.com",
                "X-CoDAF-CSRF": csrf,
            },
        )
        assert r.status_code == 200
        assert r.json()["len"] == 7
        assert len(r.json()["sha256"]) == 64

        # Oversized body (> 1 MB) fails fast with 413
        big = b"a" * (settings.max_body_bytes + 1)
        r = await client.post(
            "/api/echo",
            content=big,
            headers={
                "X-Forwarded-User": "owner-uid-42",
                "Origin": "https://codaf.cloud.databricksapps.com",
                "X-CoDAF-CSRF": csrf,
            },
        )
        assert r.status_code == 413


async def test_jwks_verifier_hook_rejects_invalid_access_token() -> None:
    async def reject_bad_token(token: str) -> dict[str, str] | None:
        return {"sub": "owner-uid-42"} if token == "valid-jwt" else None

    settings = _prod_settings(CODAF_PEER_POLICY="off")
    app = _build_test_app(settings, local_ips=frozenset(), jwks_verifier=reject_bad_token)
    transport = httpx.ASGITransport(app=app, client=("203.0.113.10", 50000))
    async with httpx.AsyncClient(
        transport=transport, base_url="https://codaf.cloud.databricksapps.com"
    ) as client:
        r1 = await client.get(
            "/api/me",
            headers={"X-Forwarded-User": "owner-uid-42", "X-Forwarded-Access-Token": "forged"},
        )
        assert r1.status_code == 403

        r2 = await client.get(
            "/api/me",
            headers={"X-Forwarded-User": "owner-uid-42", "X-Forwarded-Access-Token": "valid-jwt"},
        )
        assert r2.status_code == 200


@pytest.mark.parametrize(
    ("user", "sub"),
    [("attacker", None), ("attacker", "attacker"), ("owner-uid-42", "attacker"),
     ("owner-uid-42", "unverified")],
)
async def test_only_the_owners_token_reaches_the_token_cache(user: str, sub: str | None) -> None:
    """Whoever's token is cached is the one background work runs as."""

    async def claims(token: str) -> dict[str, str] | None:
        if token == "owner-token":
            return {"sub": "owner-uid-42"}
        return None if sub == "unverified" else {"sub": str(sub)}

    app = _build_test_app(
        _prod_settings(CODAF_PEER_POLICY="off"), local_ips=frozenset(),
        jwks_verifier=claims if sub else None,
    )
    app.state.obo_token_cache = cache = OboTokenCache()

    async def get(user: str, token: str) -> int:
        headers = {"X-Forwarded-User": user, "X-Forwarded-Access-Token": token}
        return (await client.get("/api/me", headers=headers)).status_code

    transport = httpx.ASGITransport(app=app, client=("203.0.113.10", 50000))
    async with httpx.AsyncClient(
        transport=transport, base_url="https://codaf.cloud.databricksapps.com"
    ) as client:
        assert (await get(user, "other-token"), cache.get()) == (403, None)
        assert (await get("owner-uid-42", "owner-token"), cache.get()) == (200, "owner-token")
        assert (await get(user, "other-token"), cache.get()) == (403, "owner-token")


def test_a_cached_token_lives_55_minutes_unless_told_otherwise() -> None:
    now = 0.0
    cache = OboTokenCache(clock=lambda: now)
    cache.update("owner-token")
    now = 3299.0
    assert cache.get() == "owner-token"
    now = 3300.0
    assert cache.get() is None
