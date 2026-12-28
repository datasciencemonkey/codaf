"""After a chat turn the app sends its database nothing (#454), and no turn is lost by that.

The real embedded agent runtime on real Postgres, with a fake gateway model. Its two scans run
every 3 seconds; here every 10 ms, so a second holds as many of them as five idle minutes.
"""

from __future__ import annotations

import asyncio
import contextlib
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

import httpx
import httpx2
import psycopg
import pytest
import pytest_asyncio
from databricks_agentkit.runtime.types import Invocation, InvocationStatus
from tests.agentbricks_support import FakeGateway, text
from tests.test_agentbricks_main_agent_182 import _agent, _run, _turn, ab_engine, seeded
from tests.test_database_restarts_446 import counted
from tests.test_validation_file_routes_w7 import (
    BASE_URL,
    OUTBOX,
    PRIVATE,
    ROOT,
    FilesApi,
    Owner,
    files_api,
)

from codaf.agentbricks.agent import AgentBricksMainAgent
from codaf.agentbricks.asgi import asgi_request
from codaf.agentbricks.store import build_runtime_store, conversation_session_id
from codaf.app import create_main_app
from codaf.config import load_settings
from codaf.protocols import FakeCredentialBroker
from codaf.runtime import bootstrap_runtime, make_pool

__all__ = ["ab_engine", "files_api", "seeded"]  # fixtures
SCAN_SECONDS = 0.01
IDLE_SCANS = 5 * 60 / 3
Make = Callable[[Any], AgentBricksMainAgent]


@pytest_asyncio.fixture
async def make(seeded: Any, ab_engine: Any, pg_dsn: str) -> AsyncIterator[Make]:  # noqa: F811
    made: list[AgentBricksMainAgent] = []
    async with make_pool(pg_dsn) as pool:

        def build(gateway: Any) -> AgentBricksMainAgent:
            agent = _agent(pool, ab_engine, gateway)
            executor = agent.server._runtime.executor
            assert executor._scan_seconds == 3.0  # type: ignore[attr-defined]
            executor._scan_seconds = SCAN_SECONDS  # type: ignore[attr-defined]
            made.append(agent)
            return agent

        try:
            yield build
        finally:
            for agent in made:
                await agent.aclose()


async def until(true: Callable[[], Awaitable[bool]]) -> None:
    async with asyncio.timeout(20):
        while not await true():
            await asyncio.sleep(0.02)


async def silent_minutes(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    await asyncio.sleep(0.3)  # the last look, and the summary's own check
    with counted(monkeypatch) as used:
        await asyncio.sleep(IDLE_SCANS * SCAN_SECONDS)
    return used


async def statuses(conn: psycopg.AsyncConnection) -> list[tuple[Any, ...]]:
    cur = await conn.execute(
        "SELECT status, response ->> 'outcome', attempt FROM agentbricks.invocations"
        " ORDER BY session_sequence_number")
    return await cur.fetchall()


async def leave(
    conn: psycopg.AsyncConnection, status: str, *, heartbeat_age: float, session: str = "s",
    number: int = 1,
) -> str:
    """A turn of a process that is gone, last heard of this many seconds ago."""
    invocation_id = str(uuid.uuid4())
    await conn.execute(
        "INSERT INTO agentbricks.invocations (invocation_id, session_id, session_sequence_number,"
        " status, attempt, worker_id, heartbeat_at, request) VALUES (%s, %s, %s, %s, %s, %s,"
        " clock_timestamp() - make_interval(secs => %s), '{\"input\": {\"prompt\": \"x\"}}')",
        (invocation_id, session, number, status, int(status == "ACTIVE"), uuid.uuid4(),
         heartbeat_age))
    return invocation_id


@pytest.mark.parametrize("fails", [False, True], ids=["a turn", "a failed turn"])
async def test_five_idle_minutes_after_a_turn_make_no_statement(
    make: Make, monkeypatch: pytest.MonkeyPatch, fails: bool
) -> None:
    agent = make(FakeGateway([text("ok")], status=429 if fails else 200))
    for _ in range(2):  # the second one finds the runtime quiet
        events = await _run(agent, _turn())
        assert events[-1].payload["outcome"] == ("rate_limited" if fails else "ok")
        assert await silent_minutes(monkeypatch) == []


async def test_a_turn_behind_another_starts_and_then_it_is_quiet(
    make: Make, seeded: psycopg.AsyncConnection, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    inside, go_on = asyncio.Event(), asyncio.Event()
    gateway = FakeGateway([text("ok")])

    async def slow(request: httpx2.Request) -> httpx2.Response:
        inside.set()
        await go_on.wait()
        return gateway(request)

    class Slow:
        transport = httpx2.MockTransport(slow)

    agent = make(Slow())
    first = asyncio.create_task(_run(agent, _turn("first")))
    await inside.wait()
    second = asyncio.create_task(_run(agent, _turn("second")))

    async def waiting() -> bool:
        return [row[0] for row in await statuses(seeded)] == ["ACTIVE", "QUEUED"]

    await until(waiting)
    go_on.set()
    async with asyncio.timeout(20):
        ended = [(await task)[-1].payload["outcome"] for task in (first, second)]
    assert ended == ["ok", "ok"]
    assert await silent_minutes(monkeypatch) == []


async def test_a_turn_left_by_a_crash_is_found_although_it_is_not_stale_at_the_start(
    make: Make, seeded: psycopg.AsyncConnection, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    before = make(FakeGateway([text("ok")]))
    await before.start()  # the tables
    await before.aclose()
    await leave(seeded, "ACTIVE", heartbeat_age=0)
    await leave(seeded, "QUEUED", heartbeat_age=0, number=2)
    agent = make(FakeGateway([text("ok")]))
    agent.server._runtime.executor._stale_seconds = 1.5  # type: ignore[attr-defined]  # for 10
    await agent.start()

    async def both_ended() -> bool:
        return await statuses(seeded) == [
            ("COMPLETED", "interrupted", 2), ("COMPLETED", "interrupted", 2)]

    await asyncio.sleep(0.3)
    assert not await both_ended()
    await until(both_ended)
    assert await silent_minutes(monkeypatch) == []


def test_the_finished_statuses_are_the_ones_the_store_names() -> None:
    """If an update adds one, name it in ``queued_invocation_ids``: the app would never go quiet."""
    finished = {
        s.value for s in InvocationStatus
        if Invocation("i", s, attempt=1, request=None, response=None).is_terminal
    }
    assert finished == {"COMPLETED", "FAILED"}


async def test_a_turn_with_a_status_an_update_adds_keeps_the_looks_going(
    ab_engine: Any, seeded: psycopg.AsyncConnection  # noqa: F811
) -> None:
    store: Any = build_runtime_store(ab_engine)
    await store.initialize()
    await seeded.execute(
        "ALTER TABLE agentbricks.invocations DROP CONSTRAINT invocations_status_check")
    left = await leave(seeded, "PAUSED", heartbeat_age=0)
    for _ in range(2):
        await store.queued_invocation_ids()
        assert store._look.is_set()
    await seeded.execute(
        "UPDATE agentbricks.invocations SET status = 'FAILED' WHERE invocation_id = %s", (left,))
    await store.queued_invocation_ids()
    assert not store._look.is_set()


async def test_an_option_that_an_update_adds_to_accept_is_passed_on(
    ab_engine: Any, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    given: list[Any] = []

    async def accept(self: Any, *args: Any, **more: Any) -> str:
        given.append((args, more))
        return "accepted"

    store: Any = build_runtime_store(ab_engine)
    monkeypatch.setattr(type(store).__mro__[1], "accept", accept)
    store._look.clear()
    assert await store.accept("i", {}, session_id="s", priority=1) == "accepted"
    assert given == [(("i", {}), {"session_id": "s", "priority": 1})] and store._look.is_set()


@pytest.mark.parametrize("found_by", ["the next turn", "reading it"])
async def test_a_turn_another_process_left_after_this_one_went_quiet_is_found(
    make: Make, seeded: psycopg.AsyncConnection, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
    found_by: str,
) -> None:
    agent = make(FakeGateway([text("ok")]))
    conv_id = (await _run(agent, _turn()))[-1].payload["conversation_id"]
    assert await silent_minutes(monkeypatch) == []
    left = await leave(
        seeded, "ACTIVE", heartbeat_age=60,
        session=conversation_session_id("owner-42", conv_id), number=2)
    if found_by == "the next turn":  # which has to wait behind it
        async with asyncio.timeout(20):
            assert (await _run(agent, _turn()))[-1].payload["outcome"] == "ok"
    else:
        async with asgi_request(agent.server, "GET", f"/api/invocations/{left}") as response:
            assert (await response.json())["status"] == "active"

    async def ended() -> bool:
        return (await statuses(seeded))[1] == ("COMPLETED", "interrupted", 2)

    await until(ended)
    assert await silent_minutes(monkeypatch) == []


async def test_a_turn_that_comes_during_the_last_look_is_not_missed(
    ab_engine: Any,  # noqa: F811
) -> None:
    store: Any = build_runtime_store(ab_engine)  # no runtime: only this test looks
    await store.initialize()
    assert await store.queued_invocation_ids() == [] and not store._look.is_set()
    store._wake()
    connect, looked, go_on = store._own_engine.connect, asyncio.Event(), asyncio.Event()

    class Held:
        """The look has its answer ("nothing"), and is held up before it acts on it."""

        def __init__(self) -> None:
            self._real = connect()

        async def __aenter__(self) -> Any:
            self._conn = await self._real.__aenter__()
            return self

        async def scalar(self, query: Any) -> Any:
            found = await self._conn.scalar(query)
            looked.set()
            await go_on.wait()
            return found

        async def __aexit__(self, *error: Any) -> None:
            await self._real.__aexit__(*error)

    class Engine:
        connect = Held

    store._own_engine = Engine()
    look = asyncio.create_task(store.queued_invocation_ids())
    await looked.wait()
    await store.accept(str(uuid.uuid4()), {"input": {}}, "s")
    go_on.set()
    assert await look == []
    assert store._look.is_set()


@contextlib.contextmanager
def jumping_clock() -> Any:
    """While nothing is ready to run, the event loop's clock jumps to its next timer."""
    loop: Any = asyncio.get_running_loop()
    time, select, ahead = loop.time, loop._selector.select, 0.0

    def jump(timeout: float | None = None) -> Any:
        nonlocal ahead
        if not timeout or timeout < 0:
            return select(timeout)
        found = select(0.0005)  # for real: an answer of the database would come in here
        if not found:
            ahead += timeout
        return found

    loop.time, loop._selector.select = lambda: time() + ahead, jump
    try:
        yield
    finally:
        # The clock never goes back, or timers set meanwhile would come hours late
        loop._selector.select = select


async def idle_hours(hours: int, used: list[str]) -> None:
    """In steps, so that something that asks all the time ends this, and not hours of asking."""
    with jumping_clock():
        for _ in range(hours * 60):
            await asyncio.sleep(60)
            if used:
                return


async def test_a_night_of_the_whole_idle_app_makes_no_statement(
    pg_dsn: str, seeded: psycopg.AsyncConnection, files_api: FilesApi,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The app a partner installs, after a chat turn and an upload, with a page left open."""
    await seeded.execute("DROP SCHEMA IF EXISTS agentbricks CASCADE")
    settings = load_settings({"CODAF_DEV_MODE": "true", "CODAF_BUILD_VARIANT": "dev"})
    stop, gone = asyncio.Event(), asyncio.Event()
    tasks: list[asyncio.Task[Any]] = []
    async with bootstrap_runtime(
        settings, dsn=pg_dsn, workspace_host="https://workspace.example.com",
        broker_override=FakeCredentialBroker(),
    ) as rt:
        monkeypatch.setattr(rt.main_agent, "_transport", FakeGateway([text("Hello.")]).transport)
        app = create_main_app(settings=rt.settings, broker=rt.broker)
        rt.attach_to(app, None)
        tasks += [asyncio.create_task(run(stop)) for run in rt.background.values()]
        owner = Owner(app, rt.pool, files_api)
        try:
            saved = await owner.client.put(f"{ROOT}/settings", json={
                "private_volume": PRIVATE, "outbox_volume": OUTBOX, "warehouse_id": None})
            assert saved.is_success, saved.text
            new = await owner.client.post(
                ROOT, json={"partner_name": "Acme", "product_name": "Sync"})
            owner.vid = new.json()["validation_id"]
            frames: list[bytes] = []
            tasks.append(asyncio.create_task(open_page(app, owner, gone, frames)))
            sent = await owner.upload("other", "notes.md", b"# How it works")
            assert sent.status_code == 201, sent.text

            async def checked() -> bool:
                return [f["state"] for f in (await owner.ok("GET", ""))["files"]] == ["checked"]

            await until(checked)
            turn = await owner.client.post(
                "/api/a2ui/turn", json={"mode": "ask_genie", "prompt": "Hello"})
            assert turn.status_code == 202, turn.text
            said = await owner.client.get(turn.json()["stream_url"])
            assert "Hello." in said.text and "event: end" in said.text
            store: Any = rt.main_agent.server._runtime.runtime_store  # type: ignore[union-attr]

            async def quiet() -> bool:
                return not store._look.is_set()

            await until(quiet)  # its last look comes 3 s after the turn
            await asyncio.sleep(0.5)  # that of the other loop, and the last pass of the runner
            before = len(frames)
            with counted(monkeypatch) as used:
                await idle_hours(8, used)
            assert used == []
            # A keepalive every 20 s: the page was open, and the night really passed
            assert len(frames) - before > 8 * 60
            assert (await owner.ok("GET", ""))["files"]  # and it is all still there
        finally:
            gone.set()
            stop.set()
            _, late = await asyncio.wait(tasks, timeout=10)
            for task in late:
                task.cancel()
            await owner.client.aclose()
    assert not late


async def open_page(app: Any, owner: Owner, gone: asyncio.Event, frames: list[bytes]) -> None:
    """The stream of an open page, through the whole app."""
    path = f"{ROOT}/{owner.vid}/stream"
    headers = [(b"host", httpx.URL(BASE_URL).netloc)] + [
        (k.lower().encode(), v.encode()) for k, v in owner.client.headers.items()
        if k.lower().startswith("x-")]

    async def receive() -> Any:
        await gone.wait()
        return {"type": "http.disconnect"}

    async def send(message: Any) -> None:
        if message["type"] == "http.response.start":
            assert message["status"] == 200
        elif message.get("body"):
            frames.append(message["body"])

    await app({
        "type": "http", "asgi": {"version": "3.0", "spec_version": "2.3"}, "http_version": "1.1",
        "method": "GET", "scheme": "http", "path": path, "raw_path": path.encode(),
        "query_string": b"", "headers": headers, "client": ("127.0.0.1", 44444),
        "server": ("localhost", 8000)}, receive, send)
