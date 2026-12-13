"""TDD tests for X-Request-ID, security headers, ErrorEnvelope & WebAuthn bounds (#43, #62)."""

from __future__ import annotations

import httpx
import psycopg

from codaf.app import create_main_app
from codaf.auth.webauthn import MAX_LIVE_CHALLENGES, WebAuthnService
from codaf.config import load_settings
from codaf.db.webauthn_store import PostgresWebAuthnStore
from codaf.protocols import FakeCredentialBroker, InMemoryWebAuthnStore


async def test_security_headers_request_id_and_uniform_error_envelope_on_200_403_and_404(
    db_conn: psycopg.AsyncConnection,
) -> None:
    settings = load_settings(
        {
            "CODAF_DEV_MODE": "false",
            "CODAF_OWNER_USER": "owner-42",
            "CODAF_APP_HOST": "codaf.cloud.databricksapps.com",
        }
    )
    app = create_main_app(
        settings=settings,
        webauthn_store=PostgresWebAuthnStore(db_conn),
        broker=FakeCredentialBroker(),
    )

    # 1. Local peer denial (403 from PeerPolicyMiddleware) MUST still carry X-Request-ID + headers!
    local_transport = httpx.ASGITransport(app=app, client=("127.0.0.1", 55555))
    base = "https://codaf.cloud.databricksapps.com"
    async with httpx.AsyncClient(transport=local_transport, base_url=base) as c:
        denied = await c.get("/api/me", headers={"X-Request-ID": "trace-abc-123"})
        assert denied.status_code == 403
        assert denied.headers["x-request-id"] == "trace-abc-123"
        assert denied.headers["x-content-type-options"] == "nosniff"
        assert denied.headers["referrer-policy"] == "no-referrer"
        assert denied.headers["cross-origin-opener-policy"] == "same-origin"
        assert denied.headers["cross-origin-resource-policy"] == "same-origin"
        assert "camera=()" in denied.headers["permissions-policy"]
        assert "max-age=31536000" in denied.headers["strict-transport-security"]
        assert denied.headers["cache-control"] == "no-store"

    # 2. Remote peer 200 and 503 return ErrorEnvelope + X-Request-ID
    remote_transport = httpx.ASGITransport(app=app, client=("203.0.113.5", 44444))
    async with httpx.AsyncClient(transport=remote_transport, base_url=base) as c:
        ok = await c.get("/api/me", headers={"X-Forwarded-User": "owner-42"})
        assert ok.status_code == 200
        assert ok.headers["x-request-id"].startswith("req_")
        assert ok.headers["cache-control"] == "no-store"

        missing = await c.get("/api/runs/does-not-exist", headers={"X-Forwarded-User": "owner-42"})
        assert missing.status_code == 503  # no DB attached -> 503 + Retry-After + ErrorEnvelope!
        assert missing.headers["retry-after"] == "5"
        body = missing.json()
        assert body["error"]["code"] == "SERVICE_UNAVAILABLE"
        assert body["error"]["request_id"] == missing.headers["x-request-id"]
        assert body["detail"] == body["error"]["message"]


def test_webauthn_challenge_map_is_bounded_against_memory_exhaustion() -> None:
    settings = load_settings({"CODAF_DEV_MODE": "true", "CODAF_OWNER_USER": "owner-42"})
    svc = WebAuthnService(settings=settings, store=InMemoryWebAuthnStore())
    for i in range(MAX_LIVE_CHALLENGES + 25):
        svc.issue_challenge(
            owner_user="owner-42",
            method="POST",
            path_with_query=f"/api/test/{i}",
            body_sha256="a" * 64,
        )
    assert len(svc._challenges) <= MAX_LIVE_CHALLENGES
