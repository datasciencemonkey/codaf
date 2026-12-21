"""Separate 6-route Path A ASGI app served exclusively over a pre-bound 0600 Unix socket (#58)."""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query, Request
from pydantic import BaseModel, Field
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from codaf.auth.install_owner import InstallOwnerBinding
from codaf.config import Settings
from codaf.db.pool import request_db_connection
from codaf.db.repos import FactoryRepo, IntakeRepo
from codaf.execution.artifacts import ArtifactSecurityError, safe_iter_event_lines
from codaf.genie.client import GenieAuthRequiredError, genie_answer_text
from codaf.github.service import TicketService
from codaf.memory.preferences import PreferenceStore
from codaf.protocols import CredentialBroker, FakeCredentialBroker
from codaf.worker.launch import enqueue_approved_ticket_run, wake_worker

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
    """Strips X-Forwarded-* headers, stamps principal=loopback_cli & caps body size.

    Path A acts for the bound install owner; until the install is claimed it answers 403 (#189).
    """

    def __init__(
        self,
        app: ASGIApp,
        *,
        install_owner: InstallOwnerBinding,
        max_body_bytes: int = PATH_A_MAX_BODY_BYTES,
    ) -> None:
        self.app = app
        self.install_owner = install_owner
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
        owner = await self.install_owner.owner()
        if owner is None:
            if scope["type"] == "websocket":
                await send({"type": "websocket.close", "code": 4403})
                return
            denied: Any = JSONResponse(
                {"detail": "This install has not been claimed yet"}, status_code=403
            )
            await denied({"type": "http"}, receive, send)
            return
        state = scope.setdefault("state", {})
        state["principal"] = "loopback_cli"
        state["owner_user"] = owner.proxy_user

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


def _owner(request: Request) -> str:
    return str(request.scope["state"]["owner_user"])


def create_path_a_app(
    settings: Settings,
    broker: CredentialBroker | None = None,
    install_owner: InstallOwnerBinding | None = None,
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
    app.add_middleware(
        _PathAGuardMiddleware,
        install_owner=install_owner or InstallOwnerBinding.from_settings(settings),
    )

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
                factories = await FactoryRepo(conn).list_factories(owner=_owner(request))
        return {"principal": request.scope["state"]["principal"], "factories": factories}

    @app.post("/path-a/tickets/draft")
    async def draft_tickets(payload: _DraftRequest, request: Request) -> dict[str, Any]:
        await _require_broker_for_write(request)
        drafter = getattr(request.app.state, "ticket_drafter", None)
        drafts: list[dict[str, Any]] = []
        if drafter is not None:
            try:
                drafts = await drafter.draft(
                    owner_user=_owner(request),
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
                        owner=_owner(request),
                        factory_id=payload.factory_id,
                        factory_intent=str(factory["config"].get("intent") or ""),
                        user_request=payload.prompt,
                    )
                elif conn is not None and llm is None:
                    raise HTTPException(
                        status_code=503,
                        detail="Ticket drafting is not configured",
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
                        launched_by=_owner(request),
                        factory_id=payload.factory_id,
                        source="path_a",
                        body=launch_body,
                    )

                for issue_num in payload.issues:
                    launch = await enqueue_approved_ticket_run(
                        conn,
                        factory_id=payload.factory_id,
                        issue_number=issue_num,
                        launched_by=_owner(request),
                    )
                    queued_any = queued_any or launch.queued
                    # Path A reports unknown tickets as needing approval, as it always has
                    queued = launch.status == "queued_for_gate"
                    entry: dict[str, Any] = {
                        "issue": issue_num,
                        "status": "queued_for_gate" if queued else "needs_approval",
                    }
                    if launch.run_id is not None:
                        entry["run_id"] = launch.run_id
                    results.append(entry)
            else:
                for issue_num in payload.issues:
                    results.append({"issue": issue_num, "status": "needs_approval"})

        if queued_any or intake_id is not None:
            wake_worker(getattr(request.app.state, "worker", None))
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
                    WHERE run_id = %s AND event_id > %s AND type <> 'evidence_files'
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
            # #257: Genie One answers directly. The main agent never serves Path A, and with
            # no OBO token on the socket Genie uses the owner's secure-code session.
            genie = getattr(request.app.state, "genie_client", None)
            if genie is not None:
                try:
                    res = await genie.ask_and_poll(
                        question=payload.query,
                        team_id="default",
                        owner_user=_owner(request),
                        factory_id=payload.factory_id,
                        max_polls=35,
                        poll_interval_seconds=0.5,
                    )
                    outcome = "ok" if res.get("status") == "completed" else "genie_error"
                    answer = genie_answer_text(res)
                except GenieAuthRequiredError as exc:  # as SKILL.md's auth_required playbook
                    raise HTTPException(
                        status_code=503, detail="auth_required: Genie One needs a sign-in"
                    ) from exc
                except Exception as exc:  # the error type only: MCP errors can echo a request
                    outcome, answer = "genie_error", f"Genie One failed ({type(exc).__name__})."
                return {
                    "principal": request.scope["state"]["principal"],
                    "factory_id": payload.factory_id,
                    "query": payload.query,
                    "status": "answered" if outcome == "ok" else outcome,
                    "outcome": outcome,
                    "answer": answer,
                }
        return {
            "principal": request.scope["state"]["principal"],
            "factory_id": payload.factory_id,
            "query": payload.query,
            "status": "queued_non_code",
        }

    return app
