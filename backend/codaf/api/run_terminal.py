"""Auto-registered owner route for Open terminal on runs (#348): ``WS /ws/runs/{run_id}/terminal``.

The owner watches the run's own worker pane, relayed in-process
(``codaf.terminal.run_relay``) from one ``TerminalBackend`` (``codaf.terminal.backends``):
Omnigent's attach (``omni_attach``) while the owner is signed in with secure code, else, or when
Omnigent is down or refuses the token, #351's direct path (``sandbox_bridge``: the root-owned
bridge over SDK PTY exec, on this socket's own OBO token). Every socket opens ``view``; Take
control (``codaf.terminal.control``) makes it the run's one writer, on the same path, with a
ticket ``POST /api/runs/{run_id}/terminal/control`` minted for it (``run_terminal_control``).
Mounted only while ``CODAF_ENABLE_RUN_TERMINAL`` is on
(``MOUNTED_WHEN``: on in labs, off for Marketplace, enforced by the build audit and refused at
boot on a Marketplace build); with it off the route does not exist.

* The upgrade passes ``TrustBoundaryMiddleware`` unchanged: owner + JWKS + Origin. Its refusals
  come before accept (the browser sees an HTTP 403). No token or ticket goes in the URL.
* Every refusal of this route's own comes **after** ``accept()``: a ``terminal_closed`` frame,
  then the close code and reason (``run_relay.CLOSES``), so the browser can say why and what to do.
* The target is resolved here, from the run's newest attempt as this install recorded it
  (``omni_host_id``/``omni_session_id``); the browser sends only the run id. Whether other runs
  are active in its Sandbox (``holds_other_runs``, the notice) is the app's own record
  (``active_run_ids``), read at open and at every re-check; a change is a ``terminal_state``.
* The socket closes at the browser token's ``exp`` (read from the token the middleware verified)
  or after an hour, whichever is first.
* Open, close and refusal are audited (``emit_security_audit``: who, run, attempt, session,
  kind, code, seconds, bytes). Never a token, never what is on the screen. Watching writes no
  run event: it is not run activity (the Floor's "last event"); Take control's grants,
  hand-backs and refusals are (``codaf.events``, source ``human``), with counts, never keys.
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

from codaf.api.views import RunTerminalView
from codaf.db.pool import request_db_connection
from codaf.execution import omni
from codaf.execution.codaf_wrapper import _has_claude_terminal
from codaf.execution.reusable import active_run_ids
from codaf.interfaces.sandbox import SandboxState
from codaf.observability import emit_security_audit
from codaf.terminal import control
from codaf.terminal.backends import TerminalBackend, TerminalRefusedError, TerminalTarget
from codaf.terminal.bearer_source import jwt_expiry
from codaf.terminal.run_relay import (
    CLOSES,
    Close,
    OmniAttachBackend,
    TerminalRelay,
    TerminalSlots,
    Timing,
    call_close,
    frame,
    iso,
    refusal,
    refused_close,
)
from codaf.terminal.sandbox_bridge import OboTokenCredential, SandboxBridgeBackend
from codaf.worker import messaging

logger = logging.getLogger(__name__)

MOUNTED_WHEN = "enable_run_terminal"  # registry.py mounts this router only while it is on
router = APIRouter(tags=["runs"])
_RUN_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
_NOT_RUNNING = frozenset({SandboxState.STOPPING, SandboxState.STOPPED, SandboxState.FAILED})
_FINAL_SECONDS = 1.0  # the terminal_closed frame, then the close, to a browser that may not read
_DIAGNOSE_SECONDS = 10.0  # reading the worker's state (the Sandbox, then the Omni session)


def _resolver(app: Any) -> Any:
    return getattr(getattr(app.state, "worker", None), "_target_resolver", None)


def _sessions(app: Any) -> omni.OmniSessions | None:
    """The dispatcher's side of the runs' Omni sessions: the owner's secure-code credential."""
    return getattr(_resolver(app), "omni_sessions", None)


def terminal_view(
    target: messaging.MessageTarget, *, enabled: bool, signed_in: bool, holds_other_runs: bool,
    controlled: bool = False,
) -> RunTerminalView | None:
    """``RunView.terminal``: what the route would do if the owner opened it now (null while the
    flag is off). ``signed_in``: the secure-code sign-in, so Omnigent's attach; without it, the
    direct path on the browser's own sign-in. ``controlled``: a socket holds the run's writer
    lease (#350)."""
    if not enabled:
        return None
    why = refusal(target)
    path = None if why is not None else ("omni" if signed_in else "direct")
    blocked = (why.reason if why is not None else control.CONTROLLED if controlled
               else control.DIRECT_SHARED if path == "direct" and holds_other_runs else None)
    return RunTerminalView(
        can_open=why is None, blocked_reason=None if why is None else why.reason, path=path,
        can_take_control=blocked is None, shared_sandbox=holds_other_runs,
        control_blocked_reason=blocked,
        sandbox_id=None if target.attempt_ended else target.sandbox_id,
    )


def control_board(app: Any) -> control.ControlBoard:
    """The app's terminal sockets, writer leases and tickets (#350; one instance holds them)."""
    board = getattr(app.state, "run_terminal_control", None)
    if board is None:
        board = app.state.run_terminal_control = control.ControlBoard()
    return board  # type: ignore[no-any-return]




async def holds_other_runs(conn: Any, target: messaging.MessageTarget) -> bool:
    """Another run is active in this run's Sandbox, from the app's records (#315)."""
    if not target.sandbox_id:
        return False
    return bool(await active_run_ids(conn, target.sandbox_id) - {target.run_id})


def _bridge(app: Any, credential: OboTokenCredential) -> TerminalBackend:
    """#351's direct path for one socket, on its OBO credential."""
    factory = getattr(app.state, "run_terminal_bridge", None)  # tests stand one in
    if factory is not None:
        return factory(credential)  # type: ignore[no-any-return]
    host = getattr(_resolver(app), "workspace_host", "") or ""
    return SandboxBridgeBackend(host, credential)


def _slots(app: Any) -> TerminalSlots:
    slots = getattr(app.state, "run_terminal_slots", None)
    if slots is None:
        slots = app.state.run_terminal_slots = TerminalSlots()
    return slots


async def _diagnose(app: Any, target: messaging.MessageTarget, *, via_omni: bool) -> Close:
    """The backend ended (or refused) without saying why: read the worker's state, within
    ``_DIAGNOSE_SECONDS`` (else ``unreachable``)."""
    try:
        async with asyncio.timeout(_DIAGNOSE_SECONDS):  # not wait_for: see TerminalRelay
            return await _worker_state(app, target, via_omni)
    except TimeoutError:
        return CLOSES["unreachable"]


async def _worker_state(app: Any, target: messaging.MessageTarget, via_omni: bool) -> Close:
    """A Sandbox that is gone or stopped is final; a runner offline is relaunching; a runner
    online with no claude pane means Claude exited. Off Omni's path only the Sandbox is read
    (the reconnect's own open says the rest)."""
    client = getattr(_resolver(app), "client", None)
    if client is not None and target.sandbox_id:
        try:
            info = await client.get(target.sandbox_id)
        except Exception as exc:  # noqa: BLE001 - only Omnigent's answer is left to read
            logger.info("Sandbox read for the terminal failed: %s", type(exc).__name__)
        else:
            if info is None or info.state in _NOT_RUNNING:
                return CLOSES["gone"]
    if not via_omni:
        return CLOSES["starting"]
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


class _Attached:
    """What a socket opened on, for its re-checks."""

    def __init__(self, target: messaging.MessageTarget, source: str, shared: bool) -> None:
        self.target = target
        self.source = source
        self.shared = shared
        self.relay: TerminalRelay | None = None
        self.control: control.ControlSession | None = None


async def _recheck(websocket: WebSocket, owner: str, attached: _Attached,
                   sessions: omni.OmniSessions | None) -> Close | None:
    """The run, its newest attempt, the sign-in Omnigent's path rides on, and the runs active
    in the Sandbox, read again."""
    was = attached.target
    async with request_db_connection(websocket) as conn:  # type: ignore[arg-type]
        target = await messaging.load_target(conn, was.run_id, owner)
        why = refusal(target)
        if why is not None:
            return why
        assert target is not None
        shared = await holds_other_runs(conn, target)
    if (target.attempt_id, target.host_id, target.session_id) != (
        was.attempt_id, was.host_id, was.session_id
    ):
        return CLOSES["starting"]  # a new attempt: reconnect to its pane
    if attached.source == "omni_attach" and not (sessions and await sessions.signed_in()):
        return CLOSES["signed_out"]  # Omnigent's socket outlives its token: reconnect direct
    session = attached.control
    if shared != attached.shared and attached.relay is not None:
        attached.shared = shared
        if session is None or session.mode == "view":
            attached.relay.push_text(frame("terminal_state", {
                "mode": "view", "source": attached.source, "shared_sandbox": shared}))
    if session is not None:  # every reading: a grant may have read it since (#350)
        session.shared_changed(shared)  # the notice, or direct control back to view
    return None


async def _fresh(websocket: WebSocket, owner: str, attached: _Attached) -> tuple[Close | None,
                                                                                bool]:
    """Take control's own read of the run (#350): why the terminal should not be open, else
    whether its Sandbox holds other runs now."""
    was = attached.target
    async with request_db_connection(websocket) as conn:  # type: ignore[arg-type]
        target = await messaging.load_target(conn, was.run_id, owner)
        why = refusal(target)
        if why is not None:
            return why, attached.shared
        assert target is not None
        if (target.attempt_id, target.host_id, target.session_id) != (
            was.attempt_id, was.host_id, was.session_id
        ):
            return CLOSES["starting"], attached.shared
        attached.shared = await holds_other_runs(conn, target)
        return None, attached.shared


async def _record(websocket: WebSocket, target: messaging.MessageTarget, kind: str,
                  data: dict[str, Any]) -> None:
    """One Take control row on the run's timeline (``codaf.events``, source ``human``)."""
    async with request_db_connection(websocket) as conn:  # type: ignore[arg-type]
        await conn.execute(
            "INSERT INTO codaf.events (team_id, launched_by, factory_id, run_id, source, type,"
            " data) VALUES (%s, %s, %s, %s, 'human', %s, %s::jsonb)",
            (target.team_id, target.launched_by, target.factory_id, target.run_id, kind,
             json.dumps(data, ensure_ascii=True)),
        )


def _turn_reader(sessions: omni.OmniSessions, target: messaging.MessageTarget) -> Any:
    """The worker's turn from its Omni session (Omnigent's reading: unconfirmed)."""
    async def turn() -> str:
        assert target.host_id is not None and target.session_id is not None
        return control.turn_of(await sessions.session_status(target.host_id, target.session_id))
    return turn


def _deadline(websocket: WebSocket, timing: Timing, now: float) -> float:
    """The browser token's ``exp`` (the middleware verified the token), capped at an hour."""
    exp = jwt_expiry(websocket.headers.get("x-forwarded-access-token", "").strip())
    cap = now + timing.max_lifetime_seconds
    return cap if exp is None else min(float(exp), cap)


async def _final(websocket: WebSocket, close: Close) -> None:
    """``terminal_closed``, then the close frame, each bounded: a browser that stopped reading
    (``lagging``) still gets the close code when the frame before it cannot go."""
    payload = frame("terminal_closed", {"kind": close.kind, "code": close.code,
                                        "reason": close.reason})
    with contextlib.suppress(Exception):
        await asyncio.wait_for(websocket.send_text(payload), _FINAL_SECONDS)
    with contextlib.suppress(Exception):
        await asyncio.wait_for(websocket.close(code=close.code, reason=close.reason),
                               _FINAL_SECONDS)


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
    session: control.ControlSession | None = None
    upstream: Any = None
    close = CLOSES["error"]
    try:
        sessions = _sessions(app)
        if not _RUN_ID_RE.fullmatch(run_id):
            close = CLOSES["not_found"]
            return
        async with request_db_connection(websocket) as conn:  # type: ignore[arg-type]
            target = await messaging.load_target(conn, run_id, owner)
            why = refusal(target)
            if why is not None:
                close = why
                return
            assert target is not None
            shared = await holds_other_runs(conn, target)
        busy = slots.take(run_id)
        if busy is not None:
            close = busy
            return
        holds_slot = True
        deadline = _deadline(websocket, timing, started)
        pane = TerminalTarget(run_id=run_id, sandbox_id=str(target.sandbox_id),
                              host_id=target.host_id, session_id=target.session_id,
                              holds_other_runs=shared)
        backends: list[TerminalBackend] = []
        if sessions is not None and await sessions.signed_in():
            backends.append(OmniAttachBackend(sessions))
        obo = websocket.headers.get("x-forwarded-access-token", "").strip()
        if obo:  # the direct path, on this socket's own OBO token (until its exp)
            backends.append(_bridge(app, OboTokenCredential(obo, expires_at=deadline)))
        close = CLOSES["signed_out"]
        source = ""
        served: TerminalBackend | None = None
        for i, backend in enumerate(backends):
            try:
                upstream = await backend.open(pane, "view")
            except TerminalRefusedError as exc:
                via_omni = backend.source == "omni_attach"
                close = (await _diagnose(app, target, via_omni=via_omni)
                         if exc.kind == "unknown" else refused_close(exc))
                # Omnigent refusing the sign-in or down: the direct path, when there is one
                if via_omni and close.kind in {"signed_out", "unreachable"} and i + 1 < len(
                    backends
                ):
                    continue
                return
            source, served = backend.source, backend
            break
        if upstream is None or served is None:
            return
        opened = True
        attached = _Attached(target, source, shared)
        session = attached.control = control.ControlSession(
            board=control_board(app), owner=owner, target=pane, backend=served, source=source,
            shared=shared, timing=timing,
            fresh=lambda: _fresh(websocket, owner, attached),
            record=lambda kind, data: _record(websocket, target, kind, data),
            turn=(_turn_reader(sessions, target)
                  if source == "omni_attach" and sessions is not None else None),
        )
        audit.update(sandbox_id=target.sandbox_id, attempt_id=target.attempt_id,
                     omni_session_id=target.session_id, mode="view", source=source,
                     shared_sandbox=shared, socket=session.socket_id)
        emit_security_audit("run_terminal_opened", actor=owner, details=dict(audit))
        relay = attached.relay = session.relay = TerminalRelay(
            websocket, upstream, deadline=deadline, timing=timing,
            first=frame("terminal_open", {
                "run_id": run_id, "mode": "view", "source": source,
                "closes_at": iso(deadline), "shared_sandbox": shared,
            }),
            recheck=lambda: _recheck(websocket, owner, attached, sessions),
            diagnose=lambda: _diagnose(app, target, via_omni=source == "omni_attach"),
            control=session,
        )
        session.push("opened")
        session.board.join(session)
        close = await relay.run()
    except Exception as exc:  # noqa: BLE001 - the browser gets 1011 and a reason, never details
        logger.warning("Run terminal relay failed: %s", type(exc).__name__)
        close = CLOSES["error"]
    finally:
        if holds_slot:
            slots.give(run_id)
        if relay is not None:  # the pane it reads now: the view, or the control pane
            upstream = relay.upstream
        details = {**audit, "kind": close.kind, "code": close.code}
        if opened and target is not None:
            details.update(seconds=round(time.time() - started, 1),
                           bytes=relay.bytes_sent if relay is not None else 0)
            emit_security_audit("run_terminal_closed", actor=owner, details=details)
        else:
            emit_security_audit("run_terminal_refused", actor=owner, details=details)
        if close.kind != "closed":  # the browser left: nothing to tell it
            await _final(websocket, close)
        if upstream is not None:
            with contextlib.suppress(Exception):
                await upstream.close()
        if session is not None:  # a writer hands back (#350): the lease, the record
            with contextlib.suppress(Exception):
                await session.closed()
