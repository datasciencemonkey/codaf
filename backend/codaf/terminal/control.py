"""Take control (#350; ``docs/superpowers/specs/2026-12-23-open-terminal-design.md``, PR3): the
owner types into the run's worker pane from a terminal socket that is already watching it.

* **The ticket.** ``POST /api/runs/{run_id}/terminal/control`` (owner + JWKS + Origin + CSRF, the
  middleware's) mints a ticket for one open socket (``ControlBoard.mint``): random, single-use,
  ``TICKET_SECONDS`` long, bound to the owner, the run and that socket's id, and kept only as its
  sha256 in this process. The browser sends it on that socket in a JSON text frame, never in a
  URL.
* **One writer.** A run has at most one writer lease (``ControlBoard.claim``). A second tab is
  refused while the first holds it; it is handed back explicitly, when its socket closes, or
  after ``Timing.control_idle_seconds`` without input.
* **The paths.** Omni: Omnigent's writable attach for the session the app recorded (it types
  with ``send-keys -H``; the session's tmux binds no prefix). Direct (#351): the bridge's
  ``control`` mode, only while the app's records show no other run in the Sandbox
  (``holds_other_runs``, read fresh at the grant and at every re-check; control drops to view
  when another run joins, or when the bridge's own check ends it).
* **Input** goes through ``InputGate``: the browser's answers to terminal queries are dropped
  (tmux answers them itself), Ctrl-C waits for a confirm frame, a ``!`` line is flagged for the
  warning (owner decision 2: allowed, unguarded), and while the worker is mid-turn (Omni's
  reading) what the owner types is held and sent once the turn has ended, so Omnigent's own
  delivery, which clears Claude's composer first, cannot wipe a half-typed draft. A lone Esc
  goes through at once: it is the interrupt.
* **Audit.** Grants, hand-backs and refusals are ``codaf.events`` rows on the run (source
  ``human``) and ``emit_security_audit`` records, with counts only: never a keystroke.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import re
import secrets
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from typing import Any

from codaf.observability import emit_security_audit
from codaf.terminal.backends import TerminalRefusedError, TerminalTarget
from codaf.terminal.run_relay import CLOSES, Close, Timing, frame, refused_close

logger = logging.getLogger(__name__)

TICKET_SECONDS = 30.0
TICKETS_MAX = 16  # outstanding tickets in the app; the oldest goes first
HELD_MAX = 64 * 1024
PREVIEW_CHARS = 500
REFUSALS_RECORDED = 5  # per socket: a flood of bad tickets cannot fill the run's timeline
REFUSALS_MAX = 20  # per socket: past it the socket ends (nor the security log)
TURN_READ_SECONDS = 5.0
HELD_ENTER_SECONDS = 0.5  # between held text and the Enter after it
CTRL_C = b"\x03"
ESC = b"\x1b"
PASTE_START, PASTE_END = b"\x1b[200~", b"\x1b[201~"
_BUSY = frozenset({"launching", "running", "waiting"})
# The answers a terminal sends to a program's queries (cursor position, device attributes, mode
# and status reports, window size, OSC colours, DCS replies). tmux, the pane's real terminal,
# answers the program itself; the browser's own answers would be typed into Claude's composer.
_REPLY = re.compile(
    rb"(?:\x1b\[\d+;\d+R|\x1b\[[?>=][\d;]*c|\x1b\[\??\d+;\d+\$y|\x1b\[\d+n|\x1b\[\?\d+u"
    rb"|\x1b\[\d+(?:;\d+){1,2}t|\x1b\][\d;]*[^\x07\x1b]*(?:\x07|\x1b\\)|\x1bP[^\x1b]*\x1b\\)+"
)
_KEYS = re.compile(rb"\x1b(?:\[[0-9;?]*[ -/]*[@-~]|O.|.)?")

ELSEWHERE = ("Another tab has control of this worker's terminal. Hand back there first, or it"
             " drops to view after 5 minutes without typing.")
DIRECT_SHARED = ("Other runs are active in this Sandbox, so without Omni the terminal is"
                 " view-only here. Sign in with secure code to take control.")
DIRECT_NOW_SHARED = ("Another run is active in this Sandbox now, so the direct terminal is back"
                     " to view-only. Sign in with secure code to take control.")
IN_CONTROL = "This tab already has control."
NOTICE = "Other runs' workers in this Sandbox could see this screen. Don't type secrets."
BANG = "Commands you type here aren't checked by guardrails."
CONFIRM = "Ctrl-C interrupts the worker, and a second one exits Claude. Send it?"
CONFIRM_TIMED_OUT = "Ctrl-C wasn't confirmed in time, so it wasn't sent."
BAD_TICKET = "That Take control ticket was used, expired or is for another tab. Try again."
NOT_RECORDED = "PartyFact couldn't record the grant on the run, so control wasn't given."
IDLE = "Nothing was typed for a while, so control went back to view. Take control to type again."
HELD = ("The worker is mid-turn: what you type is held and sent when the turn ends. Esc"
        " interrupts now.")
HELD_FULL = "Held input is full (64 KiB). Wait for the turn to end, or discard it."
HELD_SENT = "Sent what you typed while the worker was mid-turn."
NO_SOCKET = "That terminal isn't open any more. Open it again."
CONTROLLED = ("A tab has control of this worker's terminal. Hand back there first, or it drops"
              " to view after 5 minutes without typing.")
TOO_MANY = replace(CLOSES["error"], reason="Too many refused Take control tickets. Open the"
                   " terminal again.")
_SOURCES = {"omni_attach": "Omni", "sandbox_bridge": "the direct path"}


def turn_of(snapshot: dict[str, Any]) -> str:
    """The worker's turn from Omnigent's session snapshot: ``busy`` mid-turn, ``asking`` while it
    waits on a question or permission (the owner may answer, so input goes through), ``idle``."""
    status = str(snapshot.get("status") or "")
    if snapshot.get("blocked_on"):
        return "asking"
    if status in _BUSY:
        return "busy"
    return "idle" if status == "idle" else "unknown"


# --- tickets and the writer lease ---------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Ticket:
    owner: str
    run_id: str
    socket_id: str
    expires_at: float


class ControlBoard:
    """The app's open terminal sockets, each run's writer and the outstanding tickets (one
    instance holds them all, as it holds the relays)."""

    def __init__(self, clock: Callable[[], float] = time.time) -> None:
        self._clock = clock
        self._sockets: dict[str, ControlSession] = {}
        self._writers: dict[str, str] = {}
        self._tickets: dict[str, _Ticket] = {}

    def join(self, session: ControlSession) -> None:
        self._sockets[session.socket_id] = session

    def leave(self, session: ControlSession) -> None:
        self._sockets.pop(session.socket_id, None)
        self.release(session.run_id, session.socket_id)

    def session(self, socket_id: str) -> ControlSession | None:
        return self._sockets.get(socket_id)

    def peers(self, session: ControlSession) -> list[ControlSession]:
        return [s for s in self._sockets.values()
                if s.run_id == session.run_id and s is not session]

    def writer(self, run_id: str) -> str | None:
        return self._writers.get(run_id)

    def claim(self, run_id: str, socket_id: str) -> bool:
        if self._writers.get(run_id, socket_id) != socket_id:
            return False
        self._writers[run_id] = socket_id
        return True

    def release(self, run_id: str, socket_id: str) -> bool:
        if self._writers.get(run_id) != socket_id:
            return False
        del self._writers[run_id]
        return True

    def mint(self, owner: str, run_id: str, socket_id: str) -> tuple[str, float]:
        now = self._clock()
        self._tickets = {k: t for k, t in self._tickets.items() if t.expires_at > now}
        while len(self._tickets) >= TICKETS_MAX:
            self._tickets.pop(next(iter(self._tickets)))
        ticket = secrets.token_urlsafe(32)
        expires_at = now + TICKET_SECONDS
        self._tickets[_digest(ticket)] = _Ticket(owner, run_id, socket_id, expires_at)
        return ticket, expires_at

    def redeem(self, ticket: Any, *, owner: str, run_id: str, socket_id: str) -> bool:
        """True once, for the owner, run and socket it was minted for, before it expires."""
        if not isinstance(ticket, str) or not 16 <= len(ticket) <= 128:
            return False
        found = self._tickets.pop(_digest(ticket), None)
        return found is not None and found.expires_at > self._clock() and (
            found.owner, found.run_id, found.socket_id) == (owner, run_id, socket_id)


def _interrupt_at(data: bytes) -> int:
    """Where the first Ctrl-C outside a bracketed paste is (a ^C inside one is text, and
    cutting the paste there would leave it unterminated); -1 when there is none."""
    pos = 0
    while (at := data.find(CTRL_C, pos)) >= 0:
        start = data.rfind(PASTE_START, 0, at)
        end = data.find(PASTE_END, start) if start >= 0 else -1
        if start < 0 or 0 <= end < at:
            return at
        if end < 0:
            return -1
        pos = end
    return -1


def _digest(ticket: str) -> str:
    return hashlib.sha256(ticket.encode("utf-8", errors="replace")).hexdigest()


# --- what the owner types -----------------------------------------------------------------


@dataclass(slots=True)
class Fed:
    """What one input frame did."""

    send: bytes = b""  # to the pane now
    typed: bool = False  # the owner's own input (it renews the lease)
    held: bool = False  # held for the turn's end (or refused: full)
    full: bool = False
    confirm: bool = False  # a Ctrl-C now waits for the owner's OK
    bang: bool = False  # a line starting with "!" (Claude Code's bash mode, outside pf-guard)


class InputGate:
    """The owner's input in control: one per grant. Counts, never content, leave it."""

    def __init__(self, *, confirm_seconds: float, clock: Callable[[], float] = time.time) -> None:
        self._confirm_seconds = confirm_seconds
        self._clock = clock
        self.held = bytearray()
        self.pending_since: float | None = None
        self._line = 0  # characters in the composer's line, roughly (for the "!" flag)
        self.frames = self.bytes = self.bang_lines = self.interrupts = self.held_sends = 0
        self.sending = False  # the held input is being sent: what is typed now waits behind it

    def feed(self, data: bytes, *, busy: bool) -> Fed:
        if _REPLY.fullmatch(data):
            return Fed()  # the browser answering a query tmux already answered
        fed = Fed(typed=True)
        self.frames += 1
        self.bytes += len(data)
        # The Ctrl-C guard: it waits for a confirm, and what follows it is dropped
        cut = _interrupt_at(data)
        if cut >= 0:
            data = data[:cut]
            fed.confirm = self.pending_since is None
            self.pending_since = self.pending_since or self._clock()
        if not data:
            return fed
        fed.bang = self._scan(data)
        self.bang_lines += fed.bang
        if data != ESC and (busy or self.held or self.sending):  # held keeps its order
            fed.held = True
            fed.full = len(self.held) + len(data) > HELD_MAX
            if not fed.full:
                self.held += data
        else:
            fed.send = data
        return fed

    def _scan(self, data: bytes) -> bool:
        if data.startswith(ESC) and not data.startswith(PASTE_START):
            return False  # a key (arrows, Home, ...), not text
        bang = False
        for byte in data.replace(PASTE_START, b"").replace(PASTE_END, b""):
            bang = bang or (byte == 0x21 and self._line == 0)
            if byte in (0x0A, 0x0D, 0x15):
                self._line = 0
            elif byte in (0x08, 0x7F):
                self._line = max(0, self._line - 1)
            elif byte >= 0x20:
                self._line += 1
        return bang

    def confirm(self) -> bool:
        """The owner's OK: True when a Ctrl-C was waiting and is still in time."""
        since, self.pending_since = self.pending_since, None
        if since is None or self._clock() - since > self._confirm_seconds:
            return False
        self.interrupts += 1
        self._line = 0
        return True

    def cancel(self) -> bool:
        was, self.pending_since = self.pending_since is not None, None
        return was

    def expired(self) -> bool:
        return (self.pending_since is not None
                and self._clock() - self.pending_since > self._confirm_seconds)

    def next_part(self) -> tuple[bytes, bool]:
        """The held input up to its first Enter (``\r``, not an ESC ``\r``: Alt+Enter is a
        newline), taken out; and whether that Enter ends it."""
        data = bytes(self.held)
        at = next((i for i, b in enumerate(data) if b == 0x0D and (i == 0 or data[i - 1] != 0x1B)),
                  -1)
        part = data if at < 0 else data[:at]
        del self.held[:len(part) + (at >= 0)]
        return part, at >= 0

    def discard(self) -> int:
        n = len(self.held)
        self.held.clear()
        return n

    def preview(self) -> str | None:
        if not self.held:
            return None
        raw = bytes(self.held).replace(PASTE_START, b"").replace(PASTE_END, b"")
        out: list[str] = []
        for ch in _KEYS.sub(b"", raw).decode("utf-8", errors="replace"):
            if ch in "\b\x7f":
                if out:
                    out.pop()
            elif ch in "\r\n":
                out.append("\n")
            elif ch.isprintable():
                out.append(ch)
        return "".join(out)[-PREVIEW_CHARS:]

    def counts(self) -> dict[str, int]:
        return {"input_frames": self.frames, "input_bytes": self.bytes,
                "bang_lines": self.bang_lines, "interrupts": self.interrupts,
                "held_sends": self.held_sends}


# --- one socket ---------------------------------------------------------------------------


Fresh = Callable[[], Awaitable[tuple[Close | None, bool]]]
Record = Callable[[str, dict[str, Any]], Awaitable[None]]


class ControlSession:
    """One terminal socket's side of Take control: its mode, lease, gate and records.

    ``relay`` (set once it exists) is the socket's ``TerminalRelay``: ``swap`` changes the pane
    it reads, ``push_text`` sends a frame. ``fresh`` reads the run again (a ``Close`` when the
    terminal should not be open, and ``holds_other_runs``); ``turn`` reads the worker's turn
    (Omni only); ``record`` writes one ``codaf.events`` row on the run.
    """

    def __init__(
        self, *, board: ControlBoard, owner: str, target: TerminalTarget, backend: Any,
        source: str, shared: bool, timing: Timing, fresh: Fresh, record: Record,
        turn: Callable[[], Awaitable[str]] | None, clock: Callable[[], float] = time.time,
    ) -> None:
        self.board = board
        self.owner = owner
        self.run_id = target.run_id
        self.socket_id = secrets.token_urlsafe(16)
        self.source = source
        self.shared = shared
        self.mode = "view"
        self.turn = "unknown"
        self.relay: Any = None
        self.gate: InputGate | None = None
        self._target = target
        self._backend = backend
        self._timing = timing
        self._fresh = fresh
        self._record = record
        self._turn = turn
        self._clock = clock
        self._lock = asyncio.Lock()
        self._wake = asyncio.Event()
        self._drop: tuple[str, str | None] | None = None
        self._granted_at = self._last_input = self._next_turn = 0.0
        self._refusals = 0
        self._end: TerminalRefusedError | None = None  # the view could not be opened again
        self._close: Close | None = None  # end the socket
        self._letting_go: set[asyncio.Task[None]] = set()

    # --- state ---------------------------------------------------------------------------

    def can(self) -> tuple[bool, str | None]:
        """Whether a ticket for this socket would be granted now, and why not."""
        if self.mode == "control":
            return False, None
        if self.board.writer(self.run_id) not in (None, self.socket_id):
            return False, ELSEWHERE
        if self.source == "sandbox_bridge" and self.shared:
            return False, DIRECT_SHARED
        return True, None

    def frame(self, reason: str, message: str | None = None) -> str:
        can, blocked = self.can()
        writer = self.board.writer(self.run_id)
        gate = self.gate if self.mode == "control" else None
        return frame("terminal_control", {
            "socket_id": self.socket_id, "mode": self.mode, "can_take_control": can,
            "blocked_reason": blocked,
            "writer": None if writer is None else ("this" if writer == self.socket_id else "other"),
            "idle_drop_seconds": int(self._timing.control_idle_seconds) if gate else None,
            "shared_sandbox": self.shared, "turn": self.turn if gate else "unknown",
            "held_bytes": len(gate.held) if gate else 0,
            "held_preview": gate.preview() if gate else None,
            "pending_confirm": "interrupt" if gate and gate.pending_since is not None else None,
            "reason": reason, "message": message,
        })

    def push(self, reason: str, message: str | None = None) -> None:
        if self.relay is not None:
            self.relay.push_text(self.frame(reason, message))

    def _tell_peers(self, reason: str) -> None:
        for peer in self.board.peers(self):
            peer.push(reason)

    # --- the browser's frames ------------------------------------------------------------

    async def text(self, text: str) -> None:
        """A JSON control frame from the browser; anything else is ignored."""
        try:
            message = json.loads(text)
        except ValueError:
            return
        if not isinstance(message, dict):
            return
        kind, gate = message.get("type"), self.gate if self.mode == "control" else None
        if kind == "take_control":
            await self.take(message.get("ticket"))
        elif kind == "hand_back":
            await self.release("handed_back")
        elif gate is not None and message.get("action") == "interrupt" and kind == "confirm":
            if gate.confirm():
                await self._send(CTRL_C)
                self.push("interrupt_sent")
            else:
                self.push("interrupt_cancelled", CONFIRM_TIMED_OUT)
        elif gate is not None and message.get("action") == "interrupt" and kind == "cancel":
            if gate.cancel():
                self.push("interrupt_cancelled")
        elif gate is not None and kind == "discard_held" and gate.discard():
            self.push("held_dropped")

    async def data(self, data: bytes) -> None:
        """Input from the browser: dropped in view, through the gate in control."""
        gate = self.gate
        if self.mode != "control" or gate is None:
            return
        fed = gate.feed(data, busy=self.turn == "busy")
        if fed.typed:
            self._last_input = self._clock()
        if fed.send:
            await self._send(fed.send)
        if fed.bang:
            self.push("unguarded_command", BANG)
        if fed.held:
            self.push("held", HELD_FULL if fed.full else HELD)
        if fed.confirm:
            self.push("confirm_interrupt", CONFIRM)

    async def _send_held(self, gate: InputGate) -> None:
        """Held input, sent as typed, for as long as this grant lasts (its own task: the
        session's loop keeps its clocks). Each Enter goes on its own, ``HELD_ENTER_SECONDS``
        after the text before it: Claude Code takes a burst of keys as a paste, where an Enter
        is a newline, not a submit (live, #350; Omnigent sends its own Enter apart too). What
        the owner types meanwhile waits behind it."""
        gate.sending = True
        gate.held_sends += 1
        try:
            while gate.held and self.gate is gate and self.mode == "control":
                part, enter = gate.next_part()
                await self._send(part)
                if enter:
                    await asyncio.sleep(HELD_ENTER_SECONDS)
                    if self.gate is not gate or self.mode != "control":
                        return  # handed back meanwhile: nothing more is typed
                    await self._send(b"\r")
            if self.gate is gate:
                self.push("held_sent", HELD_SENT)
        finally:
            gate.sending = False

    async def _send(self, data: bytes) -> None:
        upstream = self.relay.upstream if self.relay is not None else None
        if upstream is None or not data:
            return
        try:
            await upstream.send_input(data)
        except TerminalRefusedError as exc:
            self.push("not_sent", exc.reason[:200])
        except Exception as exc:  # noqa: BLE001 - the pane is going; the relay says why
            logger.info("Run terminal input not sent: %s", type(exc).__name__)

    # --- grant and release ---------------------------------------------------------------

    async def take(self, ticket: Any) -> None:
        async with self._lock:
            if self.mode == "control":
                return
            if not self.board.redeem(ticket, owner=self.owner, run_id=self.run_id,
                                     socket_id=self.socket_id):
                return await self._refuse("ticket", BAD_TICKET)
            why, shared = await self._fresh()
            if why is not None:
                return await self._refuse("run", why.reason)
            if shared != self.shared:
                self.shared = shared
            ok, blocked = self.can()
            if not ok:
                return await self._refuse("not_allowed", blocked or IN_CONTROL)
            if not self.board.claim(self.run_id, self.socket_id):
                return await self._refuse("elsewhere", ELSEWHERE)
            upstream: Any = None
            granted = False
            try:
                upstream = await self._backend.open(
                    replace(self._target, holds_other_runs=shared), "control")
                await self._record("terminal_control_granted", {
                    "text": f"The owner took control of the worker's terminal "
                            f"({_SOURCES.get(self.source, self.source)}).",
                    "socket": self.socket_id, "source": self.source, "shared_sandbox": shared,
                })
                granted = True
            except TerminalRefusedError as exc:
                return await self._refuse("unavailable", exc.reason[:200])
            except Exception as exc:  # noqa: BLE001 - not recorded: no control
                logger.warning("Take control not recorded: %s", type(exc).__name__)
                return await self._refuse("unrecorded", NOT_RECORDED)
            finally:
                if not granted:
                    self.board.release(self.run_id, self.socket_id)
                    if upstream is not None:
                        self._let_go(upstream)
            now = self._clock()
            self.mode, self.turn = "control", "unknown"
            self.gate = InputGate(confirm_seconds=self._timing.confirm_seconds, clock=self._clock)
            self._granted_at = self._last_input = self._next_turn = now
            self._let_go(self.relay.swap(upstream, self.frame(
                "granted", NOTICE if shared else None)))
            self._audit("run_terminal_control_granted", shared_sandbox=shared)
            self._tell_peers("taken_elsewhere")

    async def _refuse(self, kind: str, message: str) -> None:
        self._refusals += 1
        if self._refusals > REFUSALS_MAX:
            self._close = TOO_MANY
            self._wake.set()
            return
        self.push("refused", message)
        self._audit("run_terminal_control_refused", reason=kind)
        if self._refusals > REFUSALS_RECORDED:
            return
        with contextlib.suppress(Exception):
            await self._record("terminal_control_refused", {
                "text": f"Take control was refused: {message}", "reason": kind,
                "socket": self.socket_id, "source": self.source,
            })

    async def release(self, reason: str, message: str | None = None) -> None:
        """Back to view (hand back, idle lease, another run in the Sandbox): the pane is opened
        view-only again; when that fails the socket ends with the refusal's close."""
        async with self._lock:
            if self.mode != "control":
                return
            try:
                view = await self._backend.open(
                    replace(self._target, holds_other_runs=self.shared), "view")
            except TerminalRefusedError as exc:
                view, self._end = None, exc
            held = self.gate.discard() if self.gate is not None else 0
            counts = self._done(reason)
            if held and message is None:
                message = f"{held} held bytes were dropped."
            if view is not None:
                self._let_go(self.relay.swap(view, self.frame(reason, message)))
            else:
                self._wake.set()  # run() ends the socket
            await self._records_release(reason, counts)

    def _done(self, reason: str) -> dict[str, Any]:
        counts = {"reason": reason, "seconds": round(self._clock() - self._granted_at, 1),
                  **(self.gate.counts() if self.gate is not None else {})}
        self.mode, self.turn, self.gate = "view", "unknown", None
        self.board.release(self.run_id, self.socket_id)
        self._audit("run_terminal_control_released", **counts)
        self._tell_peers("released_elsewhere")
        return counts

    async def _records_release(self, reason: str, counts: dict[str, Any]) -> None:
        words = {"handed_back": "handed back", "idle": "no input", "closed": "terminal closed",
                 "shared_sandbox": "another run joined the Sandbox"}.get(reason, reason)
        with contextlib.suppress(Exception):
            await self._record("terminal_control_released", {
                "text": f"The owner's control of the worker's terminal ended ({words}).",
                "socket": self.socket_id, "source": self.source, **counts,
            })

    async def closed(self) -> None:
        """The socket ended: a writer hands back (nothing is opened again)."""
        self.board.leave(self)
        if self.mode == "control":
            await self._records_release("closed", self._done("closed"))
        for task in list(self._letting_go):
            with contextlib.suppress(BaseException):
                await asyncio.wait_for(task, 3.0)

    def _let_go(self, upstream: Any) -> None:
        async def close() -> None:
            with contextlib.suppress(Exception):
                await upstream.close()
        task = asyncio.create_task(close())
        self._letting_go.add(task)
        task.add_done_callback(self._letting_go.discard)

    def _audit(self, event: str, **details: Any) -> None:
        emit_security_audit(event, actor=self.owner, details={
            "run_id": self.run_id, "socket": self.socket_id, "source": self.source, **details})

    # --- what changes while it is open -----------------------------------------------------

    def shared_changed(self, shared: bool) -> None:
        """The 15 s re-check's reading of ``holds_other_runs``."""
        if shared == self.shared:
            return
        self.shared = shared
        if self.mode == "control" and self.source == "sandbox_bridge" and shared:
            self._drop = ("shared_sandbox", DIRECT_NOW_SHARED)
            self._wake.set()
        else:
            self.push("shared_sandbox", NOTICE if shared and self.mode == "control" else None)

    async def upstream_ended(self, upstream: Any) -> bool:
        """The pane the relay reads ended. A direct control bridge that saw another run or
        terminal (``BridgeStream.ended``) goes back to view; True when it did."""
        if self.mode != "control" or getattr(upstream, "ended", None) not in {
            "shared_sandbox", "other_terminal"
        }:
            return False
        await self.release("shared_sandbox", DIRECT_NOW_SHARED)
        return self.relay.upstream is not upstream

    async def run(self) -> Close:
        """The lease, the Ctrl-C confirm's clock and the worker's turn, until the socket ends."""
        tick = max(0.02, min(1.0, self._timing.turn_seconds))
        while True:
            with contextlib.suppress(TimeoutError):
                async with asyncio.timeout(tick):  # not wait_for: see TerminalRelay
                    await self._wake.wait()
            self._wake.clear()
            if self._end is not None:
                return refused_close(self._end)
            if self._close is not None:
                return self._close
            if self._drop is not None:
                (reason, message), self._drop = self._drop, None
                await self.release(reason, message)
                continue
            gate = self.gate
            if self.mode != "control" or gate is None:
                continue
            now = self._clock()
            if now - self._last_input >= self._timing.control_idle_seconds:
                await self.release("idle", IDLE)
                continue
            if gate.expired():
                gate.cancel()
                self.push("interrupt_cancelled", CONFIRM_TIMED_OUT)
            if self._turn is not None and now >= self._next_turn:
                self._next_turn = now + self._timing.turn_seconds
                await self._turned(await self._read_turn())

    async def _read_turn(self) -> str:
        assert self._turn is not None
        try:
            async with asyncio.timeout(TURN_READ_SECONDS):
                return await self._turn()
        except Exception:  # noqa: BLE001 - a failed read is "unknown": input is not held
            return "unknown"

    async def _turned(self, turn: str) -> None:
        was, self.turn = self.turn, turn
        gate = self.gate
        if self.mode != "control" or gate is None:
            return
        if gate.held and not gate.sending and "busy" not in (was, turn):  # ended, read twice
            task = asyncio.create_task(self._send_held(gate))
            self._letting_go.add(task)
            task.add_done_callback(self._letting_go.discard)
        elif turn != was:
            self.push("turn")
