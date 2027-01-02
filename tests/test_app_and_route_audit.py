"""Auto-router registry, /api/health, /api/me, the behavioural route audit, and Path A.

The route audit is the proof for AGENTS.md invariant 2 (PartyFact §12, #193): with passkeys
gone, every mutating route on the main TCP app needs the bound owner (`X-Forwarded-User` and the
JWKS-verified `sub`), an allowed `Origin` and the owner's HMAC CSRF token, and every route but
health and the claim screen is closed until the install is claimed (#189). Each request goes
through the real middleware stack; a sentinel at the bottom of it shows what got through.
"""

from __future__ import annotations

from collections.abc import Iterator

import httpx
import psycopg
import pytest
from fastapi import APIRouter, FastAPI
from starlette.middleware import Middleware
from starlette.responses import JSONResponse
from starlette.routing import BaseRoute, Route, WebSocketRoute
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from codaf.api.path_a_app import PATH_A_ROUTES, create_path_a_app
from codaf.app import create_main_app
from codaf.auth.install_owner import InstallOwnerBinding
from codaf.auth.middleware import (
    CLAIM_API_ROUTES,
    CLAIM_PAGE_ROUTES,
    MUTATING_METHODS,
    issue_claim_csrf_token,
    issue_csrf_token,
)
from codaf.config import load_settings
from codaf.protocols import FakeCredentialBroker

BASE_URL = "https://codaf.cloud.databricksapps.com"
OWNER = "owner-42"
OWNER_SUB = "owner@example.com"
CSRF_SECRET = "secret-for-tests-only-32-bytes!!"
HEALTH_ROUTES = frozenset({("GET", "/api/health"), ("GET", "/api/health/ready")})
# Pinned here, not read from the code under test: widening the middleware's open lists must fail.
OPEN_CLAIM_PAGE = frozenset(
    {("GET", "/claim"), ("GET", "/claim/claim.js"), ("GET", "/claim/claim.css")}
)
OPEN_CLAIM_API = frozenset({("GET", "/api/install/status"), ("POST", "/api/install/claim")})
DEVELOPER = {"CODAF_BUILD_VARIANT": "dev", "CODAF_DEVELOPER_MODE": "true"}  # #373
WS_REFUSED = 4403  # TrustBoundaryMiddleware's close code
WS_REACHED = 4999  # the sentinel's close code
# #344: the one route whose POST needs no CSRF token. Pinned here, like the claim routes.
MCP_ROUTE = ("POST", "/mcp")
# #375: the one route whose body may pass 1 MiB. Pinned here, like the others.
UPLOAD_ROUTE = ("POST", "/api/validations/{validation_id}/files")
_JSON = {"Content-Type": "application/json"}
MCP_CLIENT = {"X-Forwarded-User": OWNER, "X-Forwarded-Access-Token": f"tok:{OWNER_SUB}", **_JSON}
MCP_ALLOWED = {
    "the app's own Origin": {**MCP_CLIENT, "Origin": BASE_URL, "Sec-Fetch-Site": "same-origin"},
    "Sec-Fetch-Site none": {**MCP_CLIENT, "Sec-Fetch-Site": "none"},
    "JSON with charset": {**MCP_CLIENT, "Content-Type": "application/json; charset=utf-8"},
}
MCP_REFUSALS = {
    "foreign Origin": {**MCP_CLIENT, "Origin": "https://evil.example"},
    "Origin null": {**MCP_CLIENT, "Origin": "null"},
    "no Content-Type": {k: v for k, v in MCP_CLIENT.items() if k != "Content-Type"},
    "form Content-Type": {**MCP_CLIENT, "Content-Type": "application/x-www-form-urlencoded"},
    "text/plain": {**MCP_CLIENT, "Content-Type": "text/plain; application/json"},
    "JSON in another charset": {**MCP_CLIENT, "Content-Type": "application/json; charset=utf-7"},
    "cross-site fetch": {**MCP_CLIENT, "Sec-Fetch-Site": "cross-site"},
    "same-site fetch": {**MCP_CLIENT, "Sec-Fetch-Site": "same-site"},
    "a cookie": {**MCP_CLIENT, "Cookie": "session=1"},
}


def _pinned(text: str) -> frozenset[tuple[str, str]]:
    return frozenset((m, p) for m, p in (line.split() for line in text.strip().splitlines()))


# #373: every route of the validation app (developer mode off), exactly. A new route is added to
# one of these two lists on purpose.
VALIDATION_ROUTES = _pinned("""
GET /
GET /api/a2ui/conversations
GET /api/a2ui/conversations/{conversation_id}
POST /api/a2ui/event
GET /api/a2ui/stream/{surface_id}
POST /api/a2ui/turn
GET /api/agent
PUT /api/agent/builtin-skills
GET /api/agentbricks/invocations/{invocation_id}
GET /api/agentbricks/invocations/{invocation_id}/events
GET /api/auth/status
GET /api/connections
GET /api/conversation
GET /api/conversation/earlier
GET /api/conversation/earlier/{conversation_id}
POST /api/conversation/memory/reset
POST /api/conversation/new
GET /api/health
GET /api/health/ready
POST /api/install/claim
GET /api/install/status
GET /api/me
GET /api/preferences
POST /api/preferences/suggest
DELETE /api/preferences/{pref_id}
POST /api/preferences/{pref_id}/activate
POST /api/preferences/{pref_id}/promote
GET /api/setup/status
GET /api/skills
GET /api/skills/additions/{addition_id}
GET /api/validations
POST /api/validations
GET /api/validations/attempts
GET /api/validations/settings
PUT /api/validations/settings
GET /api/validations/settings/models
PUT /api/validations/settings/models
POST /api/validations/settings/models/check
DELETE /api/validations/{validation_id}
GET /api/validations/{validation_id}
POST /api/validations/{validation_id}/alerts/{alert_id}/seen
POST /api/validations/{validation_id}/check
POST /api/validations/{validation_id}/cycles
PUT /api/validations/{validation_id}/expectations
PUT /api/validations/{validation_id}/facts/{fact_id}
POST /api/validations/{validation_id}/files
DELETE /api/validations/{validation_id}/files/{file_id}
GET /api/validations/{validation_id}/files/{file_id}/content
GET /api/validations/{validation_id}/interview
POST /api/validations/{validation_id}/interview
PUT /api/validations/{validation_id}/interview
POST /api/validations/{validation_id}/interview/confirm
POST /api/validations/{validation_id}/items/{item_id}/claim
POST /api/validations/{validation_id}/claims
GET /api/validations/{validation_id}/package
GET /api/validations/{validation_id}/package/content
POST /api/validations/{validation_id}/package/approve
PUT /api/validations/{validation_id}/package/seen-secret
POST /api/validations/{validation_id}/package/send
POST /api/validations/{validation_id}/points
PUT /api/validations/{validation_id}/points
PUT /api/validations/{validation_id}/points/{point_id}
POST /api/validations/{validation_id}/points/{point_id}/back
POST /api/validations/{validation_id}/questions
DELETE /api/validations/{validation_id}/questions/{question_id}
PUT /api/validations/{validation_id}/questions/{question_id}
GET /api/validations/{validation_id}/recording-plan
PUT /api/validations/{validation_id}/told
PUT /api/validations/{validation_id}/source
GET /api/validations/{validation_id}/stream
PUT /api/validations/{validation_id}/track
PUT /api/validations/{validation_id}/user-agent
GET /assets/{asset_path:path}
GET /claim
GET /claim/claim.css
GET /claim/claim.js
GET /favicon.ico
""")
# ... and what developer mode adds: with it off, none of these exist
DEVELOPER_ROUTES = _pinned("""
GET /api/approvals
GET /api/approvals/{approval_id}
GET /api/attention
GET /api/auth/secure-code
POST /api/auth/secure-code/confirm
POST /api/auth/secure-code/sign-out
POST /api/auth/secure-code/start
GET /api/factories
POST /api/factories
GET /api/floor
GET /api/floor/archive
GET /api/floor/runs/{run_id}
GET /api/floor/runs/{run_id}/stream
GET /api/floor/stats
POST /api/github/auth/logout
POST /api/github/auth/poll
POST /api/github/auth/start
GET /api/github/auth/status
POST /api/github/factories/{factory_id}/sync
POST /api/mcp-approvals/{approval_id}/approve
POST /api/mcp-approvals/{approval_id}/reject
POST /api/omnigent/start
GET /api/omnigent/status
POST /api/omnigent/stop
POST /api/proposals/{intake_id}/approve
POST /api/proposals/{intake_id}/dismiss
GET /api/runs
DELETE /api/runs/{run_id}
GET /api/runs/{run_id}
POST /api/runs/{run_id}/approvals/{request_id}/approve
POST /api/runs/{run_id}/approvals/{request_id}/reject
POST /api/runs/{run_id}/archive
POST /api/runs/{run_id}/cancel
POST /api/runs/{run_id}/close
GET /api/runs/{run_id}/evidence.zip
GET /api/runs/{run_id}/evidence/{index}
POST /api/runs/{run_id}/flags/dismiss
POST /api/runs/{run_id}/input
POST /api/runs/{run_id}/messages
POST /api/runs/{run_id}/restore
POST /api/runs/{run_id}/retry
GET /api/runs/{run_id}/stream
POST /api/runs/{run_id}/terminal/control
POST /api/sandboxes
PUT /api/sandboxes/setting
DELETE /api/sandboxes/{name}
POST /api/sandboxes/{name}/stop
POST /api/skills/additions
POST /api/skills/additions/{addition_id}/approve
POST /api/skills/additions/{addition_id}/reject
POST /api/skills/additions/{addition_id}/remove
POST /api/skills/publish-vendored
PUT /api/skills/settings
GET /api/terminal/sessions
POST /api/terminal/sessions
DELETE /api/terminal/sessions/{session_id}
POST /api/terminal/ug/setup
GET /api/terminal/ug/status
POST /api/tickets/draft
POST /api/tickets/{factory_id}/{issue_number}/approve
POST /api/worker/pause
POST /api/worker/resume
GET /api/worker/status
POST /mcp
WEBSOCKET /ws/runs/{run_id}/terminal
WEBSOCKET /ws/terminal/{session_id}
""")


def _prod_settings(**overrides: str):
    env = {
        "CODAF_DEV_MODE": "false",
        "CODAF_OWNER_USER": OWNER,
        "CODAF_JWKS_SUBJECT": OWNER_SUB,
        "CODAF_APP_HOST": "codaf.cloud.databricksapps.com",
        "CODAF_CSRF_SECRET": CSRF_SECRET,
    }
    env.update(overrides)
    return load_settings(env)


async def _fake_jwks(token: str) -> dict[str, object] | None:
    """`tok:<sub>` is a verified token for <sub>; anything else fails verification."""
    return {"sub": token[4:]} if token.startswith("tok:") else None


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
        elif isinstance(route, WebSocketRoute):
            yield prefix + route.path, {"WEBSOCKET"}


class _Sentinel:
    """Innermost middleware: answers instead of the route, so a 200 means 'got through'."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            await JSONResponse({"reached": True})(scope, receive, send)
        elif scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": WS_REACHED, "reason": "reached"})
        else:
            await self.app(scope, receive, send)


# Both editions (#373). The full one mounts every route the app has (every MOUNTED_WHEN flag on)
EDITIONS = {
    "developer": {**DEVELOPER, "CODAF_ENABLE_RUN_TERMINAL": "true"},
    "validation": {},
}
both_editions = pytest.mark.parametrize("edition", EDITIONS)


def _audited_app(edition: str, install_owner: InstallOwnerBinding | None = None) -> FastAPI:
    app = create_main_app(
        settings=_prod_settings(**EDITIONS[edition]),
        broker=FakeCredentialBroker(),
        jwks_verifier=_fake_jwks,
        install_owner=install_owner,
    )
    # An extra router route and a mounted sub-app: the boundary covers routes nobody listed
    extra = APIRouter()

    @extra.post("/api/test-unguarded-mutation")
    async def test_mutation() -> dict[str, bool]:
        return {"should": False}

    app.include_router(extra)
    sub = FastAPI()

    @sub.delete("/item")
    async def sub_delete() -> dict[str, bool]:
        return {"deleted": True}

    app.mount("/api/sub", sub)
    app.user_middleware.append(Middleware(_Sentinel))  # appended last = innermost
    return app


def _concrete(path: str) -> str:
    out, depth = [], 0
    for ch in path:
        if ch == "{":
            depth += 1
            out.append("x1")
        elif ch == "}":
            depth -= 1
        elif depth == 0:
            out.append(ch)
    return "".join(out)


def _routes(app: FastAPI) -> Iterator[tuple[str, str]]:
    for path, methods in _iter_routes(app.routes):
        for method in sorted(methods - {"HEAD"}):
            yield method, path


def _identity(
    *,
    user: str | None = OWNER,
    token: str | None = f"tok:{OWNER_SUB}",
    origin: str | None = BASE_URL,
    csrf: str | None = None,
) -> dict[str, str]:
    headers: dict[str, str] = {}
    if user is not None:
        headers["X-Forwarded-User"] = user
    if token is not None:
        headers["X-Forwarded-Access-Token"] = token
    if origin is not None:
        headers["Origin"] = origin
    if csrf is not None:
        headers["X-CoDAF-CSRF"] = csrf
    return headers


async def _ws_close_code(app: FastAPI, path: str, headers: dict[str, str]) -> int:
    """Drive a WebSocket upgrade through the ASGI stack; return the close code it gets."""
    sent: list[Message] = []

    async def receive() -> Message:
        return {"type": "websocket.connect"}

    async def send(message: Message) -> None:
        sent.append(message)

    scope: Scope = {
        "type": "websocket",
        "asgi": {"version": "3.0"},
        "scheme": "wss",
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "headers": [(k.lower().encode(), v.encode()) for k, v in headers.items()],
        "client": ("203.0.113.5", 44444),
        "server": ("codaf.cloud.databricksapps.com", 443),
        "subprotocols": [],
        "app": app,
    }
    await app(scope, receive, send)
    closes = [m for m in sent if m["type"] == "websocket.close"]
    assert closes, (path, sent)
    return int(closes[0]["code"])


async def test_health_and_me_return_the_owner_and_csrf_token() -> None:
    settings = _prod_settings()
    app = create_main_app(settings=settings, broker=FakeCredentialBroker())
    transport = httpx.ASGITransport(app=app, client=("203.0.113.5", 44444))
    async with httpx.AsyncClient(transport=transport, base_url=BASE_URL) as client:
        h = await client.get("/api/health")
        assert h.status_code == 200 and h.json()["status"] == "ok"
        me = await client.get("/api/me", headers={"X-Forwarded-User": OWNER})
        assert me.status_code == 200
        data = me.json()
        assert (data["owner_user"], data["principal"]) == (OWNER, "owner_browser")
        assert (data["build_variant"], data["developer_mode"]) == ("marketplace", False)
        assert data["csrf_token"] == issue_csrf_token(settings.csrf_secret, OWNER)


def test_a_flagged_router_is_mounted_only_while_its_flag_is_on() -> None:
    """#348: with CODAF_ENABLE_RUN_TERMINAL off, Open terminal's route does not exist."""
    route = ("/ws/runs/{run_id}/terminal", {"WEBSOCKET"})
    off = create_main_app(settings=_prod_settings(), broker=FakeCredentialBroker())
    on = create_main_app(
        settings=_prod_settings(**DEVELOPER, CODAF_ENABLE_RUN_TERMINAL="true"),
        broker=FakeCredentialBroker(),
    )
    assert route not in list(_iter_routes(off.routes))
    assert route in list(_iter_routes(on.routes))


@pytest.mark.parametrize(
    ("edition", "routes"),
    [
        ("validation", VALIDATION_ROUTES),
        ("developer", VALIDATION_ROUTES | DEVELOPER_ROUTES),
    ],
)
def test_each_edition_mounts_exactly_its_pinned_routes(
    edition: str, routes: frozenset[tuple[str, str]]
) -> None:
    """#373: off means a developer route does not exist, not that it is hidden."""
    app = create_main_app(
        settings=_prod_settings(**EDITIONS[edition]), broker=FakeCredentialBroker()
    )
    assert set(_routes(app)) == routes


async def test_attempts_is_never_taken_for_a_validation_id(
    db_conn: psycopg.AsyncConnection,
) -> None:
    """#605: ``attempts`` fits the id pattern, so its route is declared before
    ``/{validation_id}``, as ``/settings`` is. Through the real routes, with no sentinel: taken
    for an id, it would be ``not_found``. Until the record can list them, it answers
    ``not_available_yet``."""
    app = create_main_app(
        settings=_prod_settings(), broker=FakeCredentialBroker(), jwks_verifier=_fake_jwks
    )
    app.state.db_conn = db_conn
    transport = httpx.ASGITransport(app=app, client=("203.0.113.5", 44444))
    async with httpx.AsyncClient(transport=transport, base_url=BASE_URL) as client:
        resp = await client.get("/api/validations/attempts", headers=_identity())
    assert resp.status_code == 503, resp.text
    assert resp.json()["detail"]["code"] == "not_available_yet"


async def test_the_models_in_settings_say_they_are_not_there_yet(
    db_conn: psycopg.AsyncConnection,
) -> None:
    """#615: until the record keeps a model for each job, its three routes say so, through the
    real routes and middleware. Each is declared before ``/{validation_id}``, as ``/settings``
    is. The PUT reads its body first: a job it does not know is refused."""
    app = create_main_app(
        settings=_prod_settings(), broker=FakeCredentialBroker(), jwks_verifier=_fake_jwks
    )
    app.state.db_conn = db_conn
    owner = _identity(csrf=issue_csrf_token(CSRF_SECRET, OWNER))
    models = "/api/validations/settings/models"
    transport = httpx.ASGITransport(app=app, client=("203.0.113.5", 44444))
    async with httpx.AsyncClient(transport=transport, base_url=BASE_URL) as client:
        answers = [
            await client.get(models, headers=owner),
            await client.put(models, json={"clip_reader": None, "check": "x"}, headers=owner),
            await client.post(f"{models}/check", headers=owner),
        ]
        unknown = await client.put(models, json={"reader": "x"}, headers=owner)
    assert [(r.status_code, r.json()["detail"]["code"]) for r in answers] == [
        (503, "not_available_yet")
    ] * 3
    assert (unknown.status_code, unknown.json()["detail"]["code"]) == (422, "invalid_request")


def test_the_middleware_opens_exactly_the_pinned_claim_routes() -> None:
    assert CLAIM_PAGE_ROUTES == OPEN_CLAIM_PAGE
    assert CLAIM_API_ROUTES == OPEN_CLAIM_API


@both_editions
async def test_every_mutating_route_requires_owner_jwks_origin_and_csrf(edition: str) -> None:
    """The claimed-install boundary, for every registered route and WS upgrade.

    Mutating routes need owner + JWKS + Origin + CSRF; reads need owner + JWKS. ``POST /mcp``
    (#344) needs owner + JWKS + the MCP checks in place of CSRF (``mcp_refusal``).
    """
    app = _audited_app(edition)
    owner_csrf = issue_csrf_token(CSRF_SECRET, OWNER)
    refusals = {
        "no X-Forwarded-User": _identity(user=None, csrf=owner_csrf),
        "another user": _identity(user="mallory-7", csrf=owner_csrf),
        "no access token": _identity(token=None, csrf=owner_csrf),
        "forged access token": _identity(token="forged", csrf=owner_csrf),
        "token for another sub": _identity(token="tok:mallory@example.com", csrf=owner_csrf),
        "no Origin": _identity(origin=None, csrf=owner_csrf),
        "foreign Origin": _identity(origin="https://evil.example", csrf=owner_csrf),
        "no CSRF": _identity(),
        "CSRF for another user": _identity(csrf=issue_csrf_token(CSRF_SECRET, "mallory-7")),
        "wrong-secret CSRF": _identity(csrf=issue_csrf_token("another-secret", OWNER)),
    }
    # A WebSocket cannot carry the CSRF header: owner, JWKS and Origin guard the upgrade.
    ws_refusals = {k: v for k, v in refusals.items() if "CSRF" not in k}
    identity_refusals = [k for k in ws_refusals if "Origin" not in k]
    reads: set[tuple[str, str]] = set()
    transport = httpx.ASGITransport(app=app, client=("203.0.113.5", 44444))
    checked: set[tuple[str, str]] = set()
    async with httpx.AsyncClient(transport=transport, base_url=BASE_URL) as client:
        for method, path in _routes(app):
            if method == "WEBSOCKET":
                url = _concrete(path)
                assert await _ws_close_code(app, url, _identity()) == WS_REACHED, path
                for case, headers in ws_refusals.items():
                    code = await _ws_close_code(app, url, headers)
                    assert code == WS_REFUSED, (case, path, code)
                checked.add((method, path))
                continue
            url = _concrete(path)
            if method not in MUTATING_METHODS:
                if (method, path) in HEALTH_ROUTES | OPEN_CLAIM_PAGE | OPEN_CLAIM_API:
                    continue
                ok = await client.request(method, url, headers=_identity())
                assert ok.json() == {"reached": True}, (method, path)
                for case in identity_refusals:
                    resp = await client.request(method, url, headers=refusals[case])
                    assert resp.status_code == 403, (case, method, path, resp.status_code)
                reads.add((method, path))
                continue
            if (method, path) == MCP_ROUTE:
                # #344: an MCP client is no browser. The owner and JWKS stay; Origin, a strict
                # JSON Content-Type, Sec-Fetch-Site and no cookies replace the CSRF token.
                for case, headers in {"MCP client": MCP_CLIENT, **MCP_ALLOWED}.items():
                    ok = await client.request(method, url, content=b"{}", headers=headers)
                    assert ok.json() == {"reached": True}, case
                for case, headers in {
                    **{k: {**refusals[k], **_JSON} for k in identity_refusals},
                    **MCP_REFUSALS,
                }.items():
                    resp = await client.request(method, url, content=b"{}", headers=headers)
                    assert resp.status_code == 403, (case, resp.status_code)
                checked.add((method, path))
                continue
            if (method, path) in OPEN_CLAIM_API:
                # The claim (#189) is the one mutating route that needs no owner yet: it still
                # needs a verified token, Origin and the claim-scoped CSRF token, never the
                # owner's. The route then lets only the creator claim.
                claim_csrf = issue_claim_csrf_token(CSRF_SECRET, OWNER)
                ok = await client.request(method, url, headers=_identity(csrf=claim_csrf))
                assert ok.json() == {"reached": True}, path
                for headers in (
                    _identity(token=None, csrf=claim_csrf),
                    _identity(origin=None, csrf=claim_csrf),
                    _identity(csrf=owner_csrf),
                ):
                    assert (await client.request(method, url, headers=headers)).status_code == 403
                checked.add((method, path))
                continue
            ok = await client.request(method, url, json={}, headers=_identity(csrf=owner_csrf))
            assert ok.status_code == 200 and ok.json() == {"reached": True}, (method, path)
            for case, headers in refusals.items():
                resp = await client.request(method, url, json={}, headers=headers)
                assert resp.status_code == 403, (case, method, path, resp.status_code)
                assert resp.json() != {"reached": True}, (case, method, path)
            checked.add((method, path))

    must = {("POST", "/api/test-unguarded-mutation"), ("DELETE", "/api/sub/item")}
    must |= VALIDATION_ROUTES | (DEVELOPER_ROUTES if edition == "developer" else set())
    # Every registered route was asked, except the ones that are open on purpose
    opened = HEALTH_ROUTES | OPEN_CLAIM_PAGE | {("GET", "/api/install/status")}
    assert must - opened <= checked | reads
    # Nothing left from WebAuthn: no passkey route is registered
    assert not [p for _m, p in checked if "webauthn" in p or "device-code" in p]


@both_editions
async def test_only_the_upload_route_takes_more_than_1_mib(edition: str) -> None:
    app = _audited_app(edition)
    owner = _identity(csrf=issue_csrf_token(CSRF_SECRET, OWNER))
    claimant = _identity(csrf=issue_claim_csrf_token(CSRF_SECRET, OWNER))
    big = b"a" * 1_048_577
    reached = set()
    transport = httpx.ASGITransport(app=app, client=("203.0.113.5", 44444))
    async with httpx.AsyncClient(transport=transport, base_url=BASE_URL) as client:
        for route in _routes(app):
            if route[0] not in MUTATING_METHODS:
                continue
            headers = MCP_CLIENT if route == MCP_ROUTE else owner
            headers = claimant if route in OPEN_CLAIM_API else headers
            resp = await client.request(
                route[0], _concrete(route[1]), content=big, headers=headers
            )
            if resp.status_code != 413:
                assert resp.json() == {"reached": True}, route
                reached.add(route)
    assert reached == {UPLOAD_ROUTE}


@both_editions
async def test_before_the_claim_every_route_but_health_and_the_claim_screen_is_403(
    edition: str,
    db_conn: psycopg.AsyncConnection,
) -> None:
    """Closed until claimed (#189), for every registered route, even for the creator."""
    creator, creator_proxy = "creator@example.com", "5584783103064141@7474645105283837"

    async def lookup() -> str:
        return creator

    settings = load_settings(
        {
            "CODAF_DEV_MODE": "false",
            "CODAF_APP_HOST": "codaf.cloud.databricksapps.com",
            "CODAF_CSRF_SECRET": CSRF_SECRET,
        }
    )
    binding = await InstallOwnerBinding.boot(settings, db=db_conn, creator_lookup=lookup)
    assert binding.state == "unclaimed"
    app = _audited_app(edition, install_owner=binding)
    open_routes = HEALTH_ROUTES | OPEN_CLAIM_PAGE | OPEN_CLAIM_API
    # Even the creator, verified, with an owner CSRF token for its own proxy id
    headers = _identity(
        user=creator_proxy,
        token=f"tok:{creator}",
        csrf=issue_csrf_token(CSRF_SECRET, creator_proxy),
    )
    transport = httpx.ASGITransport(app=app, client=("203.0.113.5", 44444))
    checked = 0
    async with httpx.AsyncClient(transport=transport, base_url=BASE_URL) as client:
        for method, path in _routes(app):
            if (method, path) in open_routes:
                continue
            if method == "WEBSOCKET":
                assert await _ws_close_code(app, _concrete(path), headers) == WS_REFUSED, path
            else:
                resp = await client.request(method, _concrete(path), headers=headers)
                assert resp.status_code == 403, (method, path, resp.status_code)
            checked += 1
        for method, path in sorted(HEALTH_ROUTES | OPEN_CLAIM_PAGE):
            assert (await client.request(method, path)).json() == {"reached": True}, path
    assert checked > 20


async def test_path_a_app_exposes_only_6_routes_and_ignores_forwarded_headers() -> None:
    settings = _prod_settings()
    path_a = create_path_a_app(settings=settings, broker=FakeCredentialBroker())
    assert len(PATH_A_ROUTES) == 6

    transport = httpx.ASGITransport(app=path_a)
    async with httpx.AsyncClient(transport=transport, base_url="http://path-a.local") as client:
        # Privileged routes MUST NOT EXIST (404) even with forged X-Forwarded-User!
        for forbidden in (
            ("GET", "/api/me"),
            ("POST", "/api/auth/secure-code/start"),
            ("POST", "/api/tickets/f1/1/approve"),
            ("POST", "/api/runs/r1/input"),
            ("POST", "/api/preferences/global"),
        ):
            resp = await client.request(
                forbidden[0],
                forbidden[1],
                headers={"X-Forwarded-User": OWNER},
            )
            assert resp.status_code == 404, f"{forbidden} returned {resp.status_code}"

        # Non-privileged Path A routes respond cleanly
        factories = await client.get(
            "/path-a/factories",
            headers={"X-Forwarded-User": "attacker-forged"},
        )
        assert factories.status_code == 200
        assert factories.json()["principal"] == "loopback_cli"
