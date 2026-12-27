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


def _audited_app(install_owner: InstallOwnerBinding | None = None) -> FastAPI:
    app = create_main_app(
        # Every route the app can mount: a flagged router (#348, MOUNTED_WHEN) too
        settings=_prod_settings(**DEVELOPER, CODAF_ENABLE_RUN_TERMINAL="true"),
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
        assert data["build_variant"] == "marketplace"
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


def test_the_middleware_opens_exactly_the_pinned_claim_routes() -> None:
    assert CLAIM_PAGE_ROUTES == OPEN_CLAIM_PAGE
    assert CLAIM_API_ROUTES == OPEN_CLAIM_API


async def test_every_mutating_route_requires_owner_jwks_origin_and_csrf() -> None:
    """The claimed-install boundary, for every registered route and WS upgrade.

    Mutating routes need owner + JWKS + Origin + CSRF; reads need owner + JWKS. ``POST /mcp``
    (#344) needs owner + JWKS + the MCP checks in place of CSRF (``mcp_refusal``).
    """
    app = _audited_app()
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

    for must in (
        ("POST", "/api/test-unguarded-mutation"),
        ("DELETE", "/api/sub/item"),
        ("POST", "/api/tickets/{factory_id}/{issue_number}/approve"),
        ("POST", "/api/github/factories/{factory_id}/sync"),
        ("POST", "/api/auth/secure-code/start"),
        ("POST", "/api/install/claim"),
        ("WEBSOCKET", "/ws/terminal/{session_id}"),
        ("WEBSOCKET", "/ws/runs/{run_id}/terminal"),  # #348: foreign or missing Origin refused
        MCP_ROUTE,
    ):
        assert must in checked, must
    assert len(checked) > 40
    assert {("GET", "/api/me"), ("GET", "/api/attention"), ("GET", "/api/runs")} <= reads
    # Nothing left from WebAuthn: no passkey route is registered
    assert not [p for _m, p in checked if "webauthn" in p or "device-code" in p]


async def test_before_the_claim_every_route_but_health_and_the_claim_screen_is_403(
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
    app = _audited_app(install_owner=binding)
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
    assert checked > 50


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
