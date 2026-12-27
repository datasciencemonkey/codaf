"""Open terminal on runs (#348; ``docs/superpowers/specs/2026-12-23-open-terminal-design.md``):
the in-process relay from a run's worker pane to the owner's browser. Every socket opens
view-only; Take control (#350, ``codaf.terminal.control``) swaps in the writable pane and back.

browser ⇄ ``WS /ws/runs/{run_id}/terminal`` (``api/run_terminal.py``) ⇄ ``TerminalRelay`` ⇄
Omnigent's own attach for the run's session (``OmniSessions.attach_terminal``: ``read_only=true``,
on the owner's secure-code credential, which stays in app memory). The app spawns nothing and puts
nothing in the Sandbox; the target is only ever the session this install recorded for the run's
newest attempt (``codaf.sandbox_attempts``), never one the browser or the Sandbox names.

* Pane bytes go to the browser as binary frames of at most ``FRAME_MAX``. Omnigent's own JSON
  control frames (``tmux-replies``, ``clipboard-write``) are dropped.
* View-only: nothing the browser sends goes to Omnigent (no input, resize or query reply), so the
  viewer never types into or resizes the pane; a browser frame over ``FRAME_MAX`` closes (1009).
  In control only the owner's input goes, through ``control.InputGate``; never a resize.
* At most ``QUEUE_MAX`` bytes wait for a slow browser. Past that the relay stops reading Omnigent
  for up to ``lag_seconds``, then closes (``lagging``: a reconnect repaints the screen). tmux keeps
  reading the worker's pane whatever its clients do, so the worker is never slowed.
* A ``terminal_ping`` every 25 s; every 15 s the run, its attempt and the owner's sign-in are read
  again; the socket closes at the browser token's ``exp`` (4401). An app restart closes it with
  1012 (uvicorn's shutdown).
* Every close is a ``terminal_closed`` frame (``api/views.py``), then the close frame with the
  same code and reason (``CLOSES``).
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import time
from collections import deque
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Any

from starlette.websockets import WebSocketDisconnect
from websockets.exceptions import ConnectionClosed

from codaf.execution import omni
from codaf.terminal.backends import (
    TerminalMode,
    TerminalRefusedError,
    TerminalSource,
    TerminalTarget,
)
from codaf.worker.messaging import MessageTarget

logger = logging.getLogger(__name__)

FRAME_MAX = 64 * 1024
QUEUE_MAX = 1024 * 1024
VIEWERS_PER_RUN = 3
STREAMS_MAX = 8  # the app's own cap on open relays (one instance holds them all)


@dataclass(frozen=True, slots=True)
class Timing:
    ping_seconds: float = 25.0
    recheck_seconds: float = 15.0
    lag_seconds: float = 10.0
    max_lifetime_seconds: float = 3600.0  # when the browser token carries no exp
    # Take control (#350, ``codaf.terminal.control``)
    turn_seconds: float = 2.0  # the worker's turn, read from Omnigent while in control
    control_idle_seconds: float = 300.0  # control drops to view after this without input
    confirm_seconds: float = 10.0  # a Ctrl-C waits this long for the owner's OK


# Longer than BridgeStream.close takes to say goodbye (CLOSE_WAIT_SECONDS, 3 s)
STOP_GRACE_SECONDS = 5.0
STOP_TRIES = 3


@dataclass(frozen=True, slots=True)
class Close:
    """How a terminal ends: its close code, ``TerminalCloseKind`` and plain words (<= 123 bytes,
    the close frame's limit)."""

    code: int
    kind: str
    reason: str


CLOSES: dict[str, Close] = {c.kind: c for c in (
    Close(1000, "closed", "The terminal was closed."),
    Close(1009, "too_big", "The browser sent more than 64 KiB at once."),
    Close(1011, "error", "PartyFact couldn't relay the terminal. Open it again."),
    Close(4401, "expired", "Your browser sign-in expired. Reconnect to keep watching."),
    Close(4403, "signed_out", "Sign in with secure code to watch the worker's terminal."),
    Close(4404, "not_found", "Run not found."),
    Close(4408, "lagging", "The terminal fell behind. Reconnect to repaint it."),
    Close(4409, "no_terminal", "This run's worker isn't an Omni session, so it has no terminal."),
    Close(4410, "gone", "The run is closed and its Sandbox is gone. See its results."),
    Close(4411, "exited", "Claude exited in the worker's pane. Message the worker to start it."),
    Close(4425, "starting", "The worker is starting. The terminal opens once it's ready."),
    Close(4429, "busy", "This run already has 3 terminals open. Close one first."),
    Close(4502, "unreachable", "Omni can't be reached right now. Try again in a moment."),
)}
UNKNOWN_SESSION = replace(
    CLOSES["no_terminal"], reason="PartyFact can't tell which Omni session is this worker's."
)
APP_BUSY = replace(
    CLOSES["busy"], reason="PartyFact already has 8 terminals open. Close one first."
)
_LIVE_CHAT = frozenset({"open", "closing"})
_LIVE_RUN = frozenset({"running", "publishing"})
_LIVE_ATTEMPT = frozenset({"launched", "result_ready"})
# Omnigent closes that say nothing about why: read the worker's state. Any other close (a
# protocol, policy or app code it does not document) is an error, never "starting", so the
# browser does not retry it forever.
_DIAGNOSED_CLOSES = frozenset({None, 1000, 1001, 1006, 1011, 1012, 1013, 4405, 4500})


def refusal(target: MessageTarget | None) -> Close | None:
    """Why this run's pane cannot be watched now, by either path; None when it can. Only the
    session this install recorded for the run's newest attempt, never one another run also has
    (both paths find the pane by it)."""
    if target is None:
        return CLOSES["not_found"]
    if target.attempt_ended or target.chat_state == "closed":
        return CLOSES["gone"]
    if target.chat_state not in _LIVE_CHAT:
        if target.run_state in {"queued", "dispatched"} or target.attempt_state in {
            None, "created", "prepared"
        }:
            return CLOSES["starting"]
        if target.run_state not in _LIVE_RUN or target.attempt_state not in _LIVE_ATTEMPT:
            return CLOSES["gone"]
    if target.host_id is None:
        return CLOSES["no_terminal"]
    if target.session_id is None:
        return CLOSES["starting"]
    if (
        target.session_shared or not target.chat_is_this_attempt
        or not omni.HOST_ID_RE.fullmatch(target.host_id)
        or not omni.SESSION_ID_RE.fullmatch(target.session_id)
    ):
        return UNKNOWN_SESSION
    return None


def call_close(exc: omni.OmniCallError) -> Close | None:
    """What a failed Omnigent call says, or None when the worker's state must be read."""
    if exc.kind == "signed_out":
        return CLOSES["signed_out"]
    if exc.kind == "invalid":
        return UNKNOWN_SESSION
    if exc.kind == "unreachable":
        return CLOSES["unreachable"]
    if exc.kind == "gone":
        return None  # 404: no terminal yet, or no worker any more
    return CLOSES["error"]  # any other answer, a redirect included


def refused_close(exc: TerminalRefusedError) -> Close:
    """A backend's refusal at open: its relay close, with the backend's own plain words."""
    if exc.kind == "view_only":
        return replace(CLOSES["error"], reason=exc.reason[:120])
    close = CLOSES.get(exc.kind, CLOSES["error"])
    fits = exc.reason and len(exc.reason.encode()) <= 123
    return replace(close, reason=exc.reason) if fits else close


class OmniUpstream:
    """Omnigent's attach as a ``TerminalUpstream``, its own close codes. In ``control`` (#350)
    input goes to Omnigent as binary frames; nothing else is ever sent (no resize)."""

    def __init__(self, conn: Any, mode: TerminalMode = "view") -> None:
        self._conn = conn
        self.mode = mode

    @property
    def close_code(self) -> int | None:
        return getattr(self._conn, "close_code", None)

    def __aiter__(self) -> AsyncIterator[bytes | str]:
        return self._conn.__aiter__()

    async def send_input(self, data: bytes) -> None:
        if self.mode != "control":
            raise TerminalRefusedError("view_only", "This terminal is view-only.")
        await self._conn.send(bytes(data))

    async def close(self) -> None:
        await self._conn.close()


class OmniAttachBackend:
    """``TerminalBackend`` ``omni_attach`` (#348, the default): Omnigent's own attach for the
    run's session, on the owner's secure-code credential (``OmniSessions``): read-only to view,
    writable for Take control (#350).

    A refusal is ``TerminalRefusedError`` with the relay's kind; ``unknown`` (an attach answered
    404) means only the worker's state can say why (no terminal yet, or no worker any more)."""

    source: TerminalSource = "omni_attach"

    def __init__(self, sessions: Any) -> None:
        self._sessions = sessions

    async def open(self, target: TerminalTarget, mode: TerminalMode) -> OmniUpstream:
        if mode not in ("view", "control"):
            raise TerminalRefusedError("view_only", "This terminal is view-only.")
        if target.host_id is None or target.session_id is None:
            raise TerminalRefusedError("no_terminal", CLOSES["no_terminal"].reason)
        try:
            conn = await self._sessions.attach_terminal(
                target.host_id, target.session_id, writable=mode == "control")
        except omni.OmniCallError as exc:
            close = call_close(exc)
            if close is None:
                raise TerminalRefusedError("unknown", "") from None
            raise TerminalRefusedError(close.kind, close.reason) from None
        return OmniUpstream(conn, mode)


def upstream_close(code: int | None) -> Close | None:
    """What Omnigent closing the attach says, or None when the worker's state must be read.
    Live (#348 research): 4404 "terminal session ended" when Claude exits, 1000 when the
    runner dies (a relaunch may follow)."""
    if code == 4404:
        return CLOSES["exited"]
    if code in {4401, 4403}:
        return CLOSES["signed_out"]
    return None if code in _DIAGNOSED_CLOSES else CLOSES["error"]


class TerminalSlots:
    """At most ``VIEWERS_PER_RUN`` viewers of one run and ``STREAMS_MAX`` relays in the app."""

    def __init__(self) -> None:
        self._viewers: dict[str, int] = {}

    def take(self, run_id: str) -> Close | None:
        """None when a slot is taken for ``run_id``; else why not (``busy``)."""
        if self._viewers.get(run_id, 0) >= VIEWERS_PER_RUN:
            return CLOSES["busy"]
        if sum(self._viewers.values()) >= STREAMS_MAX:
            return APP_BUSY
        self._viewers[run_id] = self._viewers.get(run_id, 0) + 1
        return None

    def give(self, run_id: str) -> None:
        left = self._viewers.get(run_id, 0) - 1
        if left > 0:
            self._viewers[run_id] = left
        else:
            self._viewers.pop(run_id, None)


def iso(epoch: float) -> str:
    return datetime.fromtimestamp(epoch, UTC).isoformat()


def frame(event: str, data: dict[str, Any]) -> str:
    return json.dumps({"event": event, "data": data}, ensure_ascii=True)


_SWAPPED = object()  # a pane reader whose upstream was swapped out (Take control, #350)


class TerminalRelay:
    """One viewer's relay: Omnigent's attach to the browser, until one side ends it.

    ``first`` is the first frame to send (``terminal_open``), queued like the rest so a browser
    that never reads cannot hold the relay; ``recheck`` reads the run, its attempt and the
    sign-in again (a ``Close`` ends the relay); ``diagnose`` reads the worker's state when
    Omnigent ends the attach without saying why.

    ``control`` (#350, ``codaf.terminal.control.ControlSession``) takes the browser's frames
    (``text`` for JSON control frames, ``data`` for binary input; without it both are dropped),
    runs alongside (``run``: its ``Close`` ends the relay) and may ``swap`` the pane for another
    (view to control and back): the new pane is read at once, after the frame that says so,
    and nothing more of the old one reaches the browser.

    Python 3.11's ``asyncio.wait_for`` drops a cancel that arrives just as the awaited call
    finishes (#375). Our own code in these tasks uses ``asyncio.timeout`` instead. Libraries
    still use ``wait_for`` (``psycopg_pool``, waiting for a free connection), so ``run`` cancels
    a task again when it has not ended.
    """

    def __init__(
        self, browser: Any, upstream: Any, *, first: str, deadline: float,
        recheck: Callable[[], Awaitable[Close | None]],
        diagnose: Callable[[], Awaitable[Close]],
        timing: Timing, clock: Callable[[], float] = time.time, control: Any = None,
    ) -> None:
        self._browser = browser
        self._upstream = upstream
        self._deadline = deadline
        self._recheck = recheck
        self._diagnose = diagnose
        self._timing = timing
        self._clock = clock
        self._queue: deque[bytes | str] = deque()
        self._queued = 0
        self._ready = asyncio.Event()
        self._drained = asyncio.Event()
        self._drained.set()
        self.bytes_sent = 0
        self._control = control
        self._pane: asyncio.Task[Any] | None = None
        self._retired: list[asyncio.Task[Any]] = []
        self._swapped = asyncio.Event()
        self._overflow = asyncio.Event()
        self._put(first)

    @property
    def upstream(self) -> Any:
        """The pane the relay reads now (the caller closes it at the end)."""
        return self._upstream

    async def run(self) -> Close:
        tasks = [
            asyncio.create_task(self._from_browser()),
            asyncio.create_task(self._to_browser()),
            asyncio.create_task(self._watch()),
        ]
        if self._control is not None:
            tasks.append(asyncio.create_task(self._control.run()))
            tasks.append(asyncio.create_task(self._overflowed()))
        self._pane = asyncio.create_task(self._from_omnigent(self._upstream))
        try:
            while True:
                pane = self._pane
                self._swapped.clear()
                swapped = asyncio.create_task(self._swapped.wait())
                done, _ = await asyncio.wait([*tasks, pane, swapped],
                                             return_when=asyncio.FIRST_COMPLETED)
                swapped.cancel()
                first = next((t for t in [*tasks, pane] if t in done), None)
                if first is None or (first is pane and pane is not self._pane):
                    continue  # a swap: read the new pane
                if first.exception() is not None:
                    return CLOSES["error"]
                if first.result() is not _SWAPPED:
                    return first.result()  # type: ignore[no-any-return]
        finally:  # the caller closes Omnigent's side once it has told the browser
            await self._stop(tasks)

    async def _stop(self, tasks: list[asyncio.Task[Any]]) -> None:
        """End every task of the relay, or give up on it: one cancel can be lost in a library's
        own wait. A task gets ``STOP_GRACE_SECONDS`` to clean up before it is cancelled again."""
        for _ in range(STOP_TRIES):
            # Read again each time: a task that lost its cancel may still have swapped the pane
            mine = {*tasks, *self._retired, *([self._pane] if self._pane else [])}
            pending = {task for task in mine if not task.done()}
            for task in pending:
                task.cancel()
            if pending:
                try:
                    _, pending = await asyncio.wait(pending, timeout=STOP_GRACE_SECONDS)
                except asyncio.CancelledError:  # the app is stopping: no more grace
                    for task in pending:
                        task.cancel()
                    raise
            for task in mine:
                if task.done() and not task.cancelled():
                    task.exception()  # read, or asyncio logs it
            if not pending:
                return
        logger.error(
            "Run terminal: %d task%s did not stop and %s left behind (%s)", len(pending),
            "" if len(pending) == 1 else "s", "was" if len(pending) == 1 else "were",
            ", ".join(sorted(getattr(t.get_coro(), "__qualname__", "?") for t in pending)))

    def swap(self, upstream: Any, first: str) -> Any:
        """Read ``upstream`` from now on, after ``first`` (``terminal_control``); the old one,
        which the caller closes, is returned."""
        old, self._upstream = self._upstream, upstream
        self._put(first)
        if self._pane is not None:
            self._retired.append(self._pane)
        self._pane = asyncio.create_task(self._from_omnigent(upstream))
        self._swapped.set()
        return old

    def push_text(self, text: str) -> None:
        """A control frame for the browser (``terminal_state``, ``terminal_control``), in order
        with the pane. A browser that sends but never reads cannot grow the queue past
        ``QUEUE_MAX`` this way either: the relay closes (``lagging``)."""
        if self._queued >= QUEUE_MAX:
            self._overflow.set()
            return
        self._put(text)

    async def _overflowed(self) -> Close:
        await self._overflow.wait()
        return CLOSES["lagging"]

    def _put(self, item: bytes | str) -> None:
        self._queue.append(item)
        self._queued += len(item)
        self._drained.clear()
        self._ready.set()

    async def _from_omnigent(self, upstream: Any) -> Any:
        """One pane's bytes, until it ends (a ``Close``) or is swapped out (``_SWAPPED``)."""
        try:
            async for message in upstream:
                if upstream is not self._upstream:
                    return _SWAPPED
                if not isinstance(message, bytes):
                    continue  # Omnigent's own control frames stay with Omnigent
                for start in range(0, len(message), FRAME_MAX):
                    if self._queued >= QUEUE_MAX:
                        try:
                            async with asyncio.timeout(self._timing.lag_seconds):
                                await self._drained.wait()
                        except TimeoutError:
                            return _SWAPPED if upstream is not self._upstream else (
                                CLOSES["lagging"])
                    if upstream is not self._upstream:
                        return _SWAPPED
                    self._put(message[start:start + FRAME_MAX])
            code = getattr(upstream, "close_code", None)
        except ConnectionClosed as exc:
            code = exc.rcvd.code if exc.rcvd is not None else None
        if upstream is not self._upstream or (
            self._control is not None and await self._control.upstream_ended(upstream)
        ):
            return _SWAPPED
        why = upstream_close(code) or await self._diagnose()
        with contextlib.suppress(TimeoutError):  # the pane's last bytes before it ended
            async with asyncio.timeout(2.0):
                await self._drained.wait()
        return why

    async def _to_browser(self) -> Close:
        while True:
            await self._ready.wait()
            while self._queue:
                item = self._queue[0]
                try:
                    if isinstance(item, bytes):
                        await self._browser.send_bytes(item)
                        self.bytes_sent += len(item)
                    else:
                        await self._browser.send_text(item)
                except (OSError, RuntimeError, WebSocketDisconnect):  # it left mid-send
                    return CLOSES["closed"]
                self._queue.popleft()
                self._queued -= len(item)
            self._ready.clear()
            self._drained.set()

    async def _from_browser(self) -> Close:
        while True:
            message = await self._browser.receive()
            if message["type"] == "websocket.disconnect":
                return CLOSES["closed"]
            data, text = message.get("bytes"), message.get("text")
            size = len(data) if data is not None else (
                len(text.encode("utf-8", errors="replace")) if text is not None else 0)
            if size > FRAME_MAX:
                return CLOSES["too_big"]
            # Without Take control (#350) both are dropped here: nothing reaches the pane. With
            # it, the control session decides (input only ever in control)
            if self._control is not None and text is not None:
                await self._control.text(text)
            elif self._control is not None and data is not None:
                await self._control.data(data)

    async def _watch(self) -> Close:
        now = self._clock()
        next_ping = now + self._timing.ping_seconds
        next_check = now + self._timing.recheck_seconds
        while True:
            now = self._clock()
            if now >= self._deadline:
                return CLOSES["expired"]
            if now >= next_ping:
                self._put(frame("terminal_ping", {"at": iso(now)}))
                next_ping = now + self._timing.ping_seconds
            if now >= next_check:
                try:  # a slow read never holds back the exp close or the pings for long
                    async with asyncio.timeout(self._timing.recheck_seconds):
                        why = await self._recheck()
                except TimeoutError:
                    why = None  # read again at the next one
                if why is not None:
                    return why
                next_check = self._clock() + self._timing.recheck_seconds
                continue
            await asyncio.sleep(max(0.0, min(next_ping, next_check, self._deadline) - now))
