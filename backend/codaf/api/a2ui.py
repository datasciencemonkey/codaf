"""Auto-registered FastAPI router for owner A2UI v1.0 turns, SSE stream & events."""

from __future__ import annotations

import asyncio
import contextlib
import inspect
import json
import logging
import time
import uuid
from collections.abc import AsyncIterator
from typing import Any, Literal

import httpx
import psycopg
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from codaf.a2ui.engine import ALLOWED_ACTIONS, A2UIEngine, A2UISurfaceState, A2UIValidationError
from codaf.api.views import TurnView
from codaf.db.pool import request_db_connection
from codaf.genie.client import GenieAuthRequiredError, build_genie_a2ui_blocks, mcp_http_status
from codaf.interfaces.main_agent import MainAgent, MainAgentEventKind, MainAgentTurn
from codaf.memory.conversation import owner_conversation_id, turn_links
from codaf.memory.preferences import PreferenceDistiller, PreferenceError, PreferenceStore

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/a2ui", tags=["a2ui"])

# #206: the owner's one conversation grows forever; the legacy detail returns its newest turns
# (GET /api/conversation pages through all of them).
LEGACY_DETAIL_SURFACES = 200

# #220: the contract's `turn` frame (shared/events.schema.json) says what the agent is doing in
# plain words (the Floor shows "<activity> · 0:07", else "Thinking"), one label per tool. The
# legacy progress cards keep their own labels for the old UI.
TURN_ACTIVITY: dict[str, str] = {
    "list_factories": "Checking your repos",
    "list_sandboxes": "Checking Sandboxes",
    "query_runs": "Checking runs",
    "get_run": "Reading a run",
    "run_status": "Checking a run",
    "genie_ask": "Asking Genie",
    "invoke_mcp_tool": "Using a workspace tool",
    "draft_tickets": "Planning the work",
    "render_surface": "Laying out the answer",
    "dispatch_run": "Proposing a run",
    "read_evidence": "Reading the evidence",
    "validate_pwaf": "Checking the evidence",
    "list_skills": "Checking skills",
    "load_skill": "Reading a skill",
    "read_skill_files": "Reading a skill",
}
# A failed turn's `error`, in plain words: never upstream text, a status code or a card
TURN_FAILED = "Couldn't finish that reply. Try again."
_OUTCOME_ERRORS = {
    "auth_required": "The agent couldn't sign in to its model. Reload the page, then try again.",
    "rate_limited": "The agent is busy right now. Try again in a minute.",
    "iteration_cap": "That took the agent too many steps. Try a smaller ask.",
    "interrupted": "That reply was interrupted. Try again.",
}


def plain_turn_error(exc: Exception | None = None, *, outcome: str | None = None) -> str:
    """The `turn` frame's error for a turn that raised ``exc`` or ended with ``outcome``."""
    if outcome is not None:
        return _OUTCOME_ERRORS.get(outcome, TURN_FAILED)
    if isinstance(exc, GenieAuthRequiredError):
        return "Genie needs you to sign in again. Then try again."
    if isinstance(exc, httpx.TimeoutException):
        return "The agent took too long to answer. Try again."
    if isinstance(exc, httpx.TransportError):
        return "Couldn't reach the agent. Try again."
    return TURN_FAILED


def _safe_turn_error_message(exc: Exception, mode: str) -> str:
    """Return a plain-English, secret-free diagnostic for a failed A2UI background turn."""
    service_label = "Genie One" if mode == "ask_genie" else "the planning gateway"
    if isinstance(exc, GenieAuthRequiredError):
        return (
            "Authentication required: sign in via Databricks SSO or configure "
            "offline OAuth in Settings."
        )
    if isinstance(exc, httpx.TimeoutException):
        return f"The request to {service_label} timed out. Tap Retry Turn to try again."
    if isinstance(exc, httpx.TransportError):
        return f"Could not reach {service_label} (network error). Tap Retry Turn to try again."
    if isinstance(exc, psycopg.Error):
        return (
            f"Database error ({type(exc).__name__}) while saving conversation state. "
            "Check app logs or retry."
        )
    if isinstance(exc, RuntimeError):
        code = mcp_http_status(exc)
        if code is not None:
            if code in {401, 403}:
                return (
                    f"{service_label} denied access (HTTP {code}). "
                    "Refresh your Databricks SSO session or verify workspace permissions."
                )
            return f"{service_label} returned HTTP {code}. Tap Retry Turn to try again."
    return (
        f"An unexpected error ({type(exc).__name__}) occurred while processing this turn. "
        "Check app logs for details."
    )


class TurnRequest(BaseModel):
    mode: Literal["ask_genie", "plan_coding"] = "plan_coding"
    prompt: str = Field(min_length=1, max_length=8000)
    factory_id: str | None = None
    conversation_id: str | None = None
    async_mode: bool | None = None


class A2UIEventRequest(BaseModel):
    surface_id: str = Field(min_length=1, max_length=128)
    expected_seq: int = Field(ge=1)
    action: str = Field(min_length=1, max_length=128)
    payload: dict[str, Any] = Field(default_factory=dict)


def _get_engine(request: Request) -> A2UIEngine:
    eng = getattr(request.app.state, "a2ui_engine", None)
    if eng is None:
        db = getattr(request.app.state, "db_pool", None) or getattr(
            request.app.state, "db_conn", None
        )
        eng = A2UIEngine(workspace_host=request.app.state.settings.app_host, db=db)
        request.app.state.a2ui_engine = eng
    return eng


@router.get("/conversations")
async def list_conversations(request: Request) -> dict[str, Any]:
    """List persisted multi-turn orchestrator conversations for the owner."""
    owner = str(request.scope["state"]["owner_user"])
    async with request_db_connection(request) as conn:
        assert conn is not None
        cur = await conn.execute(
            """
            SELECT conversation_id, factory_id, mode, title, updated_at
            FROM codaf.conversations
            WHERE launched_by = %s
            ORDER BY updated_at DESC
            LIMIT 30
            """,
            (owner,),
        )
        rows = await cur.fetchall()
    return {
        "conversations": [
            {
                "conversation_id": r[0],
                "factory_id": r[1],
                "mode": r[2],
                "title": r[3],
                "updated_at": r[4].isoformat() if r[4] else None,
            }
            for r in rows
        ]
    }


@router.get("/conversations/{conversation_id}")
async def get_conversation_detail(conversation_id: str, request: Request) -> dict[str, Any]:
    """Return one persisted conversation with ordered turns & latest envelope per surface."""
    owner = str(request.scope["state"]["owner_user"])
    async with request_db_connection(request) as conn:
        assert conn is not None
        cur = await conn.execute(
            """
            SELECT conversation_id, factory_id, mode, title, genie_conversation_id, updated_at
            FROM codaf.conversations
            WHERE conversation_id = %s AND launched_by = %s
            """,
            (conversation_id, owner),
        )
        conv_row = await cur.fetchone()
        if conv_row is None:
            raise HTTPException(status_code=404, detail="Conversation not found")

        surf_cur = await conn.execute(
            """
            SELECT surface_id, mode, prompt, envelope_json, created_at
            FROM (
                SELECT DISTINCT ON (surface_id)
                  surface_id, mode, prompt, envelope_json, created_at
                FROM codaf.a2ui_surfaces
                WHERE conversation_id = %s AND launched_by = %s
                ORDER BY surface_id, envelope_seq DESC
            ) latest
            ORDER BY created_at DESC
            LIMIT %s
            """,
            (conversation_id, owner, LEGACY_DETAIL_SURFACES),
        )
        surf_rows = list(reversed(await surf_cur.fetchall()))
    turns: list[dict[str, Any]] = []
    for s_id, s_mode, s_prompt, s_env, s_ts in surf_rows:
        env = s_env if isinstance(s_env, dict) else json.loads(s_env)
        turns.append(
            {
                "surface_id": s_id,
                "mode": s_mode or conv_row[2],
                "prompt": s_prompt or "",
                "envelope": env,
                "created_at": s_ts.isoformat() if s_ts else None,
            }
        )
    return {
        "conversation_id": conv_row[0],
        "factory_id": conv_row[1],
        "mode": conv_row[2],
        "title": conv_row[3],
        "genie_conversation_id": conv_row[4],
        "updated_at": conv_row[5].isoformat() if conv_row[5] else None,
        "turns": turns,
    }


async def _drive_main_agent_turn(
    main_agent: MainAgent,
    turn: MainAgentTurn,
    *,
    push_live: Any,
    push_ephemeral: Any,
    on_activity: Any = None,
) -> dict[str, Any]:
    """Feed a MainAgent turn into the live surface: the same envelopes the orchestrator sent.

    Progress cards are ephemeral; ``render_surface`` cards and the final card are persisted.
    ``on_activity`` gets each tool's plain-words step, and None once the agent thinks again.
    Returns the DONE payload; an ERROR event raises so the route shows its safe error card.
    """
    # aclosing: a sink failure still closes the turn's stream (and its in-process requests).
    async with contextlib.aclosing(main_agent.stream_turn(turn)) as events:
        async for event in events:
            if on_activity is not None and event.kind == MainAgentEventKind.TOOL_CALL:
                on_activity(TURN_ACTIVITY.get(str(event.payload.get("name") or "")))
            elif on_activity is not None and event.kind == MainAgentEventKind.TOOL_RESULT:
                on_activity(None)
            if event.kind == MainAgentEventKind.SURFACE:
                sink = push_ephemeral if event.payload.get("ephemeral") else push_live
                await sink(dict(event.payload["envelope"]))
            elif event.kind == MainAgentEventKind.DONE:
                return dict(event.payload)
            elif event.kind == MainAgentEventKind.ERROR:
                raise RuntimeError(str(event.payload.get("message") or "main agent turn failed"))
    raise RuntimeError("main agent turn ended without DONE")


def _tracked_tasks(request: Request) -> set[asyncio.Task[Any]]:
    tasks: set[asyncio.Task[Any]] | None = getattr(request.app.state, "a2ui_turn_tasks", None)
    if tasks is None:
        tasks = set()
        request.app.state.a2ui_turn_tasks = tasks
    return tasks


@router.post("/turn")
async def create_a2ui_turn(payload: TurnRequest, request: Request) -> Any:
    """Owner turn returning 202 {surface_id, stream_url} for live async streaming (#60).

    ``mode`` is optional (#242): the main agent ignores it; without one, the legacy path plans."""
    engine = _get_engine(request)
    orchestrator = getattr(request.app.state, "orchestrator", None)
    # #182: CODAF_MAIN_AGENT=agentbricks puts the embedded agent here (main TCP app only)
    main_agent = getattr(request.app.state, "main_agent", None)
    prefer_async = "respond-async" in (request.headers.get("prefer") or "").lower()
    use_async = (
        payload.async_mode
        if payload.async_mode is not None
        else (orchestrator is not None or main_agent is not None or prefer_async)
    )

    if use_async:
        owner = str(request.scope["state"]["owner_user"])
        obo = request.headers.get("x-forwarded-access-token")
        surface_id = engine.begin_async_surface()
        # #206: with the main agent there are no threads. Every turn (Genie mode included)
        # appends to the owner's one conversation, whatever id the client sent. The legacy
        # orchestrator keeps its per-thread ids until it retires.
        client_conv = "" if main_agent is not None else (payload.conversation_id or "").strip()
        conv_id = (
            owner_conversation_id(owner)
            if main_agent is not None
            else client_conv or f"conv_{uuid.uuid4().hex[:12]}"
        )

        async def _push_ephemeral(env: dict[str, Any]) -> None:
            engine.push_existing_envelope(surface_id, env)

        async def _push_live(env: dict[str, Any]) -> None:
            emitted = engine.push_existing_envelope(surface_id, env)
            emitted["conversation_id"] = conv_id
            await engine.persist_envelope(
                emitted,
                launched_by=owner,
                factory_id=payload.factory_id,
                conversation_id=conv_id,
                mode=payload.mode,
                prompt=payload.prompt,
            )

        async def _upsert_conversation(
            *,
            genie_conv_id: str | None = None,
        ) -> None:
            async with request_db_connection(request, required=False) as c_conn:
                if c_conn is None:
                    return
                await c_conn.execute(
                    """
                    INSERT INTO codaf.conversations
                      (conversation_id, team_id, launched_by, factory_id, mode, title,
                       genie_conversation_id)
                    VALUES (%s, 'default', %s, %s, %s, %s, %s)
                    ON CONFLICT (conversation_id) DO UPDATE
                    SET mode = EXCLUDED.mode,
                        genie_conversation_id = COALESCE(
                            EXCLUDED.genie_conversation_id,
                            codaf.conversations.genie_conversation_id
                        ),
                        updated_at = NOW()
                    """,
                    (
                        conv_id,
                        owner,
                        payload.factory_id,
                        payload.mode,
                        payload.prompt[:120],
                        genie_conv_id,
                    ),
                )

        async def _lookup_genie_conv_id() -> str | None:
            if client_conv and not client_conv.startswith("conv_"):
                return client_conv
            async with request_db_connection(request, required=False) as c_conn:
                if c_conn is None:
                    return None
                cur = await c_conn.execute(
                    """
                    SELECT genie_conversation_id
                    FROM codaf.conversations
                    WHERE conversation_id = %s AND launched_by = %s
                    """,
                    (conv_id, owner),
                )
                row = await cur.fetchone()
                return str(row[0]) if row and row[0] else None

        async def _maybe_distill(user_turn_id: Any) -> None:
            # Auto-distill quarantined preferences ONLY from owner_browser turns (#72)
            if (
                orchestrator is not None
                and getattr(orchestrator, "auto_distill_preferences", False)
                and user_turn_id
                and payload.factory_id
                and request.scope["state"].get("principal") == "owner_browser"
            ):
                with contextlib.suppress(Exception):
                    tok = await orchestrator._resolve_token(obo)
                    async with request_db_connection(request) as d_conn:
                        if d_conn is not None:
                            await PreferenceDistiller(
                                conn=d_conn,
                                client_factory=orchestrator._get_client,
                            ).distill_from_owner_turn(
                                turn_id=int(user_turn_id),
                                owner_user=owner,
                                principal="owner_browser",
                                token=tok,
                            )

        async def _run_background_turn() -> None:
            try:
                genie_client = getattr(request.app.state, "genie_client", None)
                if main_agent is not None:
                    # #221: one input. Every turn goes to the agent, whatever `mode` an old
                    # client sends: it routes data questions to its own Genie tool, so Genie
                    # turns land in codaf.turns with the rest of the conversation.
                    done = await _drive_main_agent_turn(
                        main_agent,
                        MainAgentTurn(
                            owner_user=owner,
                            prompt=payload.prompt,
                            mode=payload.mode,
                            conversation_id=conv_id,
                            factory_id=payload.factory_id,
                            obo_token=obo,
                            principal=str(
                                request.scope["state"].get("principal") or "owner_browser"
                            ),
                            turn_id=surface_id,
                        ),
                        push_live=_push_live,
                        push_ephemeral=_push_ephemeral,
                        on_activity=lambda label: engine.set_activity(surface_id, label),
                    )
                    if done.get("outcome") not in (None, "ok"):
                        # The agent already sent its alert card (the old UI shows it)
                        await engine.record_turn_error(
                            surface_id, plain_turn_error(outcome=str(done.get("outcome")))
                        )
                    await _maybe_distill(done.get("user_turn_id"))
                elif payload.mode == "ask_genie" and genie_client is not None:
                    # The legacy orchestrator's direct Genie One call (no Claude round-trip)
                    genie_conv = await _lookup_genie_conv_id()
                    await _upsert_conversation(genie_conv_id=genie_conv)

                    async def _genie_progress(status_text: str) -> None:
                        prog_env = engine.create_structured_surface(
                            title="Genie One",
                            mode="ask_genie",
                            blocks=[
                                {
                                    "id": "genie-prog-badge",
                                    "component": "Badge",
                                    "props": {"label": status_text, "tone": "info"},
                                }
                            ],
                        )
                        prog_env["conversation_id"] = conv_id
                        await _push_ephemeral(prog_env)

                    engine.set_activity(surface_id, TURN_ACTIVITY["genie_ask"])
                    genie_res = await genie_client.ask_and_poll(
                        question=payload.prompt,
                        team_id="default",
                        owner_user=owner,
                        factory_id=payload.factory_id,
                        obo_token=obo,
                        conversation_id=genie_conv,
                        max_polls=35,
                        poll_interval_seconds=0.5,
                        on_progress=_genie_progress,
                    )
                    new_genie_conv = str(genie_res.get("conversation_id") or "").strip() or None
                    if new_genie_conv:
                        await _upsert_conversation(genie_conv_id=new_genie_conv)
                    tmp = engine.create_structured_surface(
                        title="Genie One",
                        mode="ask_genie",
                        blocks=build_genie_a2ui_blocks(genie_res),
                    )
                    tmp["conversation_id"] = conv_id
                    await _push_live(tmp)
                elif orchestrator is not None:
                    params = inspect.signature(orchestrator.run_turn).parameters
                    kwargs: dict[str, Any] = {
                        "owner_user": owner,
                        "mode": payload.mode,
                        "prompt": payload.prompt,
                        "factory_id": payload.factory_id,
                        "obo_token": obo,
                        "conversation_id": conv_id,
                    }
                    if "principal" in params:
                        kwargs["principal"] = str(
                            request.scope["state"].get("principal") or "owner_browser"
                        )
                    if "on_stream_envelope" in params:
                        kwargs["on_stream_envelope"] = _push_ephemeral
                    if "on_envelope" in params:
                        kwargs["on_envelope"] = _push_live
                        result = await orchestrator.run_turn(**kwargs)
                    else:
                        result = await orchestrator.run_turn(**kwargs)
                        await _push_live(result.envelope)

                    await _maybe_distill(getattr(result, "user_turn_id", None))
                else:
                    answer_text = (
                        f"Mode `{payload.mode}` received request: {payload.prompt}"
                        if payload.mode == "ask_genie"
                        else f"Drafting coding tickets for: {payload.prompt}"
                    )
                    tmp = engine.create_turn_surface(
                        mode=payload.mode,
                        prompt=payload.prompt,
                        answer_text=answer_text,
                    )
                    await _push_live(tmp)
            except Exception as exc:
                # Log full traceback to APP logs so Databricks Apps logs are never blind,
                # while surfacing only a safe, secret-free diagnostic to the UI (#69).
                logger.exception(
                    "A2UI background turn failed (mode=%s, surface_id=%s, conversation_id=%s)",
                    payload.mode,
                    surface_id,
                    conv_id,
                )
                err_tmp = engine.create_structured_surface(
                    title="Upstream Gateway Error",
                    mode=payload.mode,
                    blocks=[
                        {
                            "id": "err-alert",
                            "component": "Alert",
                            "props": {
                                "tone": "error",
                                "title": "Turn Failed",
                                "message": _safe_turn_error_message(exc, payload.mode),
                            },
                        },
                        {
                            "id": "err-retry",
                            "component": "Button",
                            "props": {
                                "label": "Retry Turn",
                                "onClick": {
                                    "@call": "invoke_codaf_action",
                                    "action": "run_genie_followup",
                                    "payload": {
                                        "prompt": payload.prompt[:500],
                                        "mode": payload.mode,
                                    },
                                },
                            },
                        },
                    ],
                )
                try:
                    await _push_live(err_tmp)
                except Exception:
                    logger.warning(
                        "Failed to persist A2UI error envelope (surface_id=%s)",
                        surface_id,
                        exc_info=True,
                    )
                with contextlib.suppress(Exception):  # logged above; the stream still ends
                    await engine.record_turn_error(surface_id, plain_turn_error(exc))
            finally:
                engine.complete_surface(surface_id)

        tasks = _tracked_tasks(request)
        task = asyncio.create_task(_run_background_turn(), name=f"codaf-a2ui-{surface_id}")
        tasks.add(task)
        task.add_done_callback(tasks.discard)
        return JSONResponse(
            status_code=202,
            content={
                "status": "accepted",
                "conversation_id": conv_id,
                "surface_id": surface_id,
                "stream_url": f"/api/a2ui/stream/{surface_id}",
            },
        )

    answer_text = (
        f"Mode `{payload.mode}` received request: {payload.prompt}"
        if payload.mode == "ask_genie"
        else f"Drafting coding tickets for: {payload.prompt}"
    )
    try:
        envelope = engine.create_turn_surface(
            mode=payload.mode,
            prompt=payload.prompt,
            answer_text=answer_text,
        )
    except A2UIValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return envelope


def _turn_frame(
    surf: A2UISurfaceState, status: str, approval_ids: tuple[str, ...] = (),
    run_ids: tuple[str, ...] = (),
) -> str:
    """The contract's ``turn`` frame for the agent turn on ``surf`` (no ``id:``, so the resume
    cursor stays the last envelope's seq). A failed turn carries its error, not a card."""
    started = surf.started_at.isoformat()
    view = TurnView(
        turn_id=surf.surface_id,
        role="agent",
        created_at=started,
        text=None,
        surface=None if status == "error" or not surf.envelopes else dict(surf.envelopes[-1]),
        status=status,  # type: ignore[arg-type]
        activity=surf.activity if status == "streaming" else None,
        started_at=started,
        error=surf.error if status == "error" else None,
        approval_ids=list(approval_ids),
        run_ids=list(run_ids),
    )
    payload = json.dumps(view.model_dump(mode="json"), separators=(",", ":"), ensure_ascii=True)
    return f"event: turn\ndata: {payload}\n\n"


@router.get("/stream/{surface_id}")
async def stream_a2ui_surface(surface_id: str, request: Request) -> StreamingResponse:
    """Live SSE-only A2UI v1.0 stream with Last-Event-ID resume, <= 15s keepalives & end.

    #220: beside the legacy ``a2ui`` envelopes and ``end`` (the old UI reads them), the
    contract's ``turn`` frames: one when the stream opens and whenever the agent's step changes,
    then a last one (``done``, or ``error`` in plain words, with the proposals the turn raised
    and the runs they started) just before ``end``.
    """
    owner = str(request.scope["state"]["owner_user"])
    engine = _get_engine(request)
    surf = await engine.get_surface_async(surface_id)
    if surf is None:
        raise HTTPException(status_code=404, detail="A2UI surface not found")

    raw_last = request.headers.get("last-event-id", "0").strip()
    try:
        start_after = int(raw_last)
    except ValueError:
        start_after = 0

    heartbeat_interval = min(
        15.0, max(0.02, float(getattr(request.app.state, "sse_heartbeat_interval", 15.0)))
    )

    async def _links() -> tuple[tuple[str, ...], tuple[str, ...]]:
        """Best effort: the turn still ends (and the old UI gets ``end``) if this read fails;
        the conversation re-read carries the links."""
        try:
            async with request_db_connection(request, required=False) as conn:
                if conn is None:
                    return (), ()
                links = await turn_links(conn, owner=owner, turn_ids=[surface_id])
        except Exception as exc:
            logger.warning("Turn links not read (%s): %s", surface_id, type(exc).__name__)
            return (), ()
        found = links.get(surface_id)
        return (found.approval_ids, found.run_ids) if found else ((), ())

    async def _gen() -> AsyncIterator[str]:
        sent_seq = start_after
        sent_activity: tuple[str | None] | None = None
        last_hb = time.monotonic()
        yield ": keepalive\n\n"

        while True:
            if await request.is_disconnected():
                return

            # Clear wakeup event and snapshot completion BEFORE draining envelopes
            surf.updated.clear()
            is_done = surf.completed
            for env in list(surf.envelopes):
                seq = int(env["envelope_seq"])
                if seq <= sent_seq:
                    continue
                sent_seq = seq
                payload = json.dumps(env, separators=(",", ":"), ensure_ascii=True)
                yield f"id: {seq}\nevent: a2ui\ndata: {payload}\n\n"

            if is_done:
                approval_ids, run_ids = await _links()
                status = "error" if surf.error else "done"
                yield _turn_frame(surf, status, approval_ids, run_ids)
                end_data = json.dumps({"surface_id": surface_id}, ensure_ascii=True)
                yield f"event: end\ndata: {end_data}\n\n"
                return
            if sent_activity != (surf.activity,):
                sent_activity = (surf.activity,)
                yield _turn_frame(surf, "streaming")

            try:
                await asyncio.wait_for(surf.updated.wait(), timeout=heartbeat_interval)
            except TimeoutError:
                pass

            now = time.monotonic()
            if now - last_hb >= heartbeat_interval:
                last_hb = now
                yield ": keepalive\n\n"

    return StreamingResponse(
        _gen(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/event")
async def handle_a2ui_event(payload: A2UIEventRequest, request: Request) -> dict[str, Any]:
    """Non-privileged A2UI action handler with monotonic expected_seq conflict guard."""
    if payload.action not in ALLOWED_ACTIONS:
        raise HTTPException(
            status_code=403,
            detail=f"Action {payload.action!r} is privileged or not allowlisted",
        )
    engine = _get_engine(request)
    surf = await engine.get_surface_async(payload.surface_id)
    if surf is None:
        raise HTTPException(status_code=404, detail="A2UI surface not found")
    if surf.current_seq != payload.expected_seq:
        detail = f"Stale envelope_seq: expected {payload.expected_seq}, current {surf.current_seq}"
        raise HTTPException(status_code=409, detail=detail)

    if payload.action == "run_genie_followup":
        orchestrator = getattr(request.app.state, "orchestrator", None)
        main_agent = getattr(request.app.state, "main_agent", None)
        followup_prompt = str(payload.payload.get("prompt") or "").strip()
        if (orchestrator is not None or main_agent is not None) and followup_prompt:
            owner = str(request.scope["state"]["owner_user"])
            obo = request.headers.get("x-forwarded-access-token")
            last_env = surf.envelopes[-1] if surf.envelopes else {}
            conv_id = payload.payload.get("conversation_id") or last_env.get("conversation_id")
            followup_mode = (
                str(payload.payload.get("mode"))
                if payload.payload.get("mode") in {"ask_genie", "plan_coding"}
                else "ask_genie"
            )
            if main_agent is not None:
                result = await main_agent.run_turn(
                    MainAgentTurn(
                        owner_user=owner,
                        prompt=followup_prompt,
                        mode=followup_mode,
                        conversation_id=str(conv_id) if conv_id else None,
                        factory_id=payload.payload.get("factory_id"),
                        obo_token=obo,
                    )
                )
                return {
                    "ok": True,
                    "action": payload.action,
                    "conversation_id": result.conversation_id,
                    "envelope": result.surface,
                }
            res = await orchestrator.run_turn(
                owner_user=owner,
                mode=followup_mode,
                prompt=followup_prompt,
                factory_id=payload.payload.get("factory_id"),
                obo_token=obo,
                conversation_id=str(conv_id) if conv_id else None,
            )
            return {
                "ok": True,
                "action": payload.action,
                "conversation_id": res.conversation_id,
                "envelope": res.envelope,
            }

    if payload.action == "save_preference_suggestion":
        owner = str(request.scope["state"]["owner_user"])
        principal = str(request.scope["state"]["principal"])
        try:
            async with request_db_connection(request) as conn:
                assert conn is not None
                pref = await PreferenceStore(conn).suggest_quarantined(
                    principal=principal,
                    team_id=str(payload.payload.get("team_id") or "default"),
                    owner=owner,
                    factory_id=str(payload.payload.get("factory_id") or ""),
                    pref_key=str(payload.payload.get("pref_key") or ""),
                    value_text=str(payload.payload.get("value_text") or ""),
                    raw_signal=str(payload.payload.get("raw_signal") or ""),
                    source_type="llm_suggested",
                    source_ref=payload.surface_id,
                )
        except PreferenceError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"ok": True, "action": payload.action, "preference": pref}

    return {"ok": True, "action": payload.action, "surface_id": payload.surface_id}
