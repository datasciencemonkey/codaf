"""TDD tests for #115: resilient GitHub sync/device-flow error mapping (504 / 502 / 429).

Also: a completed device-flow poll wakes the worker (#258).

Real ``httpx.MockTransport`` upstreams + real pgserver ``db_conn``. Every failure response is
asserted to be plain English with zero Bearer token, ``Authorization`` header, or raw upstream
body echoed back to the browser.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from datetime import UTC, datetime
from email.utils import format_datetime
from types import SimpleNamespace

import httpx
import psycopg
import pytest

from codaf.app import create_main_app
from codaf.auth.middleware import issue_csrf_token
from codaf.config import load_settings
from codaf.db.repos import FactoryConfig, FactoryRepo
from codaf.github import client as client_module
from codaf.github.client import GitHubClient
from codaf.github.errors import (
    MAX_RETRY_AFTER_SECONDS,
    GitHubAPIError,
    GitHubNetworkError,
    GitHubRateLimitError,
    GitHubTimeoutError,
    GitHubTransportError,
    is_rate_limited,
    parse_retry_after_seconds,
)
from codaf.github.vault import GitHubAuthError, GitHubTokenVault
from codaf.protocols import FakeCredentialBroker

BASE_URL = "http://localhost:8000"
SECRET_TOKEN = "gho_resilience_secret_tok_115"
DEVICE_CODE = "secret-device-code-115"

SYNC_TIMEOUT_DETAIL = "GitHub timed out while syncing issues. Try again in a moment."
START_TIMEOUT_DETAIL = "GitHub timed out while starting sign-in. Try again in a moment."
POLL_TIMEOUT_DETAIL = "GitHub timed out while checking sign-in. Try again in a moment."
NETWORK_DETAIL = "Could not reach GitHub (network error). Check connectivity and try again."

Handler = Callable[[httpx.Request], httpx.Response]


def _assert_secret_free(resp: httpx.Response) -> None:
    body = resp.text
    assert SECRET_TOKEN not in body
    assert DEVICE_CODE not in body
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
    worker: object | None = None,
) -> tuple[httpx.AsyncClient, dict[str, str]]:
    settings = load_settings({"CODAF_DEV_MODE": "true", "CODAF_DEVELOPER_MODE": "true",
                              "CODAF_OWNER_USER": "owner-42"})
    app = create_main_app(
        settings=settings,
        broker=FakeCredentialBroker(),
    )
    app.state.db_conn = db_conn
    app.state.github_vault = vault
    app.state.worker = worker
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


# --------------------------------------------------------------------------------------------
# /api/github/auth/start + /api/github/auth/poll (GitHub OAuth device flow), and the
# transport-failure table for every surface (sync included)
# --------------------------------------------------------------------------------------------


class _DeviceFlowUpstream:
    """Scriptable GitHub device-flow upstream: any endpoint path can be made to fail on demand."""

    def __init__(self) -> None:
        self.fail: dict[str, Handler] = {}

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path in self.fail:
            return self.fail[path](request)
        if path == "/login/device/code":
            return httpx.Response(
                200,
                json={
                    "device_code": DEVICE_CODE,
                    "user_code": "ABCD-1234",
                    "verification_uri": "https://github.com/login/device",
                    "expires_in": 900,
                    "interval": 5,
                },
            )
        if path == "/login/oauth/access_token":
            return httpx.Response(
                200, json={"access_token": SECRET_TOKEN, "scope": "repo,read:org"}
            )
        if path == "/user":
            return httpx.Response(200, json={"login": "owner-gh", "name": "Owner"})
        return httpx.Response(404, json={"message": "Not Found"})


def _raises(exc_type: type[httpx.TransportError]) -> Handler:
    def fail(request: httpx.Request) -> httpx.Response:
        raise exc_type(f"boom Bearer {SECRET_TOKEN} {DEVICE_CODE}", request=request)

    return fail


def _device_vault(upstream: _DeviceFlowUpstream) -> GitHubTokenVault:
    return GitHubTokenVault(client_id="Iv1.test", transport=httpx.MockTransport(upstream))


# The one transport-failure table: every call site that wraps httpx transport errors (the REST
# client for sync, the vault's device-flow start, token poll and /user lookup) and both families
# (timeout -> 504 with the action's wording, anything else -> 502) map to a fixed, token-free
# detail. ``test_client_wraps_httpx_transport_errors_with_token_free_messages`` below covers the
# typed exception's own message.
@pytest.mark.parametrize(
    ("surface", "exc_type", "status", "detail"),
    [
        ("sync", httpx.ReadTimeout, 504, SYNC_TIMEOUT_DETAIL),
        ("sync", httpx.ConnectError, 502, NETWORK_DETAIL),
        ("/login/device/code", httpx.ConnectTimeout, 504, START_TIMEOUT_DETAIL),
        ("/login/oauth/access_token", httpx.ReadTimeout, 504, POLL_TIMEOUT_DETAIL),
        ("/user", httpx.ReadError, 502, NETWORK_DETAIL),
    ],
)
async def test_transport_failures_map_to_fixed_token_free_statuses(
    db_conn: psycopg.AsyncConnection,
    surface: str,
    exc_type: type[httpx.TransportError],
    status: int,
    detail: str,
) -> None:
    if surface == "sync":

        def handler(request: httpx.Request) -> httpx.Response:
            assert request.headers["Authorization"] == f"Bearer {SECRET_TOKEN}"
            raise exc_type(f"boom Authorization: Bearer {SECRET_TOKEN}", request=request)

        client, headers = await _sync_client(db_conn, handler)
        async with client:
            resp = await client.post("/api/github/factories/f1/sync", headers=headers)
        assert (resp.status_code, resp.json()["detail"]) == (status, detail)
        _assert_secret_free(resp)
        assert await _tickets_count(db_conn) == 0
        return

    upstream = _DeviceFlowUpstream()
    vault = _device_vault(upstream)
    client, headers = _app_client(db_conn, vault)
    async with client:
        if surface == "/login/device/code":
            upstream.fail[surface] = _raises(exc_type)
            resp = await client.post("/api/github/auth/start", headers=headers)
            assert (resp.status_code, resp.json()["detail"]) == (status, detail)
            _assert_secret_free(resp)
            return

        started = await client.post("/api/github/auth/start", headers=headers)
        assert started.status_code == 200
        flow_id = started.json()["flow_id"]
        upstream.fail[surface] = _raises(exc_type)
        resp = await client.post(
            "/api/github/auth/poll", headers=headers, json={"flow_id": flow_id}
        )
        assert (resp.status_code, resp.json()["detail"]) == (status, detail)
        _assert_secret_free(resp)
        assert vault.status()["authenticated"] is False

        # A transient glitch must not burn the server-side flow: the next poll signs in
        upstream.fail.clear()
        done = await client.post(
            "/api/github/auth/poll", headers=headers, json={"flow_id": flow_id}
        )
        assert done.status_code == 200
        assert done.json()["status"] == "authenticated"
        _assert_secret_free(done)


async def test_device_flow_start_and_poll_rate_limits_map_to_429(
    db_conn: psycopg.AsyncConnection,
) -> None:
    # The vault checks for a rate limit after both the start and the token-poll requests
    upstream = _DeviceFlowUpstream()
    client, headers = _app_client(db_conn, _device_vault(upstream))
    async with client:
        upstream.fail["/login/device/code"] = lambda request: httpx.Response(
            429, headers={"Retry-After": "30"}, json={"message": f"slow down {SECRET_TOKEN}"}
        )
        resp = await client.post("/api/github/auth/start", headers=headers)
        assert resp.status_code == 429
        assert resp.headers["Retry-After"] == "30"
        assert resp.json()["detail"] == "GitHub API rate limit reached — try again in ~30 s."
        _assert_secret_free(resp)

        upstream.fail.clear()
        started = await client.post("/api/github/auth/start", headers=headers)
        flow_id = started.json()["flow_id"]
        reset_epoch = int(time.time()) + 5 * 60
        upstream.fail["/login/oauth/access_token"] = lambda request: httpx.Response(
            429, headers={"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": str(reset_epoch)}
        )
        resp = await client.post(
            "/api/github/auth/poll", headers=headers, json={"flow_id": flow_id}
        )
    assert resp.status_code == 429
    assert resp.json()["detail"] == "GitHub API rate limit reached — resets in ~5 min."
    assert 5 * 60 - 5 <= int(resp.headers["Retry-After"]) <= 5 * 60
    _assert_secret_free(resp)


async def test_device_flow_existing_400_and_503_semantics_unchanged(
    db_conn: psycopg.AsyncConnection,
) -> None:
    upstream = _DeviceFlowUpstream()
    upstream.fail["/login/device/code"] = lambda request: httpx.Response(500, text="oops")
    client, headers = _app_client(db_conn, _device_vault(upstream))
    async with client:
        failed = await client.post("/api/github/auth/start", headers=headers)
        assert failed.status_code == 400
        assert failed.json()["detail"] == "GitHub device flow start failed (500)"

        unknown = await client.post(
            "/api/github/auth/poll", headers=headers, json={"flow_id": "nope"}
        )
        assert unknown.status_code == 400
        assert unknown.json()["detail"] == "Unknown or expired GitHub device flow_id"

    client, headers = _app_client(db_conn, GitHubTokenVault(client_id=""))
    async with client:
        unconfigured = await client.post("/api/github/auth/start", headers=headers)
        assert unconfigured.status_code == 503


async def test_device_flow_start_answers_already_connected_without_asking_github(
    db_conn: psycopg.AsyncConnection,
) -> None:
    # #220: a held token means there is nothing to start; a new flow's polls could only fail
    upstream = _DeviceFlowUpstream()
    upstream.fail["/login/device/code"] = lambda request: pytest.fail("asked GitHub anyway")
    vault = _device_vault(upstream)
    vault.set_token_for_testing(SECRET_TOKEN)
    client, headers = _app_client(db_conn, vault)
    async with client:
        resp = await client.post("/api/github/auth/start", headers=headers)
    assert (resp.status_code, resp.json()["detail"]) == (409, "GitHub is already connected.")
    assert vault.status()["authenticated"] is True
    _assert_secret_free(resp)


async def test_connecting_github_wakes_the_worker(db_conn: psycopg.AsyncConnection) -> None:
    # #258: runs held for GitHub start as soon as it is connected, not on the next 60 s tick
    woken: list[bool] = []
    worker = SimpleNamespace(wake=lambda: woken.append(True))
    client, headers = _app_client(db_conn, _device_vault(_DeviceFlowUpstream()), worker=worker)
    async with client:
        started = await client.post("/api/github/auth/start", headers=headers)
        assert woken == []
        done = await client.post(
            "/api/github/auth/poll", headers=headers, json={"flow_id": started.json()["flow_id"]}
        )
    assert done.json()["status"] == "authenticated" and woken == [True]


# --------------------------------------------------------------------------------------------
# Typed error taxonomy & safe header parsing (unit level)
# --------------------------------------------------------------------------------------------


def test_typed_errors_keep_backwards_compatible_hierarchy() -> None:
    assert client_module.GitHubAPIError is GitHubAPIError
    assert issubclass(GitHubRateLimitError, GitHubAPIError)
    assert issubclass(GitHubRateLimitError, RuntimeError)
    for cls in (GitHubTimeoutError, GitHubNetworkError):
        assert issubclass(cls, GitHubTransportError)
        assert issubclass(cls, RuntimeError)
        assert not issubclass(cls, GitHubAPIError)
        assert not issubclass(cls, GitHubAuthError)
    err = GitHubRateLimitError(429, retry_after_seconds=45)
    assert (err.status_code, err.retry_after_seconds) == (429, 45)
    assert str(err) == "GitHub API error (429): API rate limit exceeded"


@pytest.mark.parametrize(
    ("exc_type", "expected"),
    [(httpx.ReadTimeout, GitHubTimeoutError), (httpx.ConnectError, GitHubNetworkError)],
)
async def test_client_wraps_httpx_transport_errors_with_token_free_messages(
    exc_type: type[httpx.TransportError], expected: type[GitHubTransportError]
) -> None:
    vault = GitHubTokenVault(client_id="Iv1.test")
    vault.set_token_for_testing(SECRET_TOKEN)
    client = GitHubClient(vault, transport=httpx.MockTransport(_raises(exc_type)))
    with pytest.raises(expected) as info:
        await client.list_open_issues("org/repo")
    assert SECRET_TOKEN not in str(info.value)
    assert "boom" not in str(info.value)
    assert exc_type.__name__ in str(info.value)


NOW = 1_800_000_000.0


@pytest.mark.parametrize(
    ("headers", "expected"),
    [
        # Retry-After: delta seconds (trimmed), HTTP-date, elapsed, unparseable, digit-count cap
        ({"retry-after": " 7 "}, 7),
        ({"Retry-After": format_datetime(datetime.fromtimestamp(NOW + 90, UTC), usegmt=True)}, 90),
        ({"Retry-After": "0"}, None),
        ({"Retry-After": "soon"}, None),
        ({"Retry-After": "9" * 50}, MAX_RETRY_AFTER_SECONDS),
        # X-RateLimit-Reset: non-integer epoch, already elapsed, clamped to the max
        ({"X-RateLimit-Reset": "1.8e9"}, None),
        ({"X-RateLimit-Reset": str(int(NOW) - 10)}, None),
        ({"X-RateLimit-Reset": str(int(NOW) + 10 * 24 * 3600)}, MAX_RETRY_AFTER_SECONDS),
        # Retry-After wins; a bad one falls back to the reset epoch
        ({"Retry-After": "30", "X-RateLimit-Reset": str(int(NOW) + 600)}, 30),
        ({"Retry-After": "garbage", "X-RateLimit-Reset": str(int(NOW) + 600)}, 600),
    ],
)
def test_parse_retry_after_seconds_is_safe_and_bounded(
    headers: dict[str, str], expected: int | None
) -> None:
    assert parse_retry_after_seconds(httpx.Headers(headers), now=NOW) == expected


def test_parse_retry_after_rejects_non_ascii_digits_from_the_wire() -> None:
    # Wire header bytes decode as UTF-8; full-width "45" passes str.isdigit() but must not parse
    headers = httpx.Headers([(b"Retry-After", "\uff14\uff15".encode())])
    assert headers.get("retry-after") == "\uff14\uff15"
    assert parse_retry_after_seconds(headers, now=NOW) is None


@pytest.mark.parametrize(
    ("status", "headers", "expected"),
    [
        (429, {}, True),
        (403, {"X-RateLimit-Remaining": "0"}, True),
        (403, {"Retry-After": "60"}, True),
        (403, {"X-RateLimit-Remaining": "4999"}, False),
        # Only 403 reads the headers: other statuses are never a rate limit
        (404, {"X-RateLimit-Remaining": "0"}, False),
        (500, {"Retry-After": "5"}, False),
    ],
)
def test_is_rate_limited_never_misclassifies_plain_403(
    status: int, headers: dict[str, str], expected: bool
) -> None:
    assert is_rate_limited(httpx.Response(status, headers=headers)) is expected
