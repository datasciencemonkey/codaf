"""Separate 6-route Path A ASGI app served exclusively over a pre-bound 0600 Unix socket."""

from __future__ import annotations

from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel
from starlette.types import ASGIApp, Receive, Scope, Send

from codaf.config import Settings
from codaf.protocols import CredentialBroker, FakeCredentialBroker

PATH_A_ROUTES: tuple[tuple[str, str], ...] = (
    ("GET", "/path-a/factories"),
    ("POST", "/path-a/tickets/draft"),
    ("POST", "/path-a/runs/launch"),
    ("GET", "/path-a/runs/{run_id}"),
    ("GET", "/path-a/runs/{run_id}/follow"),
    ("POST", "/path-a/ask"),
)


class _StripForwardedHeadersMiddleware:
    """Strictly strips all X-Forwarded-* headers and stamps principal=loopback_cli."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] in {"http", "websocket"}:
            clean_headers = [
                (k, v)
                for k, v in scope.get("headers", [])
                if not k.decode("latin1").lower().startswith("x-forwarded-")
            ]
            scope = {**scope, "headers": clean_headers}
            state = scope.setdefault("state", {})
            state["principal"] = "loopback_cli"
        await self.app(scope, receive, send)


class _DraftRequest(BaseModel):
    factory_id: str
    prompt: str


class _LaunchRequest(BaseModel):
    factory_id: str
    issues: list[int]


class _AskRequest(BaseModel):
    factory_id: str
    query: str


def create_path_a_app(
    settings: Settings,
    broker: CredentialBroker | None = None,
) -> FastAPI:
    """Create the isolated 6-route Path A ASGI app (privileged routes do not exist here)."""
    app = FastAPI(title="CoDAF Path A (Unix Socket)", docs_url=None, redoc_url=None)
    app.state.settings = settings
    app.state.broker = broker or FakeCredentialBroker()
    app.add_middleware(_StripForwardedHeadersMiddleware)

    async def _require_broker_for_write(request: Request) -> None:
        state = await request.app.state.broker.auth_state()
        if state in {"UNAUTHENTICATED", "INTERACTIVE_OBO_ONLY", "PAUSED_AUTH"}:
            raise HTTPException(
                status_code=503,
                detail="auth_required: Path A has no browser OBO token; active broker required",
            )

    @app.get("/path-a/factories")
    async def list_factories(request: Request) -> dict[str, object]:
        return {"principal": request.scope["state"]["principal"], "factories": []}

    @app.post("/path-a/tickets/draft")
    async def draft_tickets(payload: _DraftRequest, request: Request) -> dict[str, object]:
        await _require_broker_for_write(request)
        return {
            "principal": request.scope["state"]["principal"],
            "factory_id": payload.factory_id,
            "drafts": [],
            "status": "drafted_pending_owner_approval",
        }

    @app.post("/path-a/runs/launch")
    async def request_launch(payload: _LaunchRequest, request: Request) -> dict[str, object]:
        await _require_broker_for_write(request)
        return {
            "principal": request.scope["state"]["principal"],
            "factory_id": payload.factory_id,
            "results": [{"issue": n, "status": "needs_approval"} for n in payload.issues],
        }

    @app.get("/path-a/runs/{run_id}")
    async def run_status(run_id: str, request: Request) -> dict[str, object]:
        return {
            "principal": request.scope["state"]["principal"],
            "run_id": run_id,
            "state": "unknown",
        }

    @app.get("/path-a/runs/{run_id}/follow")
    async def follow_run(run_id: str, request: Request) -> dict[str, object]:
        return {
            "principal": request.scope["state"]["principal"],
            "run_id": run_id,
            "events": [],
        }

    @app.post("/path-a/ask")
    async def ask_non_code(payload: _AskRequest, request: Request) -> dict[str, object]:
        await _require_broker_for_write(request)
        return {
            "principal": request.scope["state"]["principal"],
            "factory_id": payload.factory_id,
            "query": payload.query,
            "status": "queued_non_code",
        }

    return app
