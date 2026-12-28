"""What a database restart, a sleep or a dropped connection does to a comparison (#446).

Real Postgres, the app's own pool, the real handlers with a fake model, and the runner's fake clock.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator
from typing import Any

import httpx
import psycopg
import pytest
import pytest_asyncio
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from codaf import runtime
from codaf.runtime import make_pool
from codaf.validation import handlers, runner
from codaf.validation.checklist import current_version, load_checklist
from codaf.validation.runner import Store, Work
from test_validation_handlers_w9 import CLIP, HOST, SUPPORTS, Case
from test_validation_runner_w9 import Rig, answer

TRACK = "connected_isv"
ITEMS = [
    item.id for item in load_checklist(TRACK, current_version(TRACK))[0].items
    if any("demo" in group for group in item.proof)
]
# Every connection but the test's own: what a restart does, and a database that went to sleep
CUT = (
    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE pid <> pg_backend_pid()"
    " AND backend_type = 'client backend' AND datname = current_database()"
)
CUT_THE_LOCK = CUT + " AND pid IN (SELECT pid FROM pg_locks WHERE locktype = 'advisory')"  # noqa: S608


@pytest_asyncio.fixture
async def app(pg_dsn: str, db_conn: psycopg.AsyncConnection) -> AsyncIterator[Rig]:
    async with make_pool(pg_dsn) as pool:
        made = Rig(pg_dsn, db_conn, pool)
        try:
            yield made
        finally:
            for one in made.runners:
                await one.stop()


async def leave_open(app: Rig, connections: int) -> None:
    """A page that asked for several things at once leaves this many connections in the pool."""
    held = [await app.pool.getconn() for _ in range(connections)]
    for conn in held:
        await app.pool.putconn(conn)


@contextlib.contextmanager
def counted(monkeypatch: pytest.MonkeyPatch) -> Any:
    """Every query, ``BEGIN`` and ``COMMIT`` goes through ``wait``."""
    used: list[str] = []
    wait, connect = psycopg.AsyncConnection.wait, psycopg.AsyncConnection.connect

    async def counted_wait(self: Any, *args: Any, **kwargs: Any) -> Any:
        used.append("statement")
        return await wait(self, *args, **kwargs)

    async def counted_connect(*args: Any, **kwargs: Any) -> Any:
        used.append("connection")
        return await connect(*args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(psycopg.AsyncConnection, "wait", counted_wait)
        patch.setattr(psycopg.AsyncConnection, "connect", counted_connect)
        yield used


async def test_after_a_restart_the_pool_lends_only_connections_that_work(app: Rig) -> None:
    await leave_open(app, 12)
    await app.conn.execute(CUT)
    async with asyncio.timeout(5):  # asked one by one, twelve dead ones take the pool's whole 30 s
        for _ in range(12):
            async with app.pool.connection() as conn:
                await conn.execute("SELECT 1")


async def test_a_connection_cut_without_a_word_is_replaced(
    pg_dsn: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Behind a proxy that stops passing bytes on: nothing closes, nothing answers."""
    monkeypatch.setattr(runtime, "POOL_CHECK_SECONDS", 0.2)
    given = conninfo_to_dict(pg_dsn)
    cut: list[asyncio.Event] = []
    tasks: list[asyncio.Task[None]] = []

    async def passed_on(
        source: asyncio.StreamReader, to: asyncio.StreamWriter, dead: asyncio.Event
    ) -> None:
        while (data := await source.read(65536)) and not dead.is_set():
            to.write(data)
            await to.drain()
        if not dead.is_set():
            to.close()

    async def serve(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        up_reader, up_writer = await asyncio.open_unix_connection(
            f"{given['host']}/.s.PGSQL.{given.get('port', 5432)}")
        cut.append(dead := asyncio.Event())
        tasks.extend((asyncio.create_task(passed_on(reader, up_writer, dead)),
                      asyncio.create_task(passed_on(up_reader, writer, dead))))

    proxy = await asyncio.start_server(serve, "127.0.0.1", 0)
    dsn = make_conninfo(pg_dsn, host="127.0.0.1", port=proxy.sockets[0].getsockname()[1])
    pool = make_pool(dsn)
    try:
        await pool.open(wait=True)
        for dead in cut:
            dead.set()
        async with asyncio.timeout(20), pool.connection() as conn:
            await conn.execute("SELECT 1")
    finally:
        await pool.close()
        proxy.close()
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


@pytest.mark.parametrize(
    ("open_before", "cut_at"),
    [(8, {5}), (2, {5, 10}), (2, set(range(3, 99, 3)))],
    ids=["one restart", "two restarts", "at every third answer"],
)
async def test_a_comparison_ends_with_every_answer(
    app: Rig, open_before: int, cut_at: set[int]
) -> None:
    case = Case(app)
    await case.open(TRACK)
    demo = await case.upload("demo", "demo.mp4", CLIP, checked=True)
    await case.work("match_evidence", *ITEMS, file_id=demo)
    await leave_open(app, open_before)

    async def model() -> Any:
        if len(case.fake.asked) in cut_at:
            await app.conn.execute(CUT)
        return SUPPORTS

    case.fake.model = lambda prompt: model()
    made = app.make(**handlers.make_handlers(
        app.pool, host=HOST, transport=httpx.MockTransport(case.fake)))
    await made.start()
    waits: list[float] = []
    async with asyncio.timeout(60):
        while (row := await app.row())["state"] not in ("done", "failed"):
            await asyncio.sleep(0.02)
            if app.clock.pending:
                waits.append(app.clock.pending[0])
                app.clock.advance(waits[-1])
    assert (row["state"], row["error_code"]) == ("done", None)
    assert len(await case.answers()) == len(ITEMS) == len({a[0] for a in await case.answers()})
    if len(cut_at) <= 2:
        assert sum(waits) <= 60
    else:  # more than the five losses a row without an answer may have
        assert len(cut_at & set(range(len(case.fake.asked) + 1))) > 5
        assert max(waits) <= 30  # each loss after an answer is a first one again


async def test_the_lock_is_used_while_a_handler_runs_and_never_after(
    app: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(runner, "LOCK_ALIVE_SECONDS", 0.02)
    await app.validation()
    await app.work()
    inside, go_on = asyncio.Event(), asyncio.Event()

    async def do(work: Work, token: str, store: Store) -> None:
        inside.set()
        await go_on.wait()  # one long model call
        await answer(store, "a")

    await app.make(do).start()
    await inside.wait()
    await asyncio.sleep(0.05)
    with counted(monkeypatch) as used:
        await asyncio.sleep(0.2)
    assert len(used) >= 2
    go_on.set()
    await app.settled(1)
    assert (await app.row())["state"] == "done"
    assert "validation-lock" not in {task.get_name() for task in asyncio.all_tasks()}
    with counted(monkeypatch) as used:
        for _ in range(24):
            app.clock.advance(3600)
            await asyncio.sleep(0.02)
    assert used == []


async def test_a_lock_lost_in_a_long_call_ends_the_pass_at_once(
    app: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(runner, "LOCK_ALIVE_SECONDS", 0.02)
    await app.validation()
    await app.work()
    calls: list[asyncio.Event] = []

    async def do(work: Work, token: str, store: Store) -> None:
        calls.append(asyncio.Event())
        if len(calls) == 1:
            await calls[0].wait()  # never set: what it finds could not be stored anyway

    await app.make(do).start()
    await app.until(lambda: len(calls) == 1)
    await app.conn.execute(CUT_THE_LOCK)
    await app.until(lambda: app.clock.pending == [5])
    app.clock.advance(5)
    await app.settled(1)
    assert (await app.row())["state"] == "done" and len(calls) == 2


async def test_a_lock_that_does_not_answer_counts_as_lost(
    app: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(runner, "LOCK_ANSWER_SECONDS", 0.05)
    await app.validation()
    asked = asyncio.Event()

    async def silent(self: Any) -> bool:
        asked.set()
        await asyncio.Event().wait()
        return True

    with monkeypatch.context() as patch:
        patch.setattr(runner.PostgresLeaderLease, "is_alive", silent)
        await app.make().start()
        await asked.wait()
        await app.until(lambda: app.clock.pending == [5])
    app.clock.advance(5)
    await app.settled(1)


