"""Separate 6-route Path A ASGI app served exclusively over a pre-bound 0600 Unix socket."""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel
from starlette.types import ASGIApp, Receive, Scope, Send

from codaf.config import Settings
from codaf.db.pool import request_db_connection
from codaf.db.repos import FactoryRepo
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
    async def list_factories(request: Request) -> dict[str, Any]:
        factories: list[dict[str, Any]] = []
        async with request_db_connection(request, required=False) as conn:
            if conn is not None:
                factories = await FactoryRepo(conn).list_factories(owner=settings.owner_user)
        return {"principal": request.scope["state"]["principal"], "factories": factories}

    @app.post("/path-a/tickets/draft")
    async def draft_tickets(payload: _DraftRequest, request: Request) -> dict[str, Any]:
        await _require_broker_for_write(request)
        orch = getattr(request.app.state, "orchestrator", None)
        drafts: list[dict[str, Any]] = []
        if orch is not None:
            try:
                drafts = await orch.draft_structured_tickets(
                    owner_user=settings.owner_user,
                    factory_id=payload.factory_id,
                    user_request=payload.prompt,
                )
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {
            "principal": request.scope["state"]["principal"],
            "factory_id": payload.factory_id,
            "drafts": drafts,
            "status": "drafted_pending_owner_approval",
        }

    @app.post("/path-a/runs/launch")
    async def request_launch(payload: _LaunchRequest, request: Request) -> dict[str, Any]:
        await _require_broker_for_write(request)
        results: list[dict[str, Any]] = []
        queued_any = False
        async with request_db_connection(request, required=False) as conn:
            for issue_num in payload.issues:
                status = "needs_approval"
                run_id: str | None = None
                if conn is not None:
                    cur = await conn.execute(
                        """
                        SELECT approved_by, body_hash, approved_body_hash, team_id
                        FROM codaf.tickets
                        WHERE factory_id = %s AND issue_number = %s
                        """,
                        (payload.factory_id, issue_num),
                    )
                    row = await cur.fetchone()
                    if row and row[0] and row[1] == row[2]:
                        status = "queued_for_gate"
                        # Idempotently insert a queued codaf.runs row if none active
                        existing = await conn.execute(
                            """
                            SELECT run_id FROM codaf.runs
                            WHERE factory_id = %s AND issue_number = %s
                              AND state IN ('queued', 'dispatched', 'running', 'publishing')
                            LIMIT 1
                            """,
                            (payload.factory_id, issue_num),
                        )
                        ex_row = await existing.fetchone()
                        if ex_row is not None:
                            run_id = str(ex_row[0])
                        else:
                            fac = await FactoryRepo(conn).get_factory(payload.factory_id)
                            target_kind = (
                                str(fac["config"].get("execution_target") or "sandbox")
                                if fac
                                else "sandbox"
                            )
                            run_id = f"run_{uuid.uuid4().hex[:12]}"
                            await conn.execute(
                                """
                                INSERT INTO codaf.runs
                                  (run_id, team_id, launched_by, factory_id, issue_number,
                                   target, base_sha, state)
                                VALUES (%s, %s, %s, %s, %s, %s, 'HEAD', 'queued')
                                """,
                                (
                                    run_id,
                                    str(row[3]),
                                    settings.owner_user,
                                    payload.factory_id,
                                    issue_num,
                                    target_kind,
                                ),
                            )
                            queued_any = True
                entry: dict[str, Any] = {"issue": issue_num, "status": status}
                if run_id is not None:
                    entry["run_id"] = run_id
                results.append(entry)
        if queued_any:
            worker = getattr(request.app.state, "worker", None)
            if worker is not None and hasattr(worker, "wake"):
                worker.wake()
        return {
            "principal": request.scope["state"]["principal"],
            "factory_id": payload.factory_id,
            "results": results,
        }

    @app.get("/path-a/runs/{run_id}")
    async def run_status(run_id: str, request: Request) -> dict[str, Any]:
        async with request_db_connection(request, required=False) as conn:
            if conn is not None:
                cur = await conn.execute(
                    """
                    SELECT run_id, factory_id, issue_number, state, exit_code, pr_url
                    FROM codaf.runs
                    WHERE run_id = %s
                    """,
                    (run_id,),
                )
                r = await cur.fetchone()
                if r is not None:
                    return {
                        "principal": request.scope["state"]["principal"],
                        "run_id": r[0],
                        "factory_id": r[1],
                        "issue_number": int(r[2]),
                        "state": r[3],
                        "exit_code": r[4],
                        "pr_url": r[5],
                    }
        return {
            "principal": request.scope["state"]["principal"],
            "run_id": run_id,
            "state": "unknown",
        }

    @app.get("/path-a/runs/{run_id}/follow")
    async def follow_run(run_id: str, request: Request) -> dict[str, Any]:
        events: list[str] = []
        async with request_db_connection(request, required=False) as conn:
            if conn is not None:
                cur = await conn.execute(
                    "SELECT run_folder FROM codaf.runs WHERE run_id = %s",
                    (run_id,),
                )
                row = await cur.fetchone()
                if row and row[0]:
                    ev_file = Path(str(row[0])) / "events.jsonl"
                    if ev_file.exists():
                        events = ev_file.read_text(encoding="utf-8").splitlines()
        return {
            "principal": request.scope["state"]["principal"],
            "run_id": run_id,
            "events": events,
        }

    @app.post("/path-a/ask")
    async def ask_non_code(payload: _AskRequest, request: Request) -> dict[str, Any]:
        await _require_broker_for_write(request)
        orch = getattr(request.app.state, "orchestrator", None)
        if orch is not None:
            res = await orch.run_turn(
                owner_user=settings.owner_user,
                mode="ask_genie",
                prompt=payload.query,
                factory_id=payload.factory_id,
            )
            return {
                "principal": request.scope["state"]["principal"],
                "factory_id": payload.factory_id,
                "query": payload.query,
                "status": "answered",
                "answer": res.text,
            }
        return {
            "principal": request.scope["state"]["principal"],
            "factory_id": payload.factory_id,
            "query": payload.query,
            "status": "queued_non_code",
        }

    return app
