"""Auto-registered FastAPI router for explicit-mode A2UI v1.0 turns, SSE stream & events."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from codaf.a2ui.engine import ALLOWED_ACTIONS, A2UIEngine, A2UIValidationError
from codaf.db.pool import request_db_connection
from codaf.memory.preferences import PreferenceError, PreferenceStore

router = APIRouter(prefix="/api/a2ui", tags=["a2ui"])


class TurnRequest(BaseModel):
    mode: Literal["ask_genie", "plan_coding"]
    prompt: str = Field(min_length=1, max_length=8000)
    factory_id: str | None = None
    conversation_id: str | None = None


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


@router.post("/turn")
async def create_a2ui_turn(payload: TurnRequest, request: Request) -> dict[str, Any]:
    """Explicit-mode turn (Ask Genie vs Plan Coding); never silently switches modes."""
    orchestrator = getattr(request.app.state, "orchestrator", None)
    if orchestrator is not None:
        owner = str(request.scope["state"]["owner_user"])
        obo = request.headers.get("x-forwarded-access-token")
        result = await orchestrator.run_turn(
            owner_user=owner,
            mode=payload.mode,
            prompt=payload.prompt,
            factory_id=payload.factory_id,
            obo_token=obo,
            conversation_id=payload.conversation_id,
        )
        return result.envelope

    engine = _get_engine(request)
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


@router.get("/stream/{surface_id}")
async def stream_a2ui_surface(surface_id: str, request: Request) -> StreamingResponse:
    """SSE-only A2UI v1.0 stream with Last-Event-ID resume and Postgres fallback."""
    engine = _get_engine(request)
    surf = await engine.get_surface_async(surface_id)
    if surf is None:
        raise HTTPException(status_code=404, detail="A2UI surface not found")

    raw_last = request.headers.get("last-event-id", "0").strip()
    try:
        start_after = int(raw_last)
    except ValueError:
        start_after = 0

    async def _gen() -> AsyncIterator[str]:
        yield ": keepalive\n\n"
        for env in surf.envelopes:
            seq = int(env["envelope_seq"])
            if seq <= start_after:
                continue
            yield f"id: {seq}\nevent: a2ui\ndata: {json.dumps(env)}\n\n"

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
    """Exempt non-privileged A2UI action handler with monotonic expected_seq conflict guard."""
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
        followup_prompt = str(payload.payload.get("prompt") or "").strip()
        if orchestrator is not None and followup_prompt:
            owner = str(request.scope["state"]["owner_user"])
            obo = request.headers.get("x-forwarded-access-token")
            last_env = surf.envelopes[-1] if surf.envelopes else {}
            conv_id = payload.payload.get("conversation_id") or last_env.get("conversation_id")
            res = await orchestrator.run_turn(
                owner_user=owner,
                mode="ask_genie",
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
