"""TDD (#350): Open terminal PR3, Take control (backend), through the real app and real Postgres.

A view socket (``WS /ws/runs/{run_id}/terminal``, #348) becomes the run's one writer only with a
ticket: a CSRF-guarded ``POST /api/runs/{run_id}/terminal/control`` mints it for that socket,
and the browser sends it in a JSON text frame on that socket (never in a URL). Omnigent is a
real local WebSocket server (``_Omni``); the direct path (#351) is a fake bridge.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from collections.abc import AsyncIterator
from typing import Any

import psycopg
import pytest
import pytest_asyncio
from websockets.asyncio.server import ServerConnection, serve

from codaf.api.views import TerminalControlFrame
from codaf.terminal import control
from codaf.terminal.run_relay import Timing
from test_floorplan_views_198 import _json, _post
from test_message_worker_314 import SESSION_A
from test_run_terminal_348 import (
    _activate_in_sbx1,
    _Browser,
    _live_run,
    _Omnigent,
    _Owner,
    _terminal_app,
    run_a,  # noqa: F401 - the fixture
)

ATTACH = (f"/api/2.0/omnigent/v1/sessions/{SESSION_A}/resources/terminals/terminal_claude_main"
          "/attach?read_only=")
QUICK = Timing(ping_seconds=30, recheck_seconds=30, lag_seconds=1, max_lifetime_seconds=60,
               turn_seconds=0.05, control_idle_seconds=30, confirm_seconds=5)


class _Omni(_Omnigent):
    """Omnigent's attach and session status; each attach's path and what it was sent."""

    def __init__(self) -> None:
        super().__init__()
        self.attaches: list[dict[str, Any]] = []

    async def handler(self, conn: ServerConnection) -> None:
        assert conn.request is not None
        attach = {"path": conn.request.path, "received": [], "open": True}
        self.attaches.append(attach)
        try:
            for kind, value in self.script:
                await conn.send(value) if kind != "sleep" else await asyncio.sleep(value)
            with contextlib.suppress(Exception):
                async for message in conn:
                    attach["received"].append(message)
        finally:
            attach["open"] = False

    def typed(self, read_only: str = "false") -> bytes:
        return b"".join(m for a in self.attaches if a["path"] == ATTACH + read_only
                        for m in a["received"] if isinstance(m, bytes))

    def open_paths(self) -> list[str]:
        return [a["path"] for a in self.attaches if a["open"]]


_FAKE_LOG = logging.getLogger("test_take_control_350.omnigent")
_FAKE_LOG.setLevel(logging.WARNING)


@pytest_asyncio.fixture
async def omni() -> AsyncIterator[_Omni]:
    fake = _Omni()
    async with serve(fake.handler, "127.0.0.1", 0, logger=_FAKE_LOG) as srv:
        fake.port = srv.sockets[0].getsockname()[1]  # type: ignore[index]
        yield fake


async def _eventually(ok: Any, timeout: float = 5.0) -> None:
    """For what only Omnigent or the bridge sees (no frame reaches the browser)."""
    async def wait() -> None:
        while not ok():
            await asyncio.sleep(0.02)
    await asyncio.wait_for(wait(), timeout)


def _state(browser: _Browser) -> dict[str, Any]:
    """The newest ``terminal_control`` frame, validated against the contract."""
    frames = browser.frames("terminal_control")
    assert frames, "no terminal_control frame yet"
    return TerminalControlFrame.model_validate(frames[-1]).data.model_dump()


async def _until_state(browser: _Browser, **want: Any) -> dict[str, Any]:
    def ok() -> bool:
        frames = browser.frames("terminal_control")
        return bool(frames) and all(frames[-1]["data"].get(k) == v for k, v in want.items())
    await browser.until(ok)
    return _state(browser)


async def _ticket(app: Any, browser: _Browser, run_id: str = "run-a") -> Any:
    socket_id = (await _until_state(browser))["socket_id"]
    return await _post(app, f"/api/runs/{run_id}/terminal/control", {"socket_id": socket_id})


async def _take(app: Any, browser: _Browser) -> dict[str, Any]:
    resp = await _ticket(app, browser)
    assert resp.status_code == 200, resp.text
    browser.type(text=json.dumps({"type": "take_control", "ticket": resp.json()["ticket"]}))
    return await _until_state(browser, mode="control")


async def test_a_ticket_makes_this_socket_the_writer_on_the_sessions_writable_attach(
    run_a: psycopg.AsyncConnection, omni: _Omni,  # noqa: F811
) -> None:
    """The app-recorded session's ``terminal_claude_main``, read_only=false; the owner's bytes
    go to it literally, and the pane is never resized."""
    app = _terminal_app(run_a, omni, timing=QUICK)
    browser = _Browser(app)
    opened = await _until_state(browser)
    assert (opened["mode"], opened["can_take_control"], opened["writer"]) == ("view", True, None)
    state = await _take(app, browser)
    assert (state["writer"], state["reason"], state["idle_drop_seconds"]) == ("this", "granted",
                                                                             30)
    await _eventually(lambda: omni.open_paths() == [ATTACH + "false"])  # the view let go
    browser.type(bytes=b"echo hi\r")
    browser.type(text=json.dumps({"type": "resize", "cols": 200, "rows": 60}))
    await _eventually(lambda: omni.typed() == b"echo hi\r")
    await asyncio.sleep(0.1)
    assert [m for a in omni.attaches for m in a["received"] if isinstance(m, str)] == []
    browser.leave()


@pytest.mark.parametrize("misuse", ["reused", "other_socket", "other_run", "made_up"])
async def test_a_ticket_is_single_use_and_bound_to_its_owner_run_and_socket(
    run_a: psycopg.AsyncConnection, omni: _Omni, misuse: str,  # noqa: F811
) -> None:
    await _live_run(run_a, "run-b", 8, sandbox_id="sbx-2", host_id="b" * 32,
                    session_id="2191518998662206")
    app = _terminal_app(run_a, omni, timing=QUICK)
    browser, other = _Browser(app), _Browser(app, "run-b" if misuse == "other_run" else "run-a")
    resp = await _ticket(app, browser)
    ticket = resp.json()["ticket"]
    target = browser
    if misuse == "reused":
        browser.type(text=json.dumps({"type": "take_control", "ticket": ticket}))
        await _until_state(browser, mode="control")
        browser.type(text=json.dumps({"type": "hand_back"}))
        await _until_state(browser, mode="view", reason="handed_back")
    elif misuse in {"other_socket", "other_run"}:
        target = other
        await _until_state(other)
    else:
        ticket = "x" * 43
    target.type(text=json.dumps({"type": "take_control", "ticket": ticket}))
    state = await _until_state(target, reason="refused")
    assert state["mode"] == "view" and state["message"]
    assert omni.typed() == b""
    browser.leave()
    other.leave()


async def test_an_expired_ticket_is_refused(
    run_a: psycopg.AsyncConnection, omni: _Omni, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
) -> None:
    monkeypatch.setattr(control, "TICKET_SECONDS", 0.05)
    app = _terminal_app(run_a, omni, timing=QUICK)
    browser = _Browser(app)
    resp = await _ticket(app, browser)
    assert control.TICKET_SECONDS < 1
    await asyncio.sleep(0.2)
    browser.type(text=json.dumps({"type": "take_control", "ticket": resp.json()["ticket"]}))
    assert (await _until_state(browser, reason="refused"))["mode"] == "view"
    browser.leave()


async def test_a_second_writer_is_refused_while_the_first_holds_control(
    run_a: psycopg.AsyncConnection, omni: _Omni,  # noqa: F811
) -> None:
    app = _terminal_app(run_a, omni, timing=QUICK)
    first, second = _Browser(app), _Browser(app)
    await _until_state(second)
    await _take(app, first)
    seen = await _until_state(second, writer="other")
    assert (seen["can_take_control"], seen["reason"]) == (False, "taken_elsewhere")
    resp = await _ticket(app, second)
    assert resp.status_code == 409 and "another tab" in resp.json()["detail"].lower()
    first.leave()
    await first.task  # closing the writer hands back: the other tab may take control now
    assert (await _until_state(second, writer=None))["can_take_control"] is True
    await _take(app, second)
    second.leave()


async def test_hand_back_returns_the_socket_to_view_and_its_input_is_dropped_again(
    run_a: psycopg.AsyncConnection, omni: _Omni,  # noqa: F811
) -> None:
    app = _terminal_app(run_a, omni, timing=QUICK)
    browser = _Browser(app)
    await _take(app, browser)
    browser.type(text=json.dumps({"type": "hand_back"}))
    state = await _until_state(browser, mode="view")
    assert (state["reason"], state["writer"], state["can_take_control"]) == (
        "handed_back", None, True)
    await _eventually(lambda: omni.open_paths() == [ATTACH + "true"])
    browser.type(bytes=b"after\r")
    await asyncio.sleep(0.1)
    assert omni.typed() == b"" and omni.typed("true") == b""
    browser.leave()


async def test_control_drops_to_view_after_the_idle_lease_runs_out(
    run_a: psycopg.AsyncConnection, omni: _Omni,  # noqa: F811
) -> None:
    timing = Timing(ping_seconds=30, recheck_seconds=30, lag_seconds=1, max_lifetime_seconds=60,
                    turn_seconds=0.05, control_idle_seconds=0.3, confirm_seconds=5)
    app = _terminal_app(run_a, omni, timing=timing)
    browser = _Browser(app)
    await _take(app, browser)
    assert (await _until_state(browser, mode="view"))["reason"] == "idle"
    browser.leave()


async def test_input_is_held_while_the_worker_is_mid_turn_and_sent_when_the_turn_ends(
    run_a: psycopg.AsyncConnection, omni: _Omni,  # noqa: F811
) -> None:
    """So an Omnigent delivery at the turn's end cannot wipe a half-typed draft; Esc still
    interrupts at once."""
    app = _terminal_app(run_a, omni, timing=QUICK)
    browser = _Browser(app)
    omni.session["status"] = "running"
    await _take(app, browser)
    await _until_state(browser, turn="busy")
    browser.type(bytes=b"next step")
    held = await _until_state(browser, reason="held")
    assert (held["held_bytes"], held["held_preview"]) == (9, "next step")
    browser.type(bytes=b"\x1b")  # Esc: the interrupt goes straight through
    await _eventually(lambda: omni.typed() == b"\x1b")
    browser.type(bytes=b"\r")
    await _until_state(browser, held_bytes=10)
    omni.session["status"] = "idle"
    sent = await _until_state(browser, reason="held_sent")
    assert (sent["held_bytes"], sent["turn"]) == (0, "idle")
    assert omni.typed() == b"\x1bnext step\r"
    [attach] = [a for a in omni.attaches if a["path"] == ATTACH + "false"]
    assert attach["received"][-2:] == [b"next step", b"\r"]  # Enter apart: not in a "paste"
    browser.type(bytes=b"x")  # idle: straight through
    await _eventually(lambda: omni.typed().endswith(b"x"))
    browser.leave()


async def test_hand_back_stops_a_held_send_midway(
    run_a: psycopg.AsyncConnection, omni: _Omni, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
) -> None:
    monkeypatch.setattr(control, "HELD_ENTER_SECONDS", 0.5)
    app = _terminal_app(run_a, omni, timing=QUICK)
    browser = _Browser(app)
    omni.session["status"] = "running"
    await _take(app, browser)
    await _until_state(browser, turn="busy")
    browser.type(bytes=b"one\rtwo\r")
    await _until_state(browser, held_bytes=8)
    omni.session["status"] = "idle"
    await _eventually(lambda: omni.typed() == b"one")
    browser.type(text=json.dumps({"type": "hand_back"}))
    assert (await _until_state(browser, mode="view"))["message"] == "4 held bytes were dropped."
    await asyncio.sleep(0.7)
    assert omni.typed() == b"one"  # nothing more after the hand back
    browser.leave()


async def test_a_flood_of_refused_tickets_ends_the_socket(
    run_a: psycopg.AsyncConnection, omni: _Omni,  # noqa: F811
) -> None:
    browser = _Browser(_terminal_app(run_a, omni, timing=QUICK))
    await _until_state(browser)
    for _ in range(control.REFUSALS_MAX + 1):
        browser.type(text=json.dumps({"type": "take_control", "ticket": "z" * 43}))
    assert (await browser.closed())[0] == 1011
    assert len([f for f in browser.frames("terminal_control")
                if f["data"]["reason"] == "refused"]) == control.REFUSALS_MAX


async def test_control_frames_a_browser_never_reads_cannot_grow_the_queue() -> None:
    from codaf.terminal.run_relay import CLOSES, QUEUE_MAX, TerminalRelay

    class Stuck:  # a browser that never takes a frame, and a quiet pane
        async def send_text(self, text: str) -> None:
            await asyncio.Event().wait()

        async def receive(self) -> dict[str, Any]:
            await asyncio.Event().wait()
            return {}

    class Quiet:
        async def __aiter__(self) -> AsyncIterator[bytes]:
            await asyncio.Event().wait()
            yield b""

    class Session:
        async def run(self) -> None:
            await asyncio.Event().wait()

    async def never() -> Any:
        await asyncio.Event().wait()

    relay = TerminalRelay(Stuck(), Quiet(), first="{}", deadline=1e12, recheck=never,
                          diagnose=never, timing=QUICK, control=Session())
    for _ in range(QUEUE_MAX // 1000 + 2):
        relay.push_text("x" * 1000)
    assert await asyncio.wait_for(relay.run(), 5) == CLOSES["lagging"]


async def test_ctrl_c_asks_before_it_is_sent(
    run_a: psycopg.AsyncConnection, omni: _Omni,  # noqa: F811
) -> None:
    app = _terminal_app(run_a, omni, timing=QUICK)
    browser = _Browser(app)
    await _take(app, browser)
    browser.type(bytes=b"ab\x03")
    asked = await _until_state(browser, pending_confirm="interrupt")
    assert asked["reason"] == "confirm_interrupt" and asked["message"]
    await _eventually(lambda: omni.typed() == b"ab")
    browser.type(text=json.dumps({"type": "cancel", "action": "interrupt"}))
    await _until_state(browser, pending_confirm=None)
    browser.type(bytes=b"\x03")
    await _until_state(browser, pending_confirm="interrupt")
    browser.type(text=json.dumps({"type": "confirm", "action": "interrupt"}))
    await _eventually(lambda: omni.typed() == b"ab\x03")
    paste = b"\x1b[200~x\x03y\x1b[201~"  # in a bracketed paste a ^C is text: sent whole
    browser.type(bytes=paste)
    await _eventually(lambda: omni.typed() == b"ab\x03" + paste)
    browser.type(bytes=paste + b"\x03")  # but not one after the paste ends
    await _until_state(browser, pending_confirm="interrupt")
    await _eventually(lambda: omni.typed() == b"ab\x03" + paste * 2)
    browser.leave()


async def test_a_bang_line_is_sent_and_flagged_for_the_warning(
    run_a: psycopg.AsyncConnection, omni: _Omni,  # noqa: F811
) -> None:
    """Owner decision 2: ``!`` is allowed during Take control, with a one-line warning."""
    app = _terminal_app(run_a, omni, timing=QUICK)
    browser = _Browser(app)
    await _take(app, browser)
    browser.type(bytes=b"echo a!\r")
    browser.type(bytes=b"!")
    flagged = await _until_state(browser, reason="unguarded_command")
    assert "guardrails" in flagged["message"]
    browser.type(bytes=b"ls\r")
    await _eventually(lambda: omni.typed() == b"echo a!\r!ls\r")
    assert len([f for f in browser.frames("terminal_control")
                if f["data"]["reason"] == "unguarded_command"]) == 1
    browser.leave()


async def test_the_browsers_answers_to_terminal_queries_never_reach_the_pane(
    run_a: psycopg.AsyncConnection, omni: _Omni,  # noqa: F811
) -> None:
    """tmux answers the pane's queries itself (Omnigent's ``tmux-replies``): xterm's own
    answers would land in Claude's composer as typed text."""
    app = _terminal_app(run_a, omni, timing=QUICK)
    browser = _Browser(app)
    await _take(app, browser)
    for reply in (b"\x1b[12;40R", b"\x1b[?1;2c", b"\x1b]11;rgb:0000/0000/0000\x1b\\"):
        browser.type(bytes=reply)
    browser.type(bytes=b"\x1b[A")  # a key, not an answer
    await _eventually(lambda: omni.typed() == b"\x1b[A")
    browser.leave()


class _PaneStream:
    """A pane opened by the fake direct path: what it was sent, and how it ends."""

    close_code: int | None = None

    def __init__(self, mode: str) -> None:
        self.mode = mode
        self.typed: list[bytes] = []
        self.stop = asyncio.Event()
        self.ended: str | None = None  # BridgeStream.ended: the bridge's own word

    async def __aiter__(self) -> AsyncIterator[bytes]:
        yield f"{self.mode}-seed".encode()
        await self.stop.wait()

    async def send_input(self, data: bytes) -> None:
        assert self.mode == "control"
        self.typed.append(data)

    async def close(self) -> None:
        self.stop.set()


class _Direct:
    """``SandboxBridgeBackend`` stand-in: the target and mode of every open."""

    source = "sandbox_bridge"

    def __init__(self) -> None:
        self.opened: list[tuple[Any, str]] = []
        self.streams: list[_PaneStream] = []

    def factory(self, credential: Any) -> _Direct:
        return self

    async def open(self, target: Any, mode: str) -> _PaneStream:
        self.opened.append((target, mode))
        self.streams.append(_PaneStream(mode))
        return self.streams[-1]


def _signed_out_app(db: psycopg.AsyncConnection, fake: _Omni, direct: _Direct,
                    timing: Timing = QUICK) -> Any:
    owner = _Owner()
    owner.signed_in = False
    return _terminal_app(db, fake, owner, bridge=direct, timing=timing)  # type: ignore[arg-type]


async def test_the_direct_path_takes_control_only_in_a_sandbox_holding_just_that_run(
    run_a: psycopg.AsyncConnection, omni: _Omni,  # noqa: F811
) -> None:
    direct = _Direct()
    app = _signed_out_app(run_a, omni, direct)
    browser = _Browser(app)
    await _take(app, browser)
    assert [mode for _, mode in direct.opened] == ["view", "control"]
    assert direct.opened[1][0].holds_other_runs is False
    browser.type(bytes=b"typed\r")
    await _eventually(lambda: direct.streams[1].typed == [b"typed\r"])
    browser.leave()

    await run_a.execute("UPDATE codaf.runs SET sandbox_id = 'sbx-1' WHERE run_id = 'run-a'")
    await _activate_in_sbx1(run_a, "run-b")
    shared = _Browser(app)
    state = await _until_state(shared, shared_sandbox=True)
    assert state["can_take_control"] is False and "view-only" in state["blocked_reason"]
    resp = await _ticket(app, shared)
    assert resp.status_code == 409
    shared.leave()


async def _another_run_joins(db: psycopg.AsyncConnection, stream: _PaneStream) -> None:
    await db.execute("UPDATE codaf.runs SET sandbox_id = 'sbx-1' WHERE run_id = 'run-a'")
    await _activate_in_sbx1(db, "run-b")


async def _the_bridge_sees_another_run(db: psycopg.AsyncConnection, stream: _PaneStream) -> None:
    stream.ended = "shared_sandbox"  # the bridge's own 5 s check ended it
    stream.stop.set()


@pytest.mark.parametrize("trigger", [_another_run_joins, _the_bridge_sees_another_run])
async def test_direct_path_control_drops_to_view_when_another_run_joins(
    run_a: psycopg.AsyncConnection, omni: _Omni, trigger: Any,  # noqa: F811
) -> None:
    timing = Timing(ping_seconds=30, recheck_seconds=0.05, lag_seconds=1,
                    max_lifetime_seconds=60, turn_seconds=0.05, control_idle_seconds=30,
                    confirm_seconds=5)
    direct = _Direct()
    app = _signed_out_app(run_a, omni, direct, timing)
    browser = _Browser(app)
    await _take(app, browser)
    await trigger(run_a, direct.streams[1])
    state = await _until_state(browser, mode="view")
    assert state["reason"] == "shared_sandbox" and state["writer"] is None
    assert [mode for _, mode in direct.opened] == ["view", "control", "view"]
    assert browser.close is None  # the socket stays open, watching
    browser.leave()


async def test_direct_path_control_granted_after_a_run_left_still_drops_when_one_joins(
    run_a: psycopg.AsyncConnection, omni: _Omni,  # noqa: F811
) -> None:
    """The grant's own fresh read and the 15 s re-check share one reading of the Sandbox."""
    await run_a.execute("UPDATE codaf.runs SET sandbox_id = 'sbx-1' WHERE run_id = 'run-a'")
    timing = Timing(ping_seconds=30, recheck_seconds=0.3, lag_seconds=1,
                    max_lifetime_seconds=60, turn_seconds=0.05, control_idle_seconds=30,
                    confirm_seconds=5)
    direct = _Direct()
    app = _signed_out_app(run_a, omni, direct, timing)
    browser = _Browser(app)
    ticket = (await _ticket(app, browser)).json()["ticket"]  # minted while it was alone
    await _activate_in_sbx1(run_a, "run-b")
    await _until_state(browser, shared_sandbox=True)  # the re-check read run-b
    await run_a.execute("UPDATE codaf.runs SET state = 'done' WHERE run_id = 'run-b'")
    browser.type(text=json.dumps({"type": "take_control", "ticket": ticket}))
    await _until_state(browser, mode="control")  # the grant's own read: alone again
    await _activate_in_sbx1(run_a, "run-c", issue=9)
    assert (await _until_state(browser, mode="view"))["reason"] == "shared_sandbox"
    browser.leave()


async def test_omni_path_control_in_a_shared_sandbox_carries_the_notice(
    run_a: psycopg.AsyncConnection, omni: _Omni,  # noqa: F811
) -> None:
    """Owner decision 3: allowed, with the notice, on the Omni path."""
    await run_a.execute("UPDATE codaf.runs SET sandbox_id = 'sbx-1' WHERE run_id = 'run-a'")
    await _activate_in_sbx1(run_a, "run-b")
    app = _terminal_app(run_a, omni, timing=QUICK)
    browser = _Browser(app)
    state = await _take(app, browser)
    assert (state["shared_sandbox"], state["message"]) == (True, control.NOTICE)
    await _eventually(lambda: omni.open_paths() == [ATTACH + "false"])
    browser.leave()


async def test_grants_hand_backs_and_refusals_are_recorded_on_the_run_never_keystrokes(
    run_a: psycopg.AsyncConnection, omni: _Omni, caplog: pytest.LogCaptureFixture,  # noqa: F811
) -> None:
    caplog.set_level(logging.INFO)
    app = _terminal_app(run_a, omni, timing=QUICK)
    browser = _Browser(app)
    browser.type(text=json.dumps({"type": "take_control", "ticket": "y" * 43}))
    await _until_state(browser, reason="refused")
    await _take(app, browser)
    browser.type(bytes=b"SECRET-KEYSTROKES\r")
    await _eventually(lambda: omni.typed().endswith(b"\r"))
    browser.type(text=json.dumps({"type": "hand_back"}))
    await _until_state(browser, mode="view")
    browser.leave()
    await browser.task

    cur = await run_a.execute(
        "SELECT source, type, data FROM codaf.events WHERE run_id = 'run-a' ORDER BY event_id")
    rows = await cur.fetchall()
    assert [(source, kind) for source, kind, _ in rows] == [
        ("human", "terminal_control_refused"), ("human", "terminal_control_granted"),
        ("human", "terminal_control_released")]
    released = rows[2][2]
    assert (released["reason"], released["input_bytes"]) == ("handed_back", 18)
    assert all(data.get("text") for _, _, data in rows)  # the Floor's activity line
    assert "SECRET-KEYSTROKES" not in json.dumps([r[2] for r in rows])
    assert "SECRET-KEYSTROKES" not in caplog.text
    audits = [json.loads(r.getMessage())["audit_event"] for r in caplog.records
              if r.getMessage().startswith('{"actor"')]
    assert [a for a in audits if a.startswith("run_terminal_control")] == [
        "run_terminal_control_refused", "run_terminal_control_granted",
        "run_terminal_control_released"]


async def test_the_run_view_says_whether_take_control_is_allowed_and_why_not(
    run_a: psycopg.AsyncConnection, omni: _Omni,  # noqa: F811
) -> None:
    owner = _Owner()
    app = _terminal_app(run_a, omni, owner, timing=QUICK)

    async def terminal() -> Any:
        return (await _json(app, "/api/floor/runs/run-a"))["terminal"]

    view = await terminal()
    assert (view["can_take_control"], view["control_blocked_reason"]) == (True, None)
    await run_a.execute("UPDATE codaf.runs SET sandbox_id = 'sbx-1' WHERE run_id = 'run-a'")
    await _activate_in_sbx1(run_a, "run-b")
    assert (await terminal())["can_take_control"] is True  # Omni: allowed, with the notice
    owner.signed_in = False
    view = await terminal()
    assert view["can_take_control"] is False and "view-only" in view["control_blocked_reason"]
    owner.signed_in = True
    await run_a.execute("UPDATE codaf.runs SET state = 'done' WHERE run_id = 'run-b'")
    browser = _Browser(app)
    await _take(app, browser)
    view = await terminal()
    assert (view["can_take_control"], view["control_blocked_reason"]) == (False,
                                                                          control.CONTROLLED)
    browser.leave()


async def test_the_ticket_route_answers_404_while_the_run_terminal_is_off(
    run_a: psycopg.AsyncConnection, omni: _Omni,  # noqa: F811
) -> None:
    from dataclasses import replace

    app = _terminal_app(run_a, omni, timing=QUICK)
    app.state.settings = replace(app.state.settings, enable_run_terminal=False)
    resp = await _post(app, "/api/runs/run-a/terminal/control", {"socket_id": "s" * 22})
    assert resp.status_code == 404
