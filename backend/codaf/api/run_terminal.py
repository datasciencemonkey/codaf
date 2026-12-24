"""Auto-registered owner route for Open terminal on runs (#348): ``WS /ws/runs/{run_id}/terminal``.

The owner watches the run's own worker pane, view-only, relayed in-process from Omnigent's attach
(``codaf.terminal.run_relay``). Mounted only while ``CODAF_ENABLE_RUN_TERMINAL`` is on
(``MOUNTED_WHEN``: on in labs, off for Marketplace, enforced by the build audit and refused at
boot on a Marketplace build); with it off the route does not exist.

* The upgrade passes ``TrustBoundaryMiddleware`` unchanged: owner + JWKS + Origin. Its refusals
  come before accept (the browser sees an HTTP 403). No token or ticket goes in the URL.
* Every refusal of this route's own comes **after** ``accept()``: a ``terminal_closed`` frame,
  then the close code and reason (``run_relay.CLOSES``), so the browser can say why and what to do.
* The target is resolved here, from the run's newest attempt as this install recorded it
  (``omni_host_id``/``omni_session_id``); the browser sends only the run id.
* The socket closes at the browser token's ``exp`` (read from the token the middleware verified)
  or after an hour, whichever is first.
* Open, close and refusal are audited (``emit_security_audit``; open and close also as the run's
  ``terminal_opened``/``terminal_closed`` events). Never a token, never what is on the screen.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import re
import time
import uuid
from typing import Any

from fastapi import APIRouter, WebSocket

from codaf.db.pool import request_db_connection
from codaf.execution import omni
from codaf.execution.codaf_wrapper import _has_claude_terminal
from codaf.interfaces.sandbox import SandboxState
from codaf.observability import emit_security_audit
from codaf.terminal.bearer_source import jwt_expiry
from codaf.terminal.run_relay import (
    CLOSES,
    Close,
    TerminalRelay,
    TerminalSlots,
    Timing,
    call_close,
    frame,
    iso,
    refusal,
)
from codaf.worker import messaging

logger = logging.getLogger(__name__)

MOUNTED_WHEN = "enable_run_terminal"  # registry.py mounts this router only while it is on
router = APIRouter(tags=["runs"])
_RUN_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
_NOT_RUNNING = frozenset({SandboxState.STOPPING, SandboxState.STOPPED, SandboxState.FAILED})
_FINAL_SECONDS = 2.0  # the terminal_closed frame and the close, to a browser that may not read


def _resolver(app: Any) -> Any:
    return getattr(getattr(app.state, "worker", None), "_target_resolver", None)


def _sessions(app: Any) -> omni.OmniSessions | None:
    """The dispatcher's side of the runs' Omni sessions: the owner's secure-code credential."""
    return getattr(_resolver(app), "omni_sessions", None)


def _slots(app: Any) -> TerminalSlots:
    slots = getattr(app.state, "run_terminal_slots", None)
    if slots is None:
        slots = app.state.run_terminal_slots = TerminalSlots()
    return slots


async def _load(websocket: WebSocket, run_id: str, owner: str) -> messaging.MessageTarget | None:
    async with request_db_connection(websocket) as conn:  # type: ignore[arg-type]
        return await messaging.load_target(conn, run_id, owner)


async def _record(websocket: WebSocket, target: messaging.MessageTarget, kind: str,
                  data: dict[str, Any]) -> None:
    """The run's ``terminal_opened``/``terminal_closed`` event (source ``human``)."""
    async with request_db_connection(websocket) as conn:  # type: ignore[arg-type]
        await conn.execute(
            """
            INSERT INTO codaf.events (team_id, launched_by, factory_id, run_id, source, type, data)
            VALUES (%s, %s, %s, %s, 'human', %s, %s::jsonb)
            """,
            (target.team_id, target.launched_by, target.factory_id, target.run_id, kind,
             json.dumps(data, ensure_ascii=True)),
        )


async def _diagnose(app: Any, target: messaging.MessageTarget) -> Close:
    """Omnigent ended the attach (or refused one) without saying why: read the worker's state.
    A Sandbox that is gone or stopped is final; a runner offline is relaunching; a runner online
    with no claude pane means Claude exited."""
    client = getattr(_resolver(app), "client", None)
    if client is not None and target.sandbox_id:
        try:
            info = await client.get(target.sandbox_id)
        except Exception as exc:  # noqa: BLE001 - only Omnigent's answer is left to read
            logger.info("Sandbox read for the terminal failed: %s", type(exc).__name__)
        else:
            if info is None or info.state in _NOT_RUNNING:
                return CLOSES["gone"]
    sessions = _sessions(app)
    if sessions is None or target.host_id is None or target.session_id is None:
        return CLOSES["gone"]
    try:
        snapshot = await sessions.session_status(target.host_id, target.session_id)
    except omni.OmniCallError as exc:
        return call_close(exc) or CLOSES["gone"]
    if snapshot.get("runner_online") is False:
        return CLOSES["starting"]
    return CLOSES["starting"] if _has_claude_terminal(snapshot) else CLOSES["exited"]


async def _recheck(websocket: WebSocket, owner: str, attached: messaging.MessageTarget,
                   sessions: omni.OmniSessions) -> Close | None:
    """The run, its newest attempt and the owner's sign-in, read again."""
    target = await _load(websocket, attached.run_id, owner)
    why = refusal(target, has_omni=True)
    if why is not None:
        return why
    assert target is not None
    if (target.attempt_id, target.host_id, target.session_id) != (
        attached.attempt_id, attached.host_id, attached.session_id
    ):
        return CLOSES["starting"]  # a new attempt: reconnect to its pane
    return None if await sessions.signed_in() else CLOSES["signed_out"]


def _deadline(websocket: WebSocket, timing: Timing, now: float) -> float:
    """The browser token's ``exp`` (the middleware verified the token), capped at an hour."""
    exp = jwt_expiry(websocket.headers.get("x-forwarded-access-token", "").strip())
    cap = now + timing.max_lifetime_seconds
    return cap if exp is None else min(float(exp), cap)


async def _final(websocket: WebSocket, close: Close) -> None:
    """``terminal_closed``, then the close frame; bounded, for a browser that does not read."""
    payload = frame("terminal_closed", {"kind": close.kind, "code": close.code,
                                        "reason": close.reason})

    async def send() -> None:
        await websocket.send_text(payload)
        await websocket.close(code=close.code, reason=close.reason)

    with contextlib.suppress(Exception):
        await asyncio.wait_for(send(), _FINAL_SECONDS)


@router.websocket("/ws/runs/{run_id}/terminal")
async def run_terminal(websocket: WebSocket, run_id: str) -> None:
    """Watch the run's worker pane, view-only (owner, JWKS and Origin checked by the
    middleware before this runs)."""
    await websocket.accept()
    app = websocket.app
    owner = str(websocket.scope["state"]["owner_user"])
    viewer = uuid.uuid4().hex[:12]
    timing = getattr(app.state, "run_terminal_timing", None) or Timing()
    started = time.time()
    audit: dict[str, Any] = {"run_id": run_id if _RUN_ID_RE.fullmatch(run_id) else None,
                             "viewer": viewer}
    slots = _slots(app)
    target: messaging.MessageTarget | None = None
    holds_slot = opened = False
    relay: TerminalRelay | None = None
    upstream: Any = None
    close = CLOSES["error"]
    try:
        sessions = _sessions(app)
        if not _RUN_ID_RE.fullmatch(run_id):
            close = CLOSES["not_found"]
            return
        target = await _load(websocket, run_id, owner)
        why = refusal(target, has_omni=sessions is not None)
        if why is not None:
            close = why
            return
        assert target is not None and sessions is not None
        assert target.host_id is not None and target.session_id is not None
        if not await sessions.signed_in():
            close = CLOSES["signed_out"]
            return
        if not slots.take(run_id):
            close = CLOSES["busy"]
            return
        holds_slot = True
        deadline = _deadline(websocket, timing, started)
        try:
            upstream = await sessions.attach_terminal(target.host_id, target.session_id)
        except omni.OmniCallError as exc:
            close = call_close(exc) or await _diagnose(app, target)
            return
        opened = True
        audit.update(sandbox_id=target.sandbox_id, attempt_id=target.attempt_id,
                     omni_session_id=target.session_id, mode="view", source="omni_attach")
        emit_security_audit("run_terminal_opened", actor=owner, details=dict(audit))
        await _record(websocket, target, "terminal_opened", {
            "text": "The owner opened the worker's terminal, view-only.", **audit})
        await websocket.send_text(frame("terminal_open", {
            "run_id": run_id, "mode": "view", "source": "omni_attach",
            "closes_at": iso(deadline), "shared_sandbox": target.sandbox_shared,
        }))
        relay = TerminalRelay(
            websocket, upstream, deadline=deadline, timing=timing,
            recheck=lambda: _recheck(websocket, owner, target, sessions),
            diagnose=lambda: _diagnose(app, target),
        )
        close = await relay.run()
    except Exception as exc:  # noqa: BLE001 - the browser gets 1011 and a reason, never details
        logger.warning("Run terminal relay failed: %s", type(exc).__name__)
        close = CLOSES["error"]
    finally:
        if holds_slot:
            slots.give(run_id)
        details = {**audit, "kind": close.kind, "code": close.code}
        if opened and target is not None:
            details.update(seconds=round(time.time() - started, 1),
                           bytes=relay.bytes_sent if relay is not None else 0)
            emit_security_audit("run_terminal_closed", actor=owner, details=details)
            with contextlib.suppress(Exception):
                await _record(websocket, target, "terminal_closed", {
                    "text": f"The worker's terminal closed: {close.reason}", **details})
        else:
            emit_security_audit("run_terminal_refused", actor=owner, details=details)
        if close.kind != "closed":  # the browser left: nothing to tell it
            await _final(websocket, close)
        if upstream is not None:
            with contextlib.suppress(Exception):
                await upstream.close()
