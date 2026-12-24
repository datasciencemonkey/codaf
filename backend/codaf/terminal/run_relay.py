"""Open terminal on runs (#348; ``docs/superpowers/specs/2026-12-23-open-terminal-design.md``):
the in-process relay from a run's worker pane to the owner's browser, view-only.

browser ⇄ ``WS /ws/runs/{run_id}/terminal`` (``api/run_terminal.py``) ⇄ ``TerminalRelay`` ⇄
Omnigent's own attach for the run's session (``OmniSessions.attach_terminal``: ``read_only=true``,
on the owner's secure-code credential, which stays in app memory). The app spawns nothing and puts
nothing in the Sandbox; the target is only ever the session this install recorded for the run's
newest attempt (``codaf.sandbox_attempts``), never one the browser or the Sandbox names.

* Pane bytes go to the browser as binary frames of at most ``FRAME_MAX``. Omnigent's own JSON
  control frames (``tmux-replies``, ``clipboard-write``) are dropped.
* View-only: nothing the browser sends goes to Omnigent (no input, resize or query reply), so the
  viewer never types into or resizes the pane; a browser frame over ``FRAME_MAX`` closes (1009).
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
    """Omnigent's attach as a ``TerminalUpstream``: view-only, its own close codes."""

    mode: TerminalMode = "view"

    def __init__(self, conn: Any) -> None:
        self._conn = conn

    @property
    def close_code(self) -> int | None:
        return getattr(self._conn, "close_code", None)

    def __aiter__(self) -> AsyncIterator[bytes | str]:
        return self._conn.__aiter__()

    async def send_input(self, data: bytes) -> None:
        raise TerminalRefusedError("view_only", "This terminal is view-only.")

    async def close(self) -> None:
        await self._conn.close()


class OmniAttachBackend:
    """``TerminalBackend`` ``omni_attach`` (#348, the default): Omnigent's own attach for the
    run's session, read-only, on the owner's secure-code credential (``OmniSessions``).

    A refusal is ``TerminalRefusedError`` with the relay's kind; ``unknown`` (an attach answered
    404) means only the worker's state can say why (no terminal yet, or no worker any more)."""

    source: TerminalSource = "omni_attach"

    def __init__(self, sessions: Any) -> None:
        self._sessions = sessions

    async def open(self, target: TerminalTarget, mode: TerminalMode) -> OmniUpstream:
        if mode != "view":
            raise TerminalRefusedError("view_only", "Take control isn't available yet.")
        if target.host_id is None or target.session_id is None:
            raise TerminalRefusedError("no_terminal", CLOSES["no_terminal"].reason)
        try:
            conn = await self._sessions.attach_terminal(target.host_id, target.session_id)
        except omni.OmniCallError as exc:
            close = call_close(exc)
            if close is None:
                raise TerminalRefusedError("unknown", "") from None
            raise TerminalRefusedError(close.kind, close.reason) from None
        return OmniUpstream(conn)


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


class TerminalRelay:
    """One viewer's relay: Omnigent's attach to the browser, until one side ends it.

    ``first`` is the first frame to send (``terminal_open``), queued like the rest so a browser
    that never reads cannot hold the relay; ``recheck`` reads the run, its attempt and the
    sign-in again (a ``Close`` ends the relay); ``diagnose`` reads the worker's state when
    Omnigent ends the attach without saying why.
    """

    def __init__(
        self, browser: Any, upstream: Any, *, first: str, deadline: float,
        recheck: Callable[[], Awaitable[Close | None]],
        diagnose: Callable[[], Awaitable[Close]],
        timing: Timing, clock: Callable[[], float] = time.time,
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
        self._put(first)

    async def run(self) -> Close:
        tasks = [
            asyncio.create_task(self._from_omnigent()),
            asyncio.create_task(self._from_browser()),
            asyncio.create_task(self._to_browser()),
            asyncio.create_task(self._watch()),
        ]
        try:
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            first = next(t for t in tasks if t in done)
            return first.result() if first.exception() is None else CLOSES["error"]
        finally:  # the caller closes Omnigent's side once it has told the browser
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    def push_text(self, text: str) -> None:
        """A control frame for the browser (``terminal_state``), in order with the pane."""
        self._put(text)

    def _put(self, item: bytes | str) -> None:
        self._queue.append(item)
        self._queued += len(item)
        self._drained.clear()
        self._ready.set()

    async def _from_omnigent(self) -> Close:
        try:
            async for message in self._upstream:
                if not isinstance(message, bytes):
                    continue  # Omnigent's own control frames stay with Omnigent
                for start in range(0, len(message), FRAME_MAX):
                    if self._queued >= QUEUE_MAX:
                        try:
                            await asyncio.wait_for(self._drained.wait(), self._timing.lag_seconds)
                        except TimeoutError:
                            return CLOSES["lagging"]
                    self._put(message[start:start + FRAME_MAX])
            code = getattr(self._upstream, "close_code", None)
        except ConnectionClosed as exc:
            code = exc.rcvd.code if exc.rcvd is not None else None
        why = upstream_close(code) or await self._diagnose()
        with contextlib.suppress(TimeoutError):  # the pane's last bytes before it ended
            await asyncio.wait_for(self._drained.wait(), 2.0)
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
            data = message.get("bytes")
            if data is None and message.get("text") is not None:
                data = message["text"].encode("utf-8", errors="replace")
            if data is not None and len(data) > FRAME_MAX:
                return CLOSES["too_big"]
            # View-only: dropped here; nothing the browser sends ever reaches Omnigent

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
                    why = await asyncio.wait_for(self._recheck(), self._timing.recheck_seconds)
                except TimeoutError:
                    why = None  # read again at the next one
                if why is not None:
                    return why
                next_check = self._clock() + self._timing.recheck_seconds
                continue
            await asyncio.sleep(max(0.0, min(next_ping, next_check, self._deadline) - now))
