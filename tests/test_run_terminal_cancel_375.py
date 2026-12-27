"""TDD (#375): a terminal socket ends when its tab closes, whatever it was waiting for then.

Python 3.11's ``asyncio.wait_for`` drops a cancel that arrives just as the awaited call finishes.
A relay task that lost its cancel ran on, so the socket never ended and kept its viewer slot and
its control lease. Each test cancels at every step of the event loop around that moment.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable
from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import psycopg
import pytest

from codaf.execution import omni as omni_module
from codaf.terminal import control, run_relay, sandbox_bridge
from codaf.terminal.backends import TerminalTarget
from codaf.terminal.run_relay import CLOSES, QUEUE_MAX, TerminalRelay, Timing
from test_message_worker_314 import HOST_A, SESSION_A
from test_run_terminal_348 import _Browser, _terminal_app, run_a  # noqa: F401 - the fixture
from test_take_control_350 import QUICK, _Omni, _take, omni  # noqa: F401 - the fixture

TARGET = TerminalTarget(run_id="run-a", sandbox_id="sbx-1", host_id=HOST_A, session_id=SESSION_A,
                        holds_other_runs=False)
TIMING = Timing(ping_seconds=30, recheck_seconds=0.1, lag_seconds=30, max_lifetime_seconds=30,
                turn_seconds=1, control_idle_seconds=30)
Waiting = tuple[Any, Callable[[], None]]  # what runs, and what ends its wait


async def test_closing_the_tab_as_a_turn_read_ends_frees_the_slot_and_control(
    run_a: psycopg.AsyncConnection, omni: _Omni,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app = _terminal_app(run_a, omni, timing=QUICK)
    for step in range(16):
        browser = _Browser(app)
        await _take(app, browser)
        left = asyncio.Event()

        async def status(*_: Any, tab: _Browser = browser, at: int = step,
                         done: asyncio.Event = left) -> str:
            for i in range(12):
                if i == at and not done.is_set():
                    tab.leave()
                    done.set()
                await asyncio.sleep(0)
            if not done.is_set():
                tab.leave()
                done.set()
            return "idle"

        monkeypatch.setattr(omni_module.OmniSessions, "session_status", status)
        await asyncio.wait_for(left.wait(), 5)
        await asyncio.wait([browser.task], timeout=2)
        assert browser.task.done(), f"the socket is still open (closed at step {step})"
        assert app.state.run_terminal_control.writer("run-a") is None
        assert app.state.run_terminal_slots._viewers.get("run-a", 0) == 0


def _session(turn: Any = None) -> control.ControlSession:
    session = control.ControlSession(
        board=control.ControlBoard(), owner="owner", target=TARGET, backend=None,
        source="omni_attach", shared=False, timing=TIMING, fresh=None,  # type: ignore[arg-type]
        record=None, turn=turn)  # type: ignore[arg-type]
    session.mode = "control"
    session.gate = control.InputGate(confirm_seconds=5, clock=session._clock)
    session._last_input = session._clock()
    return session


def _relay(recheck: Any = None) -> TerminalRelay:
    return TerminalRelay(None, None, first="", deadline=float("inf"), recheck=recheck,
                         diagnose=None, timing=TIMING)  # type: ignore[arg-type]


def _turn_read(monkeypatch: pytest.MonkeyPatch) -> Waiting:
    answered = asyncio.Event()

    async def turn() -> str:
        await answered.wait()
        return "idle"
    session = _session(turn)
    session._wake.set()  # past the first tick: it reads the turn at once
    return session.run(), answered.set


def _wake(monkeypatch: pytest.MonkeyPatch) -> Waiting:
    session = _session()
    return session.run(), session._wake.set


def _recheck(monkeypatch: pytest.MonkeyPatch) -> Waiting:
    answered = asyncio.Event()

    async def recheck() -> None:
        await answered.wait()
    return _relay(recheck)._watch(), answered.set


def _lagging_browser(monkeypatch: pytest.MonkeyPatch) -> Waiting:
    relay = _relay()
    relay._queued = QUEUE_MAX

    class Pane:
        async def __aiter__(self) -> AsyncIterator[bytes]:
            yield b"output"
            await asyncio.Event().wait()
    relay._upstream = Pane()
    relay._drained.clear()
    return relay._from_omnigent(relay._upstream), relay._drained.set


def _bridge_ready(monkeypatch: pytest.MonkeyPatch) -> Waiting:
    answered = asyncio.Event()

    class Stream:
        def __init__(self, *_: Any, **__: Any) -> None: ...
        async def ready(self) -> None:
            await answered.wait()

        async def close(self) -> None: ...

    async def open_pty(*_: Any, **__: Any) -> None: ...

    monkeypatch.setattr(sandbox_bridge, "BridgeStream", Stream)
    backend = sandbox_bridge.SandboxBridgeBackend("https://ws.example.com", None)
    backend._client = SimpleNamespace(open_pty=open_pty)  # type: ignore[assignment]
    return backend.open(TARGET, "view"), answered.set


@pytest.mark.parametrize("wait", [_turn_read, _wake, _recheck, _lagging_browser, _bridge_ready])
async def test_a_cancel_is_never_lost_as_the_wait_ends(
    wait: Callable[[pytest.MonkeyPatch], Waiting], monkeypatch: pytest.MonkeyPatch,
) -> None:
    lost = []
    for step in range(8):
        running, answer = wait(monkeypatch)
        task = asyncio.create_task(running)
        await asyncio.sleep(0.12 if wait is _recheck else 0.01)  # it is waiting now
        answer()
        for _ in range(step):
            await asyncio.sleep(0)
        if not task.cancel():
            continue  # it had ended by itself
        await asyncio.wait([task], timeout=0.5)
        if not task.cancelled():
            lost.append(step)
            task.cancel()
    assert lost == []


class _Tab:
    """A tab that leaves when told to."""

    def __init__(self) -> None:
        self.left = asyncio.Event()

    async def receive(self) -> dict[str, Any]:
        await self.left.wait()
        return {"type": "websocket.disconnect"}

    async def send_text(self, _text: str) -> None: ...


class _QuietPane:
    async def __aiter__(self) -> AsyncIterator[bytes]:
        await asyncio.Event().wait()
        yield b""


async def _close_during(recheck: Callable[[], Any], within: float = 3) -> bool:
    """Close the tab during a re-check; whether the relay ended in time."""
    tab, asked = _Tab(), asyncio.Event()

    async def ask() -> Any:
        asked.set()
        return await recheck()
    relay = TerminalRelay(tab, _QuietPane(), first="", deadline=float("inf"), recheck=ask,
                          diagnose=None, timing=replace(TIMING, recheck_seconds=0.5))  # type: ignore[arg-type]
    running = asyncio.create_task(relay.run())
    await asyncio.wait_for(asked.wait(), 5)
    tab.left.set()
    await asyncio.wait([running], timeout=within)
    ended = running.done()
    running.cancel()
    await asyncio.wait([running], timeout=within)
    assert not ended or running.result() == CLOSES["closed"]
    return ended


async def test_the_relay_ends_though_a_library_drops_its_cancel(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
) -> None:
    """``psycopg_pool`` waits for a free connection with ``wait_for``: a re-check queued there
    can lose the relay's first cancel, so it is cancelled again."""
    monkeypatch.setattr(run_relay, "STOP_GRACE_SECONDS", 0.05)
    cancels = 0

    async def recheck() -> None:
        nonlocal cancels
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            cancels += 1  # dropped: the re-check returns as if nothing had happened
    assert await _close_during(recheck)
    assert cancels == 1
    assert "left behind" not in caplog.text  # the second cancel ended it


async def test_the_relay_gives_up_on_a_task_that_never_stops_and_says_so_once(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setattr(run_relay, "STOP_GRACE_SECONDS", 0.05)
    release = asyncio.Event()

    async def recheck() -> Any:
        while not release.is_set():
            try:
                await release.wait()
            except asyncio.CancelledError:
                continue
        return CLOSES["gone"]
    try:
        assert await _close_during(recheck)
    finally:
        release.set()
    assert [r.getMessage() for r in caplog.records if r.name == run_relay.__name__] == [
        "Run terminal: 1 task did not stop and was left behind (TerminalRelay._watch)"]


async def test_the_relay_lets_a_cancelled_task_clean_up_before_it_cancels_again() -> None:
    """``BridgeStream.close`` tells the Sandbox goodbye for up to 3 s after a cancel."""
    cleaned = False

    async def recheck() -> None:
        nonlocal cleaned
        try:
            await asyncio.Event().wait()
        finally:
            await asyncio.sleep(0.2)
            cleaned = True
    assert await _close_during(recheck)
    assert cleaned and run_relay.STOP_GRACE_SECONDS > sandbox_bridge.CLOSE_WAIT_SECONDS


async def test_a_slow_recheck_and_a_browser_that_never_reads_still_time_out() -> None:
    """The limits those waits have still hold."""
    reads = 0

    async def recheck() -> Any:
        nonlocal reads
        reads += 1
        if reads == 1:
            await asyncio.Event().wait()
        return CLOSES["gone"]
    assert await asyncio.wait_for(_relay(recheck)._watch(), 5) == CLOSES["gone"]
    assert reads == 2
