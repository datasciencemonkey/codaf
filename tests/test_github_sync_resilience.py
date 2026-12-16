"""TDD tests for #115: resilient GitHub sync/device-flow error mapping (504 / 502 / 429).

Real ``httpx.MockTransport`` upstreams + real pgserver ``db_conn``. Every failure response is
asserted to be plain English with zero Bearer token, ``Authorization`` header, or raw upstream
body echoed back to the browser.
"""

from __future__ import annotations

import time
from collections.abc import Callable

import httpx
import psycopg
import pytest

from codaf.app import create_main_app
from codaf.auth.middleware import issue_csrf_token
from codaf.config import load_settings
from codaf.db.repos import FactoryConfig, FactoryRepo
from codaf.db.webauthn_store import PostgresWebAuthnStore
from codaf.github.vault import GitHubTokenVault
from codaf.protocols import FakeCredentialBroker

BASE_URL = "http://localhost:8000"
SECRET_TOKEN = "gho_resilience_secret_tok_115"
ISSUES_PATH = "/repos/org/repo/issues"

SYNC_TIMEOUT_DETAIL = "GitHub timed out while syncing issues. Try again in a moment."
NETWORK_DETAIL = "Could not reach GitHub (network error). Check connectivity and try again."

Handler = Callable[[httpx.Request], httpx.Response]


def _assert_secret_free(resp: httpx.Response) -> None:
    body = resp.text
    assert SECRET_TOKEN not in body
    assert "Bearer" not in body
    assert "Authorization" not in body
    for value in resp.headers.values():
        assert SECRET_TOKEN not in value


async def _seed_factory(db_conn: psycopg.AsyncConnection) -> None:
    await FactoryRepo(db_conn).upsert_factory(
        factory_id="f1",
        team_id="t1",
        launched_by="owner-42",
        owner="owner-42",
        name="Factory 1",
        config=FactoryConfig(intent="Ship CoDAF", repo="org/repo"),
    )


async def _sync_client(
    db_conn: psycopg.AsyncConnection, handler: Handler
) -> tuple[httpx.AsyncClient, dict[str, str]]:
    await _seed_factory(db_conn)
    vault = GitHubTokenVault(client_id="Iv1.test")
    vault.set_token_for_testing(SECRET_TOKEN)
    return _app_client(db_conn, vault, httpx.MockTransport(handler))


def _app_client(
    db_conn: psycopg.AsyncConnection,
    vault: GitHubTokenVault,
    transport: httpx.MockTransport | None = None,
) -> tuple[httpx.AsyncClient, dict[str, str]]:
    settings = load_settings({"CODAF_DEV_MODE": "true", "CODAF_OWNER_USER": "owner-42"})
    app = create_main_app(
        settings=settings,
        webauthn_store=PostgresWebAuthnStore(db_conn),
        broker=FakeCredentialBroker(),
    )
    app.state.db_conn = db_conn
    app.state.github_vault = vault
    app.state.github_transport = transport
    csrf = issue_csrf_token(settings.csrf_secret, "owner-42")
    headers = {"X-Forwarded-User": "owner-42", "Origin": BASE_URL, "X-CoDAF-CSRF": csrf}
    client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, client=("203.0.113.5", 44444)),
        base_url=BASE_URL,
    )
    return client, headers


async def _tickets_count(db_conn: psycopg.AsyncConnection) -> int:
    cur = await db_conn.execute("SELECT count(*) FROM codaf.tickets WHERE factory_id = 'f1'")
    row = await cur.fetchone()
    assert row is not None
    return int(row[0])


# --------------------------------------------------------------------------------------------
# /api/github/factories/{factory_id}/sync
# --------------------------------------------------------------------------------------------


async def test_sync_read_timeout_maps_to_504_plain_message_without_token(
    db_conn: psycopg.AsyncConnection,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == f"Bearer {SECRET_TOKEN}"
        raise httpx.ReadTimeout(f"read timed out (Bearer {SECRET_TOKEN})", request=request)

    client, headers = await _sync_client(db_conn, handler)
    async with client:
        resp = await client.post("/api/github/factories/f1/sync", headers=headers)
    assert resp.status_code == 504
    assert resp.json()["detail"] == SYNC_TIMEOUT_DETAIL
    _assert_secret_free(resp)
    assert await _tickets_count(db_conn) == 0


async def test_sync_connect_error_maps_to_502_plain_message_without_token(
    db_conn: psycopg.AsyncConnection,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(
            f"[Errno 111] Connection refused Authorization: Bearer {SECRET_TOKEN}",
            request=request,
        )

    client, headers = await _sync_client(db_conn, handler)
    async with client:
        resp = await client.post("/api/github/factories/f1/sync", headers=headers)
    assert resp.status_code == 502
    assert resp.json()["detail"] == NETWORK_DETAIL
    _assert_secret_free(resp)
    assert await _tickets_count(db_conn) == 0


async def test_sync_primary_rate_limit_403_maps_to_429_with_reset_window(
    db_conn: psycopg.AsyncConnection,
) -> None:
    reset_epoch = int(time.time()) + 12 * 60

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            403,
            headers={
                "X-RateLimit-Limit": "5000",
                "X-RateLimit-Remaining": "0",
                "X-RateLimit-Reset": str(reset_epoch),
            },
            # Untrusted upstream body deliberately echoes the token: it must NOT be reflected
            json={"message": f"API rate limit exceeded for {SECRET_TOKEN}"},
        )

    client, headers = await _sync_client(db_conn, handler)
    async with client:
        resp = await client.post("/api/github/factories/f1/sync", headers=headers)
    assert resp.status_code == 429
    assert resp.json()["detail"] == "GitHub API rate limit reached — resets in ~12 min."
    retry_after = int(resp.headers["Retry-After"])
    assert 12 * 60 - 5 <= retry_after <= 12 * 60
    _assert_secret_free(resp)


async def test_sync_429_with_retry_after_maps_to_429_and_forwards_header(
    db_conn: psycopg.AsyncConnection,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            429,
            headers={"Retry-After": "45"},
            text=f"<html>Too Many Requests {SECRET_TOKEN}</html>",
        )

    client, headers = await _sync_client(db_conn, handler)
    async with client:
        resp = await client.post("/api/github/factories/f1/sync", headers=headers)
    assert resp.status_code == 429
    assert resp.headers["Retry-After"] == "45"
    assert resp.json()["detail"] == "GitHub API rate limit reached — try again in ~45 s."
    _assert_secret_free(resp)


async def test_sync_secondary_rate_limit_403_with_retry_after_maps_to_429(
    db_conn: psycopg.AsyncConnection,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            403,
            headers={"Retry-After": "120"},
            json={"message": "You have exceeded a secondary rate limit."},
        )

    client, headers = await _sync_client(db_conn, handler)
    async with client:
        resp = await client.post("/api/github/factories/f1/sync", headers=headers)
    assert resp.status_code == 429
    assert resp.headers["Retry-After"] == "120"
    assert resp.json()["detail"] == "GitHub API rate limit reached — resets in ~2 min."


async def test_sync_429_without_any_reset_hint_says_try_again_shortly(
    db_conn: psycopg.AsyncConnection,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, headers={"Retry-After": "soon-ish"}, json={"message": "slow"})

    client, headers = await _sync_client(db_conn, handler)
    async with client:
        resp = await client.post("/api/github/factories/f1/sync", headers=headers)
    assert resp.status_code == 429
    assert "Retry-After" not in resp.headers
    assert resp.json()["detail"] == "GitHub API rate limit reached — try again shortly."


async def test_sync_plain_403_without_rate_limit_headers_stays_502(
    db_conn: psycopg.AsyncConnection,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            403,
            headers={"X-RateLimit-Remaining": "4999", "X-RateLimit-Reset": "1700000000"},
            json={"message": "Resource not accessible by integration"},
        )

    client, headers = await _sync_client(db_conn, handler)
    async with client:
        resp = await client.post("/api/github/factories/f1/sync", headers=headers)
    assert resp.status_code == 502
    assert resp.json()["detail"] == "GitHub API error (403): Resource not accessible by integration"
    assert "Retry-After" not in resp.headers


async def test_sync_non_json_upstream_error_body_is_never_echoed(
    db_conn: psycopg.AsyncConnection,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            500,
            text=f"<html><pre>Authorization: Bearer {SECRET_TOKEN}</pre></html>",
        )

    client, headers = await _sync_client(db_conn, handler)
    async with client:
        resp = await client.post("/api/github/factories/f1/sync", headers=headers)
    assert resp.status_code == 502
    assert resp.json()["detail"] == "GitHub API error (500): Internal Server Error"
    _assert_secret_free(resp)


async def test_sync_json_error_message_echoing_token_is_redacted(
    db_conn: psycopg.AsyncConnection,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={"message": f"Not Found for token {SECRET_TOKEN}"})

    client, headers = await _sync_client(db_conn, handler)
    async with client:
        resp = await client.post("/api/github/factories/f1/sync", headers=headers)
    assert resp.status_code == 502
    assert resp.json()["detail"] == "GitHub API error (404): Not Found for token [redacted]"
    _assert_secret_free(resp)


@pytest.mark.parametrize(
    ("exc_type", "status", "detail"),
    [
        (httpx.ConnectTimeout, 504, SYNC_TIMEOUT_DETAIL),
        (httpx.PoolTimeout, 504, SYNC_TIMEOUT_DETAIL),
        (httpx.ReadError, 502, NETWORK_DETAIL),
        (httpx.RemoteProtocolError, 502, NETWORK_DETAIL),
    ],
)
async def test_sync_maps_every_httpx_transport_failure_family(
    db_conn: psycopg.AsyncConnection,
    exc_type: type[httpx.TransportError],
    status: int,
    detail: str,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise exc_type(f"boom {SECRET_TOKEN}", request=request)

    client, headers = await _sync_client(db_conn, handler)
    async with client:
        resp = await client.post("/api/github/factories/f1/sync", headers=headers)
    assert resp.status_code == status
    assert resp.json()["detail"] == detail
    _assert_secret_free(resp)


async def test_sync_signed_out_and_missing_factory_semantics_unchanged(
    db_conn: psycopg.AsyncConnection,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:  # pragma: no cover - never reached
        raise AssertionError("signed-out sync must not touch the network")

    await _seed_factory(db_conn)
    signed_out = GitHubTokenVault(client_id="Iv1.test")
    client, headers = _app_client(db_conn, signed_out, httpx.MockTransport(handler))
    async with client:
        resp = await client.post("/api/github/factories/f1/sync", headers=headers)
        assert resp.status_code == 401
        missing = await client.post("/api/github/factories/nope/sync", headers=headers)
        assert missing.status_code == 404
