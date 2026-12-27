"""TDD (#348): Open terminal PR1, the view-only relay, through the real app and real Postgres.

``WS /ws/runs/{run_id}/terminal`` relays the run's own worker pane from Omnigent's attach
(``read_only=true``, on the owner's secure-code credential) to the owner's browser. Omnigent is a
real local WebSocket server here (``_Omnigent``); the browser drives the ASGI app in the test's
own loop (``_Browser``), so the app reads the same real Postgres the test writes.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import logging
import time
from collections.abc import AsyncIterator
from types import SimpleNamespace
from typing import Any

import httpx
import psycopg
import pytest
import pytest_asyncio
from websockets.asyncio.server import ServerConnection, serve

from codaf.api.views import (
    TerminalClosedFrame,
    TerminalOpenFrame,
    TerminalPingFrame,
    TerminalStateFrame,
)
from codaf.app import create_main_app
from codaf.config import load_settings
from codaf.execution import omni
from codaf.interfaces.credentials import CredentialUnavailableError
from codaf.interfaces.sandbox import SandboxState
from codaf.protocols import FakeCredentialBroker
from codaf.terminal.run_relay import CLOSES, FRAME_MAX, Timing
from test_floorplan_views_198 import BASE_URL, OWNER, OWNER_SUB, _factory, _json, _run
from test_message_worker_314 import HOST_A, SESSION_A, WSID, _attempt
from test_open_chat_routes_313 import _chat

TOKEN = "owner-secure-code-token"  # noqa: S105 - a stand-in, never a real token
PATH = "/ws/runs/{run_id}/terminal"
ATTACH = (f"/api/2.0/omnigent/v1/sessions/{SESSION_A}/resources/terminals/terminal_claude_main"
          "/attach?read_only=true")
FAST = Timing(ping_seconds=30, recheck_seconds=30, lag_seconds=0.3, max_lifetime_seconds=30)


class _Owner:
    """The secure-code credential, as ``OmniSessions`` uses it."""

    signed_in = True

    async def is_available(self) -> bool:
        return self.signed_in

    async def access_token(self) -> str:
        if not self.signed_in:
            raise CredentialUnavailableError("signed out")
        return TOKEN


class _Omnigent:
    """Omnigent's attach route: records what it is sent, then plays ``script``."""

    def __init__(self) -> None:
        self.requests: list[tuple[str, dict[str, str]]] = []
        self.received: list[Any] = []
        self.script: list[tuple[str, Any]] = [("text", '{"type": "tmux-replies"}'),
                                              ("bytes", b"\x1b[2Jseed")]
        self.status = 200
        self.session: dict[str, Any] = {"status": "idle", "runner_online": True,
                                        "host_online": True, "host_id": HOST_A}
        self.closed = asyncio.Event()
        self.port = 0

    async def handler(self, conn: ServerConnection) -> None:
        assert conn.request is not None
        self.requests.append((conn.request.path, dict(conn.request.headers.raw_items())))
        reader = asyncio.create_task(self._read(conn))
        try:
            for kind, value in self.script:
                if kind == "close":
                    await conn.close(value, "omnigent")
                    return
                if kind == "sleep":
                    await asyncio.sleep(value)
                else:
                    await conn.send(value)
            await reader
        finally:
            reader.cancel()
            self.closed.set()

    async def _read(self, conn: ServerConnection) -> None:
        with contextlib.suppress(Exception):
            async for message in conn:
                self.received.append(message)

    def rest(self, request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=self.session)

    def process_request(self, conn: ServerConnection, request: Any) -> Any:
        if self.status == 200:
            return None
        if self.status != 302:
            self.requests.append((request.path, {}))
            return conn.respond(self.status, "refused\n")
        self.requests.append((request.path, {}))
        response = conn.respond(302, "moved\n")
        response.headers["Location"] = request.path.replace("read_only=true", "read_only=false")
        return response


_FAKE_LOG = logging.getLogger("test_run_terminal_348.omnigent")
_FAKE_LOG.setLevel(logging.WARNING)  # the fake's own handshake logs would hold the token


@pytest_asyncio.fixture
async def omnigent() -> AsyncIterator[_Omnigent]:
    fake = _Omnigent()
    async with serve(fake.handler, "127.0.0.1", 0, process_request=fake.process_request,
                     logger=_FAKE_LOG) as srv:
        fake.port = srv.sockets[0].getsockname()[1]  # type: ignore[index]
        yield fake


def _obo(exp: float) -> str:
    """A JWT-shaped browser token (the middleware verified it; the route reads its ``exp``)."""
    def part(obj: dict[str, Any]) -> str:
        return base64.urlsafe_b64encode(json.dumps(obj).encode()).decode().rstrip("=")
    return f"{part({'alg': 'none'})}.{part({'sub': OWNER_SUB, 'exp': int(exp)})}.sig"


class _BridgeStream:
    """The direct path's open pane (#351's ``BridgeStream`` shape)."""

    mode = "view"
    close_code: int | None = None

    def __init__(self) -> None:
        self.closed = asyncio.Event()

    async def __aiter__(self) -> AsyncIterator[bytes]:
        yield b"bridge-seed"
        await self.closed.wait()

    async def send_input(self, data: bytes) -> None:
        raise AssertionError("view-only: nothing is typed")

    async def close(self) -> None:
        self.closed.set()


class _Bridge:
    """``SandboxBridgeBackend`` for one socket: records what it was asked to open, and on what."""

    source = "sandbox_bridge"

    def __init__(self) -> None:
        self.opened: list[tuple[Any, str, str]] = []
        self._credential: Any = None

    def factory(self, credential: Any) -> _Bridge:
        self._credential = credential
        return self

    async def open(self, target: Any, mode: str) -> _BridgeStream:
        self.opened.append((target, mode, await self._credential.access_token()))
        return _BridgeStream()


def _terminal_app(db: psycopg.AsyncConnection, fake: _Omnigent, owner: _Owner | None = None,
                  *, sandbox: Any = "running", timing: Timing = FAST,
                  bridge: _Bridge | None = None) -> Any:
    settings = load_settings({"CODAF_DEV_MODE": "true", "CODAF_DEVELOPER_MODE": "true",
                              "CODAF_OWNER_USER": OWNER,
                              "CODAF_BUILD_VARIANT": "dev", "CODAF_ENABLE_RUN_TERMINAL": "true"})
    app = create_main_app(settings=settings, broker=FakeCredentialBroker())
    app.state.db_conn = db
    sessions = omni.OmniSessions(f"http://127.0.0.1:{fake.port}", WSID, owner or _Owner(),
                                 transport=httpx.MockTransport(fake.rest))

    async def get(sandbox_id: str) -> Any:
        return None if sandbox is None else SimpleNamespace(state=SandboxState.RUNNING)

    app.state.worker = SimpleNamespace(_target_resolver=SimpleNamespace(
        omni_sessions=sessions, client=SimpleNamespace(get=get)), wake=lambda: None)
    app.state.run_terminal_timing = timing
    app.state.run_terminal_bridge = (bridge or _Bridge()).factory
    return app


class _Browser:
    """The owner's tab: an ASGI WebSocket client in the test's own loop."""

    opened: list[_Browser] = []  # this test's tabs; ``run_a`` closes them

    def __init__(self, app: Any, run_id: str = "run-a", *, token: str | None = None,
                 slow: bool = False) -> None:
        self.inbox: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self.inbox.put_nowait({"type": "websocket.connect"})
        self.sent: list[dict[str, Any]] = []
        self.changed = asyncio.Event()
        self.slow = slow
        headers = {"Origin": BASE_URL, "X-Forwarded-User": OWNER,
                   "X-Forwarded-Access-Token": token or _obo(time.time() + 3600)}
        path = PATH.format(run_id=run_id)
        scope = {"type": "websocket", "asgi": {"version": "3.0"}, "scheme": "ws", "path": path,
                 "raw_path": path.encode(), "query_string": b"",
                 "headers": [(k.lower().encode(), v.encode()) for k, v in headers.items()],
                 "client": ("203.0.113.5", 44444), "server": ("localhost", 8000),
                 "subprotocols": [], "app": app}
        self.task = asyncio.create_task(app(scope, self.inbox.get, self._send))
        self.opened.append(self)

    async def _send(self, message: dict[str, Any]) -> None:
        if self.slow and message["type"] == "websocket.send":
            await asyncio.Event().wait()  # never reads: the relay must not wait on it for long
        self.sent.append(message)
        self.changed.set()

    def type(self, **frame: Any) -> None:
        self.inbox.put_nowait({"type": "websocket.receive", **frame})

    def leave(self, code: int = 1000) -> None:
        self.inbox.put_nowait({"type": "websocket.disconnect", "code": code})

    async def until(self, ok: Any, timeout: float = 5.0) -> None:
        async def wait() -> None:
            while not ok():
                self.changed.clear()
                await self.changed.wait()
        await asyncio.wait_for(wait(), timeout)

    def frames(self, event: str) -> list[dict[str, Any]]:
        texts = [json.loads(m["text"]) for m in self.sent if m.get("text") is not None]
        return [f for f in texts if f.get("event") == event]

    @property
    def pane(self) -> bytes:
        return b"".join(m["bytes"] for m in self.sent if m.get("bytes") is not None)

    @property
    def close(self) -> tuple[int, str] | None:
        closes = [m for m in self.sent if m["type"] == "websocket.close"]
        return (closes[0]["code"], closes[0].get("reason", "")) if closes else None

    async def closed(self, timeout: float = 5.0) -> tuple[int, str]:
        await self.until(lambda: self.close is not None, timeout)
        assert self.close is not None
        return self.close

    def closed_frame(self) -> dict[str, Any]:
        [frame] = self.frames("terminal_closed")
        return TerminalClosedFrame.model_validate(frame).data.model_dump()


async def _live_run(db: psycopg.AsyncConnection, run_id: str = "run-a", issue: int = 7,
                    **attempt: Any) -> None:
    await _run(db, run_id, state="running", issue_number=issue)
    await _attempt(db, run_id, state="launched", **attempt)


@pytest_asyncio.fixture
async def run_a(db_conn: psycopg.AsyncConnection) -> AsyncIterator[psycopg.AsyncConnection]:
    _Browser.opened.clear()
    await _factory(db_conn)
    await _live_run(db_conn)
    yield db_conn
    # Close every tab the test left open. A socket still open when the test's loop goes away ends
    # only when it is garbage collected, and then writes its audit record into a later test
    tabs = [tab for tab in _Browser.opened if not tab.task.done()]
    for tab in tabs:
        tab.leave()
    if tabs:
        _, open_still = await asyncio.wait([tab.task for tab in tabs], timeout=10)
        assert not open_still


async def test_the_terminal_relays_the_runs_own_pane_read_only_on_the_secure_code_token(
    run_a: psycopg.AsyncConnection, omnigent: _Omnigent,
) -> None:
    await _live_run(run_a, "run-b", 8, sandbox_id="sbx-2", host_id="b" * 32,
                    session_id="2191518998662206")
    browser = _Browser(_terminal_app(run_a, omnigent))
    await browser.until(lambda: browser.pane == b"\x1b[2Jseed")

    [(path, headers)] = omnigent.requests
    assert path == ATTACH  # run-a's own session and pane, read-only; never run-b's
    assert (headers["Authorization"], headers["X-Databricks-Org-Id"],
            headers["X-Databricks-Omnigent-Slice-Key"]) == (f"Bearer {TOKEN}", WSID, HOST_A)
    assert browser.sent[0]["type"] == "websocket.accept"
    [opened] = browser.frames("terminal_open")
    view = TerminalOpenFrame.model_validate(opened).data
    assert (view.run_id, view.mode, view.source, view.shared_sandbox) == (
        "run-a", "view", "omni_attach", False)
    # Omnigent's own control frames (tmux-replies) never reach the browser
    texts = [m["text"] for m in browser.sent if m.get("text") is not None]
    assert texts and all(json.loads(t)["event"].startswith("terminal_") for t in texts)
    browser.leave()
    await asyncio.wait_for(omnigent.closed.wait(), 5)


async def test_nothing_the_viewer_sends_reaches_the_pane(
    run_a: psycopg.AsyncConnection, omnigent: _Omnigent,
) -> None:
    browser = _Browser(_terminal_app(run_a, omnigent))
    await browser.until(lambda: browser.pane)
    browser.type(text="echo typed\r")
    browser.type(bytes=b"\x03\x03")
    browser.type(text=json.dumps({"type": "resize", "cols": 200, "rows": 60}))
    await asyncio.sleep(0.2)
    browser.leave()
    await asyncio.wait_for(omnigent.closed.wait(), 5)
    assert omnigent.received == []  # no input, no resize, no query reply


async def test_a_frame_over_64_kib_from_the_browser_closes_the_socket(
    run_a: psycopg.AsyncConnection, omnigent: _Omnigent,
) -> None:
    browser = _Browser(_terminal_app(run_a, omnigent))
    await browser.until(lambda: browser.pane)
    browser.type(text="x" * (FRAME_MAX + 1))
    assert (await browser.closed())[0] == 1009
    assert browser.closed_frame()["kind"] == "too_big"
    assert omnigent.received == []


async def test_large_output_reaches_the_browser_in_frames_of_at_most_64_kib(
    run_a: psycopg.AsyncConnection, omnigent: _Omnigent,
) -> None:
    output = bytes(range(256)) * 800  # 200 KiB in one Omnigent frame
    omnigent.script = [("bytes", output)]
    browser = _Browser(_terminal_app(run_a, omnigent))
    await browser.until(lambda: len(browser.pane) == len(output))
    sizes = [len(m["bytes"]) for m in browser.sent if m.get("bytes") is not None]
    assert browser.pane == output and max(sizes) == FRAME_MAX and len(sizes) == 4


async def test_a_browser_that_falls_behind_is_closed_and_the_relay_never_waits_long(
    run_a: psycopg.AsyncConnection, omnigent: _Omnigent,
) -> None:
    omnigent.script = [("bytes", b"x" * FRAME_MAX)] * 40  # 2.5 MiB the browser never reads
    browser = _Browser(_terminal_app(run_a, omnigent), slow=True)
    # after lag_seconds, not when Omnigent is done; the close code even though the browser
    # never took the terminal_closed frame
    assert (await browser.closed())[0] == 4408
    await asyncio.wait_for(omnigent.closed.wait(), 5)  # the relay let go of Omnigent


async def test_the_socket_pings_every_25_seconds(
    run_a: psycopg.AsyncConnection, omnigent: _Omnigent,
) -> None:
    timing = Timing(ping_seconds=0.05, recheck_seconds=30, lag_seconds=1,
                    max_lifetime_seconds=30)
    browser = _Browser(_terminal_app(run_a, omnigent, timing=timing))
    await browser.until(lambda: len(browser.frames("terminal_ping")) >= 2)
    TerminalPingFrame.model_validate(browser.frames("terminal_ping")[0])
    assert Timing().ping_seconds == 25 and Timing().recheck_seconds == 15
    browser.leave()


async def test_the_socket_closes_at_the_browser_tokens_exp(
    run_a: psycopg.AsyncConnection, omnigent: _Omnigent,
) -> None:
    browser = _Browser(_terminal_app(run_a, omnigent), token=_obo(time.time() + 1))
    await browser.until(lambda: browser.pane)
    [opened] = browser.frames("terminal_open")
    assert abs(time.time() + 1 - _epoch(opened["data"]["closes_at"])) < 1.5
    code, _reason = await browser.closed(timeout=4)
    assert (code, browser.closed_frame()["kind"]) == (4401, "expired")
    await asyncio.wait_for(omnigent.closed.wait(), 5)


def _epoch(iso: str) -> float:
    from datetime import datetime

    return datetime.fromisoformat(iso).timestamp()


async def _sign_out(db: psycopg.AsyncConnection, owner: _Owner) -> None:
    owner.signed_in = False


async def _end_attempt(db: psycopg.AsyncConnection, owner: _Owner) -> None:
    await db.execute("UPDATE codaf.sandbox_attempts SET ended_at = NOW() WHERE run_id = 'run-a'")


async def _new_attempt(db: psycopg.AsyncConnection, owner: _Owner) -> None:
    await db.execute("UPDATE codaf.sandbox_attempts SET omni_session_id = '99' "
                     "WHERE run_id = 'run-a'")


@pytest.mark.parametrize(("change", "code", "kind"), [
    (_sign_out, 4403, "signed_out"), (_end_attempt, 4410, "gone"),
    (_new_attempt, 4425, "starting"),
])
async def test_the_recheck_closes_the_socket_when_what_allowed_it_changes(
    run_a: psycopg.AsyncConnection, omnigent: _Omnigent, change: Any, code: int, kind: str,
) -> None:
    owner = _Owner()
    timing = Timing(ping_seconds=30, recheck_seconds=0.05, lag_seconds=1,
                    max_lifetime_seconds=30)
    browser = _Browser(_terminal_app(run_a, omnigent, owner, timing=timing))
    await browser.until(lambda: browser.pane)
    await change(run_a, owner)
    assert (await browser.closed())[0] == code
    assert browser.closed_frame()["kind"] == kind


async def _not_owners(db: psycopg.AsyncConnection, fake: _Omnigent, owner: _Owner) -> str:
    await db.execute("UPDATE codaf.runs SET launched_by = 'mallory' WHERE run_id = 'run-a'")
    return "run-a"


async def _headless(db: psycopg.AsyncConnection, fake: _Omnigent, owner: _Owner) -> str:
    await db.execute("UPDATE codaf.sandbox_attempts SET omni_host_id = NULL, "
                     "omni_session_id = NULL WHERE run_id = 'run-a'")
    return "run-a"


async def _queued(db: psycopg.AsyncConnection, fake: _Omnigent, owner: _Owner) -> str:
    await _run(db, "run-q", state="queued", issue_number=9)
    return "run-q"


async def _chat_closed(db: psycopg.AsyncConnection, fake: _Omnigent, owner: _Owner) -> str:
    await db.execute("UPDATE codaf.runs SET state = 'in_review' WHERE run_id = 'run-a'")
    await _chat(db, "run-a", state="closed")
    return "run-a"


async def _signed_out(db: psycopg.AsyncConnection, fake: _Omnigent, owner: _Owner) -> str:
    owner.signed_in = False
    return "run-a"


async def _omnigent_refuses(db: psycopg.AsyncConnection, fake: _Omnigent, owner: _Owner) -> str:
    fake.status = 403
    return "run-a"


async def _omnigent_down(db: psycopg.AsyncConnection, fake: _Omnigent, owner: _Owner) -> str:
    fake.status = 502
    return "run-a"


async def _omnigent_redirects(db: psycopg.AsyncConnection, fake: _Omnigent,
                              owner: _Owner) -> str:
    fake.status = 302  # to the same attach with read_only=false: never followed
    return "run-a"


async def _omnigent_answers_otherwise(db: psycopg.AsyncConnection, fake: _Omnigent,
                                      owner: _Owner) -> str:
    fake.status = 422  # not "no terminal yet": the browser must not retry it as "starting"
    return "run-a"


@pytest.mark.parametrize(("setup", "code", "kind"), [
    (_not_owners, 4404, "not_found"), (_headless, 4409, "no_terminal"),
    (_queued, 4425, "starting"), (_chat_closed, 4410, "gone"),
    (_omnigent_redirects, 1011, "error"), (_omnigent_answers_otherwise, 1011, "error"),
])
async def test_refusals_come_after_accept_with_their_close_code(
    run_a: psycopg.AsyncConnection, omnigent: _Omnigent, setup: Any, code: int, kind: str,
) -> None:
    owner = _Owner()
    run_id = await setup(run_a, omnigent, owner)
    browser = _Browser(_terminal_app(run_a, omnigent, owner), run_id)
    closed = await browser.closed()
    assert browser.sent[0]["type"] == "websocket.accept"  # so the browser sees the code
    view = browser.closed_frame()
    assert (closed, view["kind"], view["code"]) == ((code, view["reason"]), kind, code)
    assert view["reason"] and len(view["reason"].encode()) <= 123
    assert len(omnigent.requests) <= 1  # one attach at most: a redirect is not followed


@pytest.mark.parametrize(("setup", "source"), [
    (None, "omni_attach"), (_signed_out, "sandbox_bridge"),
    (_omnigent_refuses, "sandbox_bridge"), (_omnigent_down, "sandbox_bridge"),
])
async def test_the_direct_path_serves_when_omni_cannot(
    run_a: psycopg.AsyncConnection, omnigent: _Omnigent, setup: Any, source: str,
) -> None:
    """Omni's attach first; signed out of secure code, or Omnigent refusing or down: #351's
    direct path, view-only, on this socket's own OBO token, at the same recorded pane."""
    owner, bridge = _Owner(), _Bridge()
    if setup is not None:
        await setup(run_a, omnigent, owner)
    token = _obo(time.time() + 3600)
    browser = _Browser(_terminal_app(run_a, omnigent, owner, bridge=bridge), token=token)
    await browser.until(lambda: browser.pane)
    [opened] = browser.frames("terminal_open")
    assert opened["data"]["source"] == source
    if source == "omni_attach":
        assert (browser.pane, bridge.opened) == (b"\x1b[2Jseed", [])
    else:
        [(target, mode, used)] = bridge.opened
        assert (target.run_id, target.sandbox_id, target.session_id, target.holds_other_runs,
                mode, used) == ("run-a", "sbx-1", SESSION_A, False, "view", token)
        assert browser.pane == b"bridge-seed"
    browser.leave()


async def _activate_in_sbx1(db: psycopg.AsyncConnection, run_id: str, state: str = "running",
                            issue: int = 8) -> None:
    await _run(db, run_id, state=state, issue_number=issue)
    await db.execute("UPDATE codaf.runs SET sandbox_id = 'sbx-1' WHERE run_id = %s", (run_id,))


async def test_the_shared_sandbox_notice_follows_the_runs_active_in_it(
    run_a: psycopg.AsyncConnection, omnigent: _Omnigent,
) -> None:
    """``holds_other_runs`` is the app's own record (``active_run_ids``), read at open and at
    every re-check; a change is a ``terminal_state`` frame."""
    await run_a.execute("UPDATE codaf.runs SET sandbox_id = 'sbx-1' WHERE run_id = 'run-a'")
    await _activate_in_sbx1(run_a, "run-b")
    owner, bridge = _Owner(), _Bridge()
    owner.signed_in = False
    timing = Timing(ping_seconds=30, recheck_seconds=0.05, lag_seconds=1,
                    max_lifetime_seconds=30)
    browser = _Browser(_terminal_app(run_a, omnigent, owner, bridge=bridge, timing=timing))
    await browser.until(lambda: browser.pane)
    assert bridge.opened[0][0].holds_other_runs is True
    assert browser.frames("terminal_open")[0]["data"]["shared_sandbox"] is True
    await run_a.execute("UPDATE codaf.runs SET state = 'done' WHERE run_id = 'run-b'")
    await browser.until(lambda: browser.frames("terminal_state"))
    state = TerminalStateFrame.model_validate(browser.frames("terminal_state")[0]).data
    assert (state.mode, state.source, state.shared_sandbox) == ("view", "sandbox_bridge", False)
    browser.leave()


async def test_a_fourth_viewer_of_a_run_is_refused(
    run_a: psycopg.AsyncConnection, omnigent: _Omnigent,
) -> None:
    app = _terminal_app(run_a, omnigent)
    viewers = [_Browser(app) for _ in range(3)]
    for viewer in viewers:
        await viewer.until(lambda v=viewer: v.pane)
    fourth = _Browser(app)
    assert (await fourth.closed())[0] == 4429
    viewers[0].leave()
    await viewers[0].task
    again = _Browser(app)
    await again.until(lambda: again.pane)


@pytest.mark.parametrize(("upstream_close", "session", "sandbox", "code", "kind"), [
    (4404, {}, "running", 4411, "exited"),  # Omnigent: "terminal session ended" (Claude exited)
    (1000, {"runner_online": False}, "running", 4425, "starting"),  # the runner is relaunching
    (1011, {}, None, 4410, "gone"),  # the Sandbox was deleted
])
async def test_omnigent_ending_the_pane_maps_to_the_workers_state(
    run_a: psycopg.AsyncConnection, omnigent: _Omnigent, upstream_close: int,
    session: dict[str, Any], sandbox: Any, code: int, kind: str,
) -> None:
    omnigent.script = [("bytes", b"seed"), ("sleep", 0.1), ("close", upstream_close)]
    omnigent.session.update(session)
    browser = _Browser(_terminal_app(run_a, omnigent, sandbox=sandbox))
    assert (await browser.closed())[0] == code
    assert browser.pane == b"seed" and browser.closed_frame()["kind"] == kind


async def test_open_close_and_refusal_are_audited_without_a_token(
    run_a: psycopg.AsyncConnection, omnigent: _Omnigent, caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)  # websockets logs every handshake header at DEBUG
    app = _terminal_app(run_a, omnigent)
    browser = _Browser(app)
    await browser.until(lambda: browser.pane)
    browser.leave()
    await browser.task
    refused = _Browser(app, "run-missing")
    await refused.closed()

    audits = [json.loads(r.getMessage()) for r in caplog.records
              if r.getMessage().startswith('{"actor"')]
    events = [(a["audit_event"], a["details"].get("kind")) for a in audits
              if a["audit_event"].startswith("run_terminal")]
    assert events == [("run_terminal_opened", None), ("run_terminal_closed", "closed"),
                      ("run_terminal_refused", "not_found")]
    assert audits[0]["details"]["mode"] == "view" and audits[0]["actor"] == OWNER
    # Watching is not run activity: nothing on the run's timeline (the Floor's "last event")
    cur = await run_a.execute("SELECT count(*) FROM codaf.events WHERE run_id = 'run-a'")
    assert (await cur.fetchone()) == (0,)
    assert TOKEN not in caplog.text and "Bearer" not in caplog.text


async def test_the_run_view_says_whether_the_terminal_can_open(
    run_a: psycopg.AsyncConnection, omnigent: _Omnigent,
) -> None:
    """``RunView.terminal``: the button's state, composed as the route checks it."""
    owner = _Owner()
    app = _terminal_app(run_a, omnigent, owner)

    async def terminal(run_id: str = "run-a") -> Any:
        return (await _json(app, f"/api/floor/runs/{run_id}"))["terminal"]

    assert await terminal() == {"can_open": True, "blocked_reason": None, "path": "omni",
                                "can_take_control": True, "shared_sandbox": False,
                                "sandbox_id": "sbx-1", "control_blocked_reason": None}
    # Another run active in the same Sandbox (the app's records): the notice, on both
    await run_a.execute("UPDATE codaf.runs SET sandbox_id = 'sbx-1' WHERE run_id = 'run-a'")
    await _activate_in_sbx1(run_a, "run-b")
    await run_a.execute(  # a headless worker joined the same (reusable) Sandbox
        "INSERT INTO codaf.sandbox_attempts (sandbox_id, sandbox_name, run_id, attempt_id,"
        " team_id, launched_by, factory_id, state, launched_at, reusable)"
        " VALUES ('sbx-1', 'pf-box', 'run-b', 'a2', 't1', %s, 'f1', 'launched', NOW(), TRUE)",
        (OWNER,))
    assert (await terminal())["shared_sandbox"] is True
    assert (await terminal("run-b"))["shared_sandbox"] is True
    owner.signed_in = False  # Omni's path needs the sign-in; the direct path (#351) does not
    assert {k: v for k, v in (await terminal()).items() if "control" not in k} == {
        "can_open": True, "blocked_reason": None, "path": "direct", "shared_sandbox": True,
        "sandbox_id": "sbx-1"}
    assert (await terminal("run-b"))["blocked_reason"] == CLOSES["no_terminal"].reason  # headless
    off = _terminal_app(run_a, omnigent, owner)
    off.state.settings = load_settings({"CODAF_DEV_MODE": "true", "CODAF_DEVELOPER_MODE": "true",
                                        "CODAF_OWNER_USER": OWNER})
    assert await _json(off, "/api/floor/runs/run-a") is not None
    assert (await _json(off, "/api/floor/runs/run-a"))["terminal"] is None  # flag off: no button


async def test_the_run_views_sandbox_id_is_null_once_the_attempt_ended(
    run_a: psycopg.AsyncConnection, omnigent: _Omnigent,
) -> None:
    """``RunView.terminal.sandbox_id`` (#359, the id ``databricks sandbox ssh`` takes): set while
    the newest attempt is live (the test above), null once it ended."""
    await _end_attempt(run_a, _Owner())
    terminal = (await _json(_terminal_app(run_a, omnigent), "/api/floor/runs/run-a"))["terminal"]
    assert terminal["sandbox_id"] is None
