"""Separate 6-route Path A ASGI app served exclusively over a pre-bound 0600 Unix socket (#58)."""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query, Request
from pydantic import BaseModel, Field
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from codaf.config import Settings
from codaf.db.pool import request_db_connection
from codaf.db.repos import FactoryRepo, IntakeRepo
from codaf.execution.artifacts import ArtifactSecurityError, safe_iter_event_lines
from codaf.github.service import TicketService
from codaf.memory.preferences import PreferenceStore
from codaf.protocols import CredentialBroker, FakeCredentialBroker

PATH_A_MAX_BODY_BYTES = 65_536  # 64 KiB cap on Path A local requests
PATH_A_ASK_MAX_CONCURRENCY = 4
TERMINAL_RUN_STATES = frozenset(
    {"done", "failed", "cancelled", "closed_unmerged", "needs_human", "in_review"}
)

PATH_A_ROUTES: tuple[tuple[str, str], ...] = (
    ("GET", "/path-a/factories"),
    ("POST", "/path-a/tickets/draft"),
    ("POST", "/path-a/runs/launch"),
    ("GET", "/path-a/runs/{run_id}"),
    ("GET", "/path-a/runs/{run_id}/follow"),
    ("POST", "/path-a/ask"),
)


class _PathAGuardMiddleware:
    """Strips X-Forwarded-* headers, stamps principal=loopback_cli & caps body size."""

    def __init__(self, app: ASGIApp, *, max_body_bytes: int = PATH_A_MAX_BODY_BYTES) -> None:
        self.app = app
        self.max_body_bytes = max_body_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in {"http", "websocket"}:
            await self.app(scope, receive, send)
            return

        clean_headers = [
            (k, v)
            for k, v in scope.get("headers", [])
            if not k.decode("latin1").lower().startswith("x-forwarded-")
        ]
        scope = {**scope, "headers": clean_headers}
        state = scope.setdefault("state", {})
        state["principal"] = "loopback_cli"

        if scope["type"] == "http" and scope.get("method", "").upper() in {"POST", "PUT", "PATCH"}:
            chunks: list[bytes] = []
            total = 0
            while True:
                event = await receive()
                if event["type"] == "http.disconnect":
                    return
                chunk = event.get("body", b"")
                total += len(chunk)
                if total > self.max_body_bytes:
                    resp: Any = JSONResponse(
                        {"detail": "Path A request body exceeds 64 KiB limit"},
                        status_code=413,
                    )
                    await resp({"type": "http"}, receive, send)
                    return
                if chunk:
                    chunks.append(chunk)
                if not event.get("more_body", False):
                    break
            raw = b"".join(chunks)
            sent = False

            async def _replay() -> Message:
                nonlocal sent
                if not sent:
                    sent = True
                    return {"type": "http.request", "body": raw, "more_body": False}
                return {"type": "http.disconnect"}

            await self.app(scope, _replay, send)
            return

        await self.app(scope, receive, send)


class _DraftRequest(BaseModel):
    factory_id: str = Field(min_length=1, max_length=128)
    prompt: str = Field(min_length=1, max_length=8000)


class _LaunchRequest(BaseModel):
    factory_id: str = Field(min_length=1, max_length=128)
    issues: list[int] = Field(min_length=1, max_length=50)


class _AskRequest(BaseModel):
    factory_id: str = Field(min_length=1, max_length=128)
    query: str = Field(min_length=1, max_length=8000)


def create_path_a_app(
    settings: Settings,
    broker: CredentialBroker | None = None,
) -> FastAPI:
    """Create the isolated 6-route Path A ASGI app (privileged routes do not exist here)."""
    app = FastAPI(
        title="CoDAF Path A (Unix Socket)",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    app.state.settings = settings
    app.state.broker = broker or FakeCredentialBroker()
    ask_semaphore = asyncio.Semaphore(PATH_A_ASK_MAX_CONCURRENCY)
    app.add_middleware(_PathAGuardMiddleware)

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
        else:
            llm = getattr(request.app.state, "llm_client", None)
            async with request_db_connection(request, required=False) as conn:
                if conn is not None and llm is not None:
                    factory = await FactoryRepo(conn).get_factory(payload.factory_id)
                    if factory is None:
                        raise HTTPException(status_code=404, detail="Factory not found")
                    svc = TicketService(
                        conn=conn,
                        gh=None,
                        llm=llm,
                        prefs=PreferenceStore(conn),
                    )
                    drafts = await svc.draft_tickets(
                        owner=settings.owner_user,
                        factory_id=payload.factory_id,
                        factory_intent=str(factory["config"].get("intent") or ""),
                        user_request=payload.prompt,
                    )
                elif conn is not None and llm is None:
                    raise HTTPException(
                        status_code=503,
                        detail="Ticket drafting LLM/orchestrator is not configured",
                    )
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
        intake_id: int | None = None
        queued_any = False
        sorted_issues = sorted(set(payload.issues))
        launch_body = json.dumps({"action": "launch", "issues": sorted_issues}, sort_keys=True)

        async with request_db_connection(request, required=False) as conn:
            if conn is not None:
                fac = await FactoryRepo(conn).get_factory(payload.factory_id)
                if fac is None:
                    raise HTTPException(status_code=404, detail="Factory not found")

                # Idempotently record Path A launch request in codaf.intake (source='path_a')
                ex_in = await conn.execute(
                    """
                    SELECT intake_id FROM codaf.intake
                    WHERE factory_id = %s AND source = 'path_a'
                      AND body = %s AND state = 'queued'
                    ORDER BY intake_id ASC
                    LIMIT 1
                    """,
                    (payload.factory_id, launch_body),
                )
                in_row = await ex_in.fetchone()
                if in_row is not None:
                    intake_id = int(in_row[0])
                else:
                    intake_id = await IntakeRepo(conn).enqueue(
                        team_id=str(fac["team_id"]),
                        launched_by=settings.owner_user,
                        factory_id=payload.factory_id,
                        source="path_a",
                        body=launch_body,
                    )

                target_kind = str(fac["config"].get("execution_target") or "sandbox")
                for issue_num in payload.issues:
                    status = "needs_approval"
                    run_id: str | None = None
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
                        existing = await conn.execute(
                            """
                            SELECT run_id FROM codaf.runs
                            WHERE factory_id = %s AND issue_number = %s
                              AND state IN (
                                  'queued', 'dispatched', 'running', 'publishing', 'awaiting_input'
                              )
                            LIMIT 1
                            """,
                            (payload.factory_id, issue_num),
                        )
                        ex_row = await existing.fetchone()
                        if ex_row is not None:
                            run_id = str(ex_row[0])
                        else:
                            cand_id = f"run_{uuid.uuid4().hex[:12]}"
                            ins = await conn.execute(
                                """
                                INSERT INTO codaf.runs
                                  (run_id, team_id, launched_by, factory_id, issue_number,
                                   attempt, target, base_sha, state)
                                VALUES (
                                    %s, %s, %s, %s, %s,
                                    (SELECT COALESCE(MAX(attempt), 0) + 1
                                     FROM codaf.runs
                                     WHERE factory_id = %s AND issue_number = %s),
                                    %s, 'HEAD', 'queued'
                                )
                                ON CONFLICT DO NOTHING
                                RETURNING run_id
                                """,
                                (
                                    cand_id,
                                    str(row[3]),
                                    settings.owner_user,
                                    payload.factory_id,
                                    issue_num,
                                    payload.factory_id,
                                    issue_num,
                                    target_kind,
                                ),
                            )
                            ins_row = await ins.fetchone()
                            if ins_row is not None:
                                run_id = str(ins_row[0])
                                queued_any = True
                            else:
                                # Concurrent active run won; return the real active run_id (B2)
                                retry_cur = await conn.execute(
                                    """
                                    SELECT run_id FROM codaf.runs
                                    WHERE factory_id = %s AND issue_number = %s
                                      AND state IN (
                                          'queued', 'dispatched', 'running',
                                          'publishing', 'awaiting_input'
                                      )
                                    LIMIT 1
                                    """,
                                    (payload.factory_id, issue_num),
                                )
                                r_ex = await retry_cur.fetchone()
                                run_id = str(r_ex[0]) if r_ex is not None else None
                    entry: dict[str, Any] = {"issue": issue_num, "status": status}
                    if run_id is not None:
                        entry["run_id"] = run_id
                    results.append(entry)
            else:
                for issue_num in payload.issues:
                    results.append({"issue": issue_num, "status": "needs_approval"})

        if queued_any or intake_id is not None:
            worker = getattr(request.app.state, "worker", None)
            if worker is not None and hasattr(worker, "wake"):
                worker.wake()
        resp: dict[str, Any] = {
            "principal": request.scope["state"]["principal"],
            "factory_id": payload.factory_id,
            "results": results,
        }
        if intake_id is not None:
            resp["intake_id"] = intake_id
        return resp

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
                if r is None:
                    raise HTTPException(status_code=404, detail="Run not found")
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
    async def follow_run(
        run_id: str,
        request: Request,
        after: int = Query(default=0, ge=0),
        wait: float = Query(default=0.0, ge=0.0, le=30.0),
    ) -> dict[str, Any]:
        """Cursor-based long-poll of codaf.events (releasing DB connection between polls)."""
        has_db = (
            getattr(request.app.state, "db_pool", None) is not None
            or getattr(request.app.state, "db_conn", None) is not None
        )
        if not has_db:
            return {
                "principal": request.scope["state"]["principal"],
                "run_id": run_id,
                "cursor": after,
                "terminal": False,
                "events": [],
            }

        deadline = time.monotonic() + wait
        cursor = after
        events: list[dict[str, Any]] = []
        run_state = "queued"
        run_folder: str | None = None
        has_more = False

        while True:
            async with request_db_connection(request) as conn:
                assert conn is not None
                r_cur = await conn.execute(
                    "SELECT state, run_folder FROM codaf.runs WHERE run_id = %s",
                    (run_id,),
                )
                r_row = await r_cur.fetchone()
                if r_row is None:
                    raise HTTPException(status_code=404, detail="Run not found")
                run_state = str(r_row[0])
                run_folder = str(r_row[1]) if r_row[1] else None

                ev_cur = await conn.execute(
                    """
                    SELECT event_id, at, source, type, data
                    FROM codaf.events
                    WHERE run_id = %s AND event_id > %s
                    ORDER BY event_id ASC
                    LIMIT 101
                    """,
                    (run_id, cursor),
                )
                rows = await ev_cur.fetchall()

            if rows:
                has_more = len(rows) > 100
                page = rows[:100]
                for eid, at, src, ev_type, data in page:
                    cursor = int(eid)
                    events.append(
                        {
                            "event_id": int(eid),
                            "at": at.isoformat() if at else None,
                            "source": str(src),
                            "type": str(ev_type),
                            "data": dict(data or {}),
                        }
                    )
                break

            if run_state in TERMINAL_RUN_STATES or time.monotonic() >= deadline:
                break
            await asyncio.sleep(min(0.1, max(0.01, deadline - time.monotonic())))

        # Include local run_folder/events.jsonl transcript on initial fetch (after == 0)
        # without ever clobbering the DB event_id cursor (B3)
        file_events: list[dict[str, Any]] = []
        if after == 0 and run_folder:
            allowed_root = getattr(request.app.state, "runs_root", None)

            def _read_local(folder: str = run_folder) -> list[dict[str, Any]]:
                out: list[dict[str, Any]] = []
                try:
                    for seq, safe_line in safe_iter_event_lines(
                        Path(folder),
                        start_after=0,
                        allowed_root=allowed_root,
                    ):
                        out.append(
                            {
                                "line": seq,
                                "source": "run_folder",
                                "type": "run_event",
                                "data": json.loads(safe_line),
                            }
                        )
                except ArtifactSecurityError:
                    return []
                return out

            file_events = await asyncio.to_thread(_read_local)

        return {
            "principal": request.scope["state"]["principal"],
            "run_id": run_id,
            "state": run_state,
            "terminal": (run_state in TERMINAL_RUN_STATES) and not has_more,
            "has_more": has_more,
            "cursor": cursor,
            "events": events,
            "file_events": file_events,
        }

    @app.post("/path-a/ask")
    async def ask_non_code(payload: _AskRequest, request: Request) -> dict[str, Any]:
        await _require_broker_for_write(request)
        if ask_semaphore.locked():
            raise HTTPException(
                status_code=429,
                detail="Too many concurrent Path A /ask requests; retry shortly",
            )
        async with ask_semaphore:
            orch = getattr(request.app.state, "orchestrator", None)
            if orch is not None:
                res = await orch.run_turn(
                    owner_user=settings.owner_user,
                    mode="ask_genie",
                    prompt=payload.query,
                    factory_id=payload.factory_id,
                    principal="loopback_cli",
                )
                return {
                    "principal": request.scope["state"]["principal"],
                    "factory_id": payload.factory_id,
                    "query": payload.query,
                    "status": "answered" if res.outcome == "ok" else res.outcome,
                    "outcome": res.outcome,
                    "answer": res.text,
                }
        return {
            "principal": request.scope["state"]["principal"],
            "factory_id": payload.factory_id,
            "query": payload.query,
            "status": "queued_non_code",
        }

    return app
