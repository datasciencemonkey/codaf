"""After a chat turn the app sends its database nothing (#454), and no turn is lost by that.

The real embedded agent runtime on real Postgres, with a fake gateway model. Its two scans run
every 3 seconds; here every 10 ms, so a second holds as many of them as five idle minutes.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

import httpx2
import psycopg
import pytest
import pytest_asyncio
from tests.agentbricks_support import FakeGateway, text
from tests.test_agentbricks_main_agent_182 import _agent, _run, _turn, ab_engine, seeded
from tests.test_database_restarts_446 import counted

from codaf.agentbricks.agent import AgentBricksMainAgent
from codaf.agentbricks.asgi import asgi_request
from codaf.agentbricks.store import build_runtime_store, conversation_session_id
from codaf.runtime import make_pool

__all__ = ["ab_engine", "seeded"]  # fixtures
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
