"""The validation runner on real Postgres (#377): when a pass starts, and what it leaves behind."""

from __future__ import annotations

import asyncio
import contextlib
import json
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

import psycopg
import pytest
import pytest_asyncio
from psycopg_pool import AsyncConnectionPool

from codaf.db.leader import (
    OMNIGENT_ADVISORY_LOCK_KEY,
    VALIDATION_ADVISORY_LOCK_KEY,
    WORKER_ADVISORY_LOCK_KEY,
    FencingLostError,
    PostgresLeaderLease,
    fenced_tx,
)
from codaf.terminal.bearer_sidecar import OboTokenCache
from codaf.validation import record, runner
from codaf.validation.gateway import (
    AccessDenied,
    AuthExpired,
    PermanentFailure,
    TemporaryFailure,
    UnusableAnswer,
)
from codaf.validation.runner import NotYet, Store, ValidationRunner, Work, WorkEnded

OWNER = "owner@example.com"
DAY = 86400.0
Do = Callable[[Work, str, Store], Awaitable[None]]


def about(seconds: float) -> Any:
    """Seconds until a date in the database, whose own clock goes on while a test runs."""
    return pytest.approx(seconds, abs=30)


class FakeClock:
    """Time moves only when a test says so."""

    def __init__(self) -> None:
        self.at = 0.0
        self.sleeps: list[tuple[float, asyncio.Future[None]]] = []

    def now(self) -> float:
        return self.at

    async def sleep(self, seconds: float) -> None:
        wait = asyncio.get_running_loop().create_future()
        self.sleeps.append((self.at + seconds, wait))
        await wait

    @property
    def pending(self) -> list[float]:
        """Seconds until each sleep that is still wanted ends."""
        return sorted(round(at - self.at) for at, wait in self.sleeps if not wait.done())

    def advance(self, seconds: float) -> None:
        self.at += seconds
        for at, wait in self.sleeps:
            if at <= self.at and not wait.done():
                wait.set_result(None)


class Rig:
    """A runner, its rows, and counters for the passes and handler calls it made."""

    def __init__(self, dsn: str, conn: psycopg.AsyncConnection, pool: AsyncConnectionPool) -> None:
        self.dsn, self.conn, self.pool = dsn, conn, pool
        self.clock = FakeClock()
        self.bearer = OboTokenCache()
        self.bearer.update("token-1")
        self.changes: list[str] = []
        self.runs: list[Work] = []
        self.passes = 0
        self.idle = asyncio.Event()
        self.runners: list[ValidationRunner] = []

    def make(self, do: Do | None = None, **handlers: Do) -> ValidationRunner:
        async def call(work: Work, token: str, store: Store) -> None:
            self.runs.append(work)
            if do is not None:
                await do(work, token, store)

        made = ValidationRunner(
            self.pool, self.dsn, handlers or {"log_check": call, "read_demo": call},
            on_change=self.changes.append, bearer=self.bearer, clock=self.clock,
        )
        settle = made._settle

        async def counted() -> None:
            self.passes += 1
            self.idle.clear()
            await settle()
            self.idle.set()

        made._settle = counted  # type: ignore[method-assign]
        self.runners.append(made)
        return made

    async def settled(self, passes: int) -> None:
        """Wait until the runner has settled this many times and is waiting for a reason."""
        async with asyncio.timeout(20):
            while self.passes < passes or not self.idle.is_set():
                await asyncio.sleep(0.01)
        await asyncio.sleep(0)  # the timer it just set starts on the next turn of the loop
        assert self.passes == passes

    async def until(self, true: Callable[[], bool]) -> None:
        async with asyncio.timeout(20):
            while not true():
                await asyncio.sleep(0.01)

    async def validation(self, vid: str = "v1", **values: Any) -> None:
        by = {"team_id": "default", "launched_by": OWNER}
        await self.insert("validations", validation_id=vid, partner_name="Acme",
                          product_name=vid, **by, **values)
        await self.insert("validation_cycles", cycle_id=f"{vid}-c1", validation_id=vid, number=1,
                          origin="first", **by)

    async def work(self, work_id: str = "w1", kind: str = "log_check", **values: Any) -> None:
        await self.insert(
            "validation_work",
            **{"work_id": work_id, "cycle_id": "v1-c1", "kind": kind, "team_id": "default",
               "launched_by": OWNER, "input": f'{{"target": "{work_id}"}}', **values},
        )

    async def insert(self, table: str, **row: Any) -> None:
        await self.conn.execute(
            f"INSERT INTO codaf.{table} ({', '.join(row)})"  # noqa: S608
            f" VALUES ({', '.join(['%s'] * len(row))})", tuple(row.values()),
        )

    async def row(self, work_id: str = "w1") -> dict[str, Any]:
        cur = await self.conn.execute(
            "SELECT state, waiting_for, attempt, polls, retries, error_code,"
            " round(extract(epoch FROM due_at - NOW()) / 60)::int AS minutes"
            " FROM codaf.validation_work WHERE work_id = %s", (work_id,),
        )
        found = await cur.fetchone()
        assert found is not None and cur.description is not None
        return dict(zip([c.name for c in cur.description], found, strict=True))

    async def scalar(self, query: str) -> Any:
        found = await (await self.conn.execute(query)).fetchone()  # type: ignore[arg-type]
        return found[0] if found else None

    async def make_due(self) -> None:
        await self.conn.execute(
            "UPDATE codaf.validation_work SET due_at = NOW() WHERE due_at IS NOT NULL"
        )


@pytest_asyncio.fixture
async def rig(pg_dsn: str, db_conn: psycopg.AsyncConnection) -> AsyncIterator[Rig]:
    async with AsyncConnectionPool(
        pg_dsn, min_size=2, max_size=6, open=False, kwargs={"autocommit": True}
    ) as pool:
        made = Rig(pg_dsn, db_conn, pool)
        try:
            yield made
        finally:
            for one in made.runners:
                await one.stop()


def raises(*errors: Exception | None) -> Do:
    """A handler that fails in this order, then works."""
    left = list(errors)

    async def do(work: Work, token: str, store: Store) -> None:
        error = left.pop(0) if left else None
        if error is not None:
            raise error

    return do


async def answer(store: Store, item: str) -> None:
    await store.observe(item, "log", "2026-12-01/2026-12-14", "supports", {"row_count": 1})


# --- When a pass starts ----------------------------------------------------------------------


async def test_an_idle_day_sends_the_database_nothing(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    await rig.validation()
    await rig.make().start()
    await rig.settled(1)
    assert rig.clock.pending == []  # no date, so no timer

    used: list[str] = []
    wait, connect = psycopg.AsyncConnection.wait, psycopg.AsyncConnection.connect

    async def counted_wait(self: Any, *args: Any, **kwargs: Any) -> Any:
        used.append("statement")
        return await wait(self, *args, **kwargs)

    async def counted_connect(*args: Any, **kwargs: Any) -> Any:
        used.append("connection")
        return await connect(*args, **kwargs)

    monkeypatch.setattr(psycopg.AsyncConnection, "wait", counted_wait)
    monkeypatch.setattr(psycopg.AsyncConnection, "connect", counted_connect)
    for _ in range(24):
        rig.clock.advance(3600)
        await asyncio.sleep(0.01)
    assert used == []
    # The counter does see a pass, its lease connection included
    rig.runners[0].kick("test")
    await rig.settled(2)
    assert "statement" in used and "connection" in used
    # and between passes nothing holds the lock
    monkeypatch.undo()
    lease = PostgresLeaderLease(rig.dsn, table="validation_leader")
    await lease.acquire(VALIDATION_ADVISORY_LOCK_KEY, "test")
    await lease.release()


async def test_a_kick_fills_a_free_place_while_a_long_row_runs(rig: Rig) -> None:
    await rig.validation()
    await rig.work("long")
    inside, go_on = asyncio.Event(), asyncio.Event()

    async def do(work: Work, token: str, store: Store) -> None:
        if work.work_id == "long":
            inside.set()
            await go_on.wait()

    made = rig.make(do)
    await made.start()
    await inside.wait()
    await rig.work("small")
    await rig.work("owner", state="waiting", waiting_for="owner")  # paused by an older sign-in
    made.kick("a file arrived")

    async def done(name: str) -> bool:
        return (await rig.row(name))["state"] == "done"

    async with asyncio.timeout(5):
        while not (await done("small") and await done("owner")):
            await asyncio.sleep(0.01)
    assert (await rig.row("long"))["state"] == "running"
    go_on.set()
    await rig.settled(2)
    assert await done("long")


async def test_a_row_that_is_due_again_does_not_wait_for_a_long_one_beside_it(rig: Rig) -> None:
    await rig.validation()
    await rig.work("long")
    await rig.work("short")
    go_on, fails = asyncio.Event(), raises(TemporaryFailure("http_503"))

    async def do(work: Work, token: str, store: Store) -> None:
        if work.work_id == "long":
            await go_on.wait()
        else:
            await fails(work, token, store)

    await rig.make(do).start()
    await rig.until(lambda: rig.clock.pending == [about(10)])  # set during the pass
    assert (await rig.row("short"))["state"] == "waiting"
    await rig.make_due()
    rig.clock.advance(10)
    async with asyncio.timeout(5):
        while (await rig.row("short"))["state"] != "done":
            await asyncio.sleep(0.01)
    assert (await rig.row("long"))["state"] == "running" and rig.passes == 1
    go_on.set()
    await rig.settled(1)
    assert rig.clock.pending == []


async def test_kicks_during_a_pass_become_one_more_pass(rig: Rig) -> None:
    await rig.validation()
    await rig.work()
    inside, go_on = asyncio.Event(), asyncio.Event()

    async def do(work: Work, token: str, store: Store) -> None:
        inside.set()
        await go_on.wait()

    made = rig.make(do)
    await made.start()
    await inside.wait()
    made.kick("one")
    await asyncio.to_thread(made.kick, "two, from another thread")
    go_on.set()
    await rig.settled(2)
    assert (await rig.row())["state"] == "done"


async def test_a_date_fires_once(rig: Rig) -> None:
    await rig.validation()
    await rig.conn.execute(
        "UPDATE codaf.validations SET track = 'connected_isv', track_confirmed_at = NOW(),"
        " next_check_at = NOW() + INTERVAL '10 days', valid_until = NOW() + INTERVAL '40 days'"
    )
    await rig.conn.execute("UPDATE codaf.validation_cycles SET sent_at = NOW()")
    await rig.make().start()
    await rig.settled(1)
    assert rig.clock.pending == [about(10 * DAY)]

    async def alerts() -> list[Any]:
        cur = await rig.conn.execute(
            "SELECT kind, cycle_id = 'v1-c1' FROM codaf.validation_alerts ORDER BY alert_id"
        )
        return await cur.fetchall()

    # The database's clock decides, so a timer that is early only sets itself again
    rig.clock.advance(10 * DAY)
    await rig.settled(2)
    assert await alerts() == [] and rig.clock.pending == [about(10 * DAY)]

    await rig.conn.execute("UPDATE codaf.validations SET next_check_at = NOW()")
    rig.clock.advance(10 * DAY)
    await rig.settled(3)
    assert await alerts() == [("renewal_started", False)]
    assert rig.clock.pending == [about(40 * DAY)]

    await rig.conn.execute("UPDATE codaf.validations SET valid_until = NOW()")
    rig.clock.advance(40 * DAY)
    await rig.settled(4)
    assert await alerts() == [("renewal_started", False), ("lapsed", True)]
    assert rig.clock.pending == []
    assert "v1" in rig.changes
    assert await rig.scalar("SELECT count(*) FROM codaf.validation_cycles") == 2


async def test_another_process_with_the_lease_is_waited_for_ten_times(rig: Rig) -> None:
    await rig.validation()
    await rig.work()
    other = PostgresLeaderLease(rig.dsn, table="validation_leader")
    await other.acquire(VALIDATION_ADVISORY_LOCK_KEY, "other")
    made = rig.make()
    await made.start()
    for _ in range(10):
        await rig.until(lambda: rig.clock.pending == [30])
        rig.clock.advance(30)
        await asyncio.sleep(0)
    await rig.settled(1)
    pending, runs = rig.clock.pending, rig.runs
    await other.release()
    assert pending == [900] and runs == []  # no date was ever read, so one late try
    made.kick("owner")
    await rig.settled(2)
    assert (await rig.row())["state"] == "done"


async def test_a_failed_pass_is_tried_three_more_times_and_a_kick_does_not_wait(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    await rig.validation()
    await rig.work(state="waiting", waiting_for="time", due_at="2100-01-01")
    made = rig.make()
    await made.start()
    await rig.settled(1)
    good = made._lease_dsn
    made._lease_dsn = "host=/nonexistent connect_timeout=2"
    made.kick("test")
    for delay in (5, 30, 120):
        await rig.until(lambda delay=delay: delay in rig.clock.pending)
        rig.clock.advance(delay)
    await rig.settled(2)
    # A kick while it waits does not wait
    made.kick("test")
    await rig.until(lambda: 5 in rig.clock.pending)
    made._lease_dsn = good
    made.kick("owner")
    await rig.settled(4)


@pytest.mark.parametrize("when", ["ahead", "passed", "no date", "never read"])
async def test_what_a_pass_that_gave_up_waits_for(rig: Rig, when: str) -> None:
    await rig.validation()
    if when in ("ahead", "passed"):
        await rig.work(state="waiting", waiting_for="time", due_at="2100-01-01")
    made = rig.make()
    good, bad = made._lease_dsn, "host=/nonexistent connect_timeout=2"

    async def fail(settled: int) -> None:
        for delay in (5, 30, 120):
            await rig.until(lambda delay=delay: delay in rig.clock.pending)
            rig.clock.advance(delay)
        await rig.settled(settled)

    if when == "never read":
        made._lease_dsn = bad
        await made.start()
        await fail(1)
    else:
        await made.start()
        await rig.settled(1)
        made._lease_dsn = bad
        known = rig.clock.pending
        if when == "passed":
            rig.clock.advance(known[0] + 1)
        else:
            made.kick("test")
        await fail(2)
    assert rig.clock.pending == [900]
    # Later and later, up to an hour, but never without a timer: a row may be running (#446)
    for late, after in ((900, 1800), (1800, 3600), (3600, 3600)):
        rig.clock.advance(late)
        await fail(rig.passes + 1)
        assert rig.clock.pending == [after]
    made.kick("owner")
    passes = rig.passes
    await fail(passes + 1)
    assert rig.clock.pending == [900]
    # The database is back in time for the late try, which finds what the owner added
    made._lease_dsn = good
    await rig.make_due()
    await rig.work("w2")
    rig.clock.advance(900)
    await rig.settled(passes + 2)
    assert rig.clock.pending == [] and (await rig.row("w2"))["state"] == "done"


async def test_an_old_late_timer_does_not_make_the_try_of_a_newer_kick_later(rig: Rig) -> None:
    await rig.validation()
    made = rig.make()
    made._lease_dsn = "host=/nonexistent connect_timeout=2"

    async def wait_out(*delays: int) -> None:
        for delay in delays:
            await rig.until(lambda delay=delay: delay in rig.clock.pending)
            rig.clock.advance(delay)

    await made.start()
    await wait_out(5, 30, 120)
    await rig.settled(1)
    assert rig.clock.pending == [900]
    rig.clock.advance(800)
    made.kick("owner")
    await wait_out(5, 30)
    await rig.until(lambda: rig.clock.pending == [65, 120])
    rig.clock.advance(65)  # the old timer ends while the owner's pass waits to try again
    await wait_out(5, 30, 120)
    await rig.settled(3)
    assert rig.clock.pending == [900]


async def test_a_date_sooner_than_the_late_try_is_waited_for_instead(rig: Rig) -> None:
    await rig.validation()
    await rig.work(state="waiting", waiting_for="time", due_at="2100-01-01")
    await rig.conn.execute(
        "UPDATE codaf.validation_work SET due_at = NOW() + INTERVAL '10 minutes'")
    made = rig.make()
    await made.start()
    await rig.settled(1)
    made._lease_dsn = "host=/nonexistent connect_timeout=2"
    made.kick("test")
    for delay in (5, 30, 120):
        await rig.until(lambda delay=delay: delay in rig.clock.pending)
        rig.clock.advance(delay)
    await rig.settled(2)
    assert rig.clock.pending == [about(600 - 155)]


async def test_a_cancellation_nobody_asked_for_is_a_failed_pass(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    await rig.validation()
    made = rig.make()
    good = made._next_date

    async def stray(*_: Any, **__: Any) -> None:
        raise asyncio.CancelledError

    monkeypatch.setattr(made, "_next_date", stray)
    await made.start()
    await rig.until(lambda: rig.clock.pending == [5])
    monkeypatch.setattr(made, "_next_date", good)
    rig.clock.advance(5)
    await rig.settled(1)


async def test_a_new_date_replaces_the_timer(rig: Rig) -> None:
    await rig.validation()
    await rig.work(state="waiting", waiting_for="time", due_at="2100-01-01")
    made = rig.make()
    await made.start()
    await rig.settled(1)
    await rig.conn.execute(
        "UPDATE codaf.validation_work SET due_at = NOW() + INTERVAL '1 day'")
    made.kick("test")
    await rig.settled(2)
    assert rig.clock.pending == [about(DAY)]


async def test_a_date_that_comes_during_a_pass_is_asked_about_a_second_later(rig: Rig) -> None:
    await rig.validation()
    await rig.work()
    await rig.work("w2", state="waiting", waiting_for="time", due_at="2100-01-01")

    async def do(work: Work, token: str, store: Store) -> None:
        await rig.conn.execute(
            "UPDATE codaf.validation_work SET due_at = NOW() - INTERVAL '1 hour'"
            " WHERE work_id = 'w2'")

    await rig.make(do).start()
    await rig.settled(1)
    assert rig.clock.pending == [1]


async def test_one_bad_renewal_stops_no_other_date(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    for vid in ("v1", "v2", "v3"):
        await rig.validation(vid, track="connected_isv", track_confirmed_at="2026-01-01")
    await rig.conn.execute("UPDATE codaf.validation_cycles SET sent_at = NOW()")
    await rig.conn.execute(
        "UPDATE codaf.validations SET next_check_at = NOW(), valid_until ="
        " NOW() + CASE validation_id WHEN 'v3' THEN INTERVAL '0' ELSE INTERVAL '30 days' END")
    renew = record.open_renewal

    async def sometimes(db: Any, vid: str) -> Any:
        if vid == "v1":
            await db.execute("SELECT 1 / 0")
        return await renew(db, vid)

    monkeypatch.setattr(record, "open_renewal", sometimes)
    made = rig.make()
    await made.start()
    for n, wait in enumerate((900, 1800), start=1):
        await rig.settled(n)
        cur = await rig.conn.execute(
            "SELECT validation_id, kind FROM codaf.validation_alerts ORDER BY 1, 2")
        assert await cur.fetchall() == [
            ("v2", "renewal_started"), ("v3", "lapsed"), ("v3", "renewal_started")]
        assert rig.clock.pending == [wait]  # later each time
        rig.clock.advance(wait)
    monkeypatch.setattr(record, "open_renewal", renew)
    await rig.settled(3)
    made.kick("test")
    await rig.settled(4)
    assert rig.clock.pending == [about(30 * DAY)]


# --- What a row can end in -------------------------------------------------------------------


async def test_at_most_two_rows_run_at_a_time_and_new_ones_join(rig: Rig) -> None:
    await rig.validation()
    for n in range(5):
        await rig.work(f"w{n}")
    now = most = 0

    async def do(work: Work, token: str, store: Store) -> None:
        nonlocal now, most
        now += 1
        most = max(most, now)
        await asyncio.sleep(0.02)
        if work.work_id == "w4":
            await rig.work("late")
        now -= 1

    await rig.make(do).start()
    await rig.settled(1)
    assert most == 2 and [w.work_id for w in rig.runs][-1] == "late" and len(rig.runs) == 6
    assert await rig.scalar(
        "SELECT count(*) FROM codaf.validation_work WHERE state <> 'done'") == 0


@pytest.mark.parametrize(
    ("error", "state", "code"),
    [
        (PermanentFailure("http_400"), "failed", "http_400"),
        (AccessDenied("http_403"), "failed", "needs_grant"),
        (UnusableAnswer("invalid_reply"), "failed", "invalid_reply"),
        (record.RecordError("not_found"), "failed", "not_found"),
        (KeyError("secret file text"), "failed", "reader_error"),
        (TimeoutError(), "waiting", "timeout"),
        (asyncio.CancelledError(), "waiting", "interrupted"),
    ],
)
async def test_how_a_row_ends_when_its_handler_raises(
    rig: Rig, error: Exception, state: str, code: str, caplog: pytest.LogCaptureFixture
) -> None:
    await rig.validation()
    await rig.work()
    await rig.make(raises(error)).start()
    await rig.settled(1)
    row = await rig.row()
    assert (row["state"], row["error_code"]) == (state, code)
    assert rig.bearer.get() == "token-1"  # only a 401 is about the sign-in
    assert "secret" not in caplog.text and "token-1" not in caplog.text


async def test_a_row_nobody_can_read_fails_instead_of_staying_ready(rig: Rig) -> None:
    await rig.validation()
    await rig.work(kind="repo_review")
    await rig.make().start()
    await rig.settled(1)
    assert (await rig.row())["error_code"] == "no_reader"


async def test_a_database_error_in_a_handler_ends_only_its_own_row(rig: Rig) -> None:
    await rig.validation()
    for name in ("w1", "w2", "w3"):
        await rig.work(name)
    failed = asyncio.Event()

    async def do(work: Work, token: str, store: Store) -> None:
        if work.work_id == "w1":  # a real one, from a write
            await store(lambda tx: tx.execute("SELECT 1 / 0"))
        if work.work_id == "w2":
            failed.set()
            raise psycopg.OperationalError("the server closed the connection")
        await failed.wait()
        await answer(store, "a")

    await rig.make(do).start()
    await rig.settled(1)
    rows = [await rig.row(name) for name in ("w1", "w2", "w3")]
    assert [(r["state"], r["error_code"], r["attempt"]) for r in rows] == [
        ("failed", "reader_error", 0), ("waiting", "database", 0), ("done", None, 0)]


class Stubborn:
    """A handler that will not stop when told to, then tries to store what it has."""

    def __init__(self, how: str) -> None:
        self.how = how
        self.inside, self.let_go, self.over = asyncio.Event(), asyncio.Event(), asyncio.Event()
        self.stored: list[str] = []

    async def __call__(self, work: Work, token: str, store: Store) -> None:
        if self.inside.is_set():
            return  # a later try works
        self.store = store
        try:
            if self.how == "finally hangs":
                try:
                    self.inside.set()
                    await asyncio.Event().wait()
                finally:
                    await self.let_go.wait()
                    await self.save(store)
            else:
                self.inside.set()
                while not self.let_go.is_set():
                    with contextlib.suppress(asyncio.CancelledError):
                        await self.let_go.wait()
                await self.save(store)
        finally:
            self.over.set()

    async def save(self, store: Store) -> None:
        for write in (
            lambda: answer(store, "a"), lambda: store(record.raise_alert, "v1-c1", "lapsed")
        ):
            try:
                await write()
            except WorkEnded:
                continue
            self.stored.append("stored")


HOWS = ["finally hangs", "swallows the cancellation"]


async def left_nothing(rig: Rig, handler: Stubborn) -> None:
    before = await rig.row()
    handler.let_go.set()
    async with asyncio.timeout(5):
        await handler.over.wait()
    assert handler.stored == [] and await rig.row() == before
    assert await rig.scalar(
        "SELECT (SELECT count(*) FROM codaf.validation_observations)"
        " + (SELECT count(*) FROM codaf.validation_alerts)") == 0


@pytest.mark.parametrize("how", HOWS)
async def test_a_handler_that_will_not_stop_does_not_hold_up_shutdown(
    rig: Rig, how: str, caplog: pytest.LogCaptureFixture
) -> None:
    await rig.validation()
    await rig.work()
    handler = Stubborn(how)
    made = rig.make(handler)
    await made.start()
    await handler.inside.wait()
    began = time.monotonic()
    await made.stop()
    assert time.monotonic() - began < runner.STOP_SECONDS < 5  # what runtime gives a stop
    row = await rig.row()
    assert (row["state"], row["attempt"]) == ("ready", 0)
    assert handler.store._closed
    assert caplog.text.count("was left behind") == 1 and "did not stop in time" not in caplog.text
    # The lease is free, and its next holder may run the same row while the old handler lives
    lease = PostgresLeaderLease(rig.dsn, table="validation_leader")
    await lease.acquire(VALIDATION_ADVISORY_LOCK_KEY, "test")
    await lease.release()
    await left_nothing(rig, handler)


@pytest.mark.parametrize("how", HOWS)
@pytest.mark.parametrize("during", ["the same pass", "a later pass"])
async def test_a_handler_that_will_not_stop_at_the_time_limit_is_left_behind(
    rig: Rig, how: str, during: str, monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setattr(runner, "HANDLER_SECONDS", 0.3)
    monkeypatch.setattr(runner, "LIMIT_GRACE_SECONDS", 0.05)
    await rig.validation()
    await rig.work()
    handler = Stubborn(how)
    # Even with the flag gone, the database refuses it: first by the row's state, while this pass
    # still leads, then by the epoch
    monkeypatch.setattr(Store, "close", lambda self: None)
    other_done = asyncio.Event()

    async def first(work: Work, token: str, store: Store) -> None:
        monkeypatch.setattr(runner, "HANDLER_SECONDS", 30)  # its own limit is already running
        if during == "the same pass":
            await rig.work("w2", "read_demo")
        await handler(work, token, store)

    async def other(work: Work, token: str, store: Store) -> None:
        await other_done.wait()

    await rig.make(log_check=first, read_demo=other).start()
    if during == "the same pass":
        async with asyncio.timeout(10):
            while (await rig.row())["state"] != "waiting" or (
                await rig.row("w2"))["state"] != "running":
                await asyncio.sleep(0.01)
        await left_nothing(rig, handler)
        other_done.set()
    await rig.settled(1)
    row = await rig.row()
    assert (row["state"], row["error_code"]) == ("waiting", "timeout")
    assert caplog.text.count("was left behind") == 1
    if during == "a later pass":
        await rig.make_due()
        rig.clock.advance(60)
        await rig.settled(2)
        assert (await rig.row())["state"] == "done"
        await left_nothing(rig, handler)


async def owner_can_work(rig: Rig) -> None:
    """Nothing the handler had is still held: not the row, not the validation, not a connection."""
    async with asyncio.timeout(5):
        await record.set_user_agent(rig.pool, "v1", "Acme_Sync", owner=OWNER)
        async with contextlib.AsyncExitStack() as stack:
            for _ in range(rig.pool.max_size):
                conn = await stack.enter_async_context(rig.pool.connection())
                await conn.execute("SELECT 1")


@pytest.mark.parametrize("when", ["time limit", "shutdown"])
async def test_a_handler_stuck_inside_a_write_loses_its_locks(
    rig: Rig, when: str, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    await rig.validation()
    await rig.work()
    inside, let_go, over = asyncio.Event(), asyncio.Event(), asyncio.Event()
    after: list[str] = []

    async def stuck(tx: psycopg.AsyncConnection) -> None:
        await record.raise_alert(tx, "v1-c1", "lapsed")
        inside.set()
        while not let_go.is_set():
            with contextlib.suppress(asyncio.CancelledError):
                await let_go.wait()
        await tx.execute("SELECT 1")
        after.append("wrote")

    async def do(work: Work, token: str, store: Store) -> None:
        try:
            await store(stuck)
        finally:
            over.set()

    if when == "time limit":
        monkeypatch.setattr(runner, "HANDLER_SECONDS", 0.3)
        monkeypatch.setattr(runner, "LIMIT_GRACE_SECONDS", 0.05)
    made = rig.make(do)
    await made.start()
    await inside.wait()
    if when == "time limit":
        await rig.settled(1)
        assert (await rig.row())["error_code"] == "timeout"
    else:
        began = time.monotonic()
        await made.stop()
        assert time.monotonic() - began < runner.STOP_SECONDS
        row = await rig.row()
        assert (row["state"], row["attempt"]) == ("ready", 0)
        assert "did not stop in time" not in caplog.text
    lease = PostgresLeaderLease(rig.dsn, table="validation_leader")
    async with asyncio.timeout(5):  # its transaction held the epoch row too
        await lease.acquire(VALIDATION_ADVISORY_LOCK_KEY, "test")
    await lease.release()
    await owner_can_work(rig)
    let_go.set()
    async with asyncio.timeout(5):
        await over.wait()
    assert after == []
    assert await rig.scalar("SELECT count(*) FROM codaf.validation_alerts") == 0
    await owner_can_work(rig)
    assert rig.pool.get_stats()["returns_bad"] == 1  # replaced once, not again when it woke up


async def test_a_handler_stuck_in_a_running_statement_loses_it_when_the_app_stops(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Stopped during the long grace of the time limit, so that wait must not skip the clean-up."""
    monkeypatch.setattr(runner, "HANDLER_SECONDS", 0.3)
    await rig.validation()
    await rig.work()
    inside, over = asyncio.Event(), asyncio.Event()

    async def stuck(tx: psycopg.AsyncConnection) -> None:
        statement = asyncio.ensure_future(tx.execute("SELECT pg_sleep(60)"))
        inside.set()
        while not statement.done():
            with contextlib.suppress(asyncio.CancelledError):
                await asyncio.wait({statement})
        statement.result()

    async def do(work: Work, token: str, store: Store) -> None:
        try:
            await store(stuck)
        finally:
            over.set()

    made = rig.make(do)
    await made.start()
    await inside.wait()
    await rig.until(lambda: bool(made._left))  # over the limit, and told to stop
    await made.stop()
    async with asyncio.timeout(5):
        await over.wait()
    assert await rig.scalar(
        "SELECT count(*) FROM pg_stat_activity WHERE query LIKE 'SELECT pg_sleep%'"
        " AND state = 'active'") == 0
    assert (await rig.row())["state"] == "ready"
    assert "not ended" not in caplog.text and "did not stop in time" not in caplog.text
    await owner_can_work(rig)


async def test_a_connection_that_was_let_go_meanwhile_is_not_closed(
    rig: Rig, caplog: pytest.LogCaptureFixture
) -> None:
    await rig.validation()
    lease = PostgresLeaderLease(rig.dsn, table="validation_leader")
    fence = runner._Fence(rig.pool, lease, 1)
    store = Store(fence, Work("w1", "log_check", "v1-c1", "v1", OWNER, {}, 0, 0), set(), print)
    async with rig.pool.connection() as conn:
        store._open.add(conn)
        async with conn.lock:
            aborting = asyncio.create_task(store.abort())
            await asyncio.sleep(0.05)
            store._open.discard(conn)
        await aborting
        assert not conn.closed and fence.taken_back == set()
        # One that cannot be had in time is left, and says so once
        store._open.add(conn)
        async with conn.lock:
            await store.abort()
        assert caplog.text.count("was not ended (TimeoutError)") == 1


async def test_a_write_holds_its_row_so_it_cannot_move_on_meanwhile(rig: Rig) -> None:
    await rig.validation()
    await rig.work()
    refused = []

    async def write(tx: psycopg.AsyncConnection) -> None:
        try:
            await rig.conn.execute("SET lock_timeout = '100ms'")
            await rig.conn.execute("UPDATE codaf.validation_work SET state = 'done'")
        except psycopg.errors.LockNotAvailable:
            refused.append("locked")
        finally:
            await rig.conn.execute("RESET lock_timeout")

    async def do(work: Work, token: str, store: Store) -> None:
        await store(write)

    await rig.make(do).start()
    await rig.settled(1)
    assert refused == ["locked"]


async def test_a_row_that_stays_locked_is_a_failed_pass(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(runner, "MOVE_LOCK_SECONDS", 0.1)
    await rig.validation()
    await rig.work()
    async with await psycopg.AsyncConnection.connect(rig.dsn) as other:

        async def do(work: Work, token: str, store: Store) -> None:
            if not rig.clock.now():
                await other.execute("SELECT 1 FROM codaf.validation_work FOR UPDATE")

        await rig.make(do).start()
        await rig.until(lambda: rig.clock.pending == [5])
        await other.rollback()
    rig.clock.advance(5)
    await rig.settled(1)
    assert (await rig.row())["state"] == "done"


async def test_stop_returns_when_the_database_does_not_answer(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(runner, "STOP_SECONDS", 0.2)
    await rig.validation()
    await rig.work()
    inside, let_go = asyncio.Event(), asyncio.Event()

    async def do(work: Work, token: str, store: Store) -> None:
        inside.set()
        await asyncio.Event().wait()

    async def no_answer(_: Any) -> None:
        await let_go.wait()

    made = rig.make(do)
    monkeypatch.setattr(made, "_hand_back", no_answer)
    await made.start()
    await inside.wait()
    async with asyncio.timeout(2):
        await made.stop()
    assert "did not stop in time" in caplog.text
    let_go.set()
    assert made._main is not None
    await asyncio.wait({made._main}, timeout=5)


async def test_a_store_that_was_closed_midway_rolls_back(rig: Rig) -> None:
    await rig.validation()
    await rig.work()

    async def do(work: Work, token: str, store: Store) -> None:
        async def write(tx: Any) -> None:
            await record.raise_alert(tx, work.cycle_id, "lapsed")
            store.close()

        await store(write)

    await rig.make(do).start()
    await rig.settled(1)
    assert await rig.scalar("SELECT count(*) FROM codaf.validation_alerts") == 0


async def test_a_handler_that_hangs_is_stopped(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(runner, "HANDLER_SECONDS", 0.05)
    await rig.validation()
    await rig.work()

    async def do(work: Work, token: str, store: Store) -> None:
        await asyncio.Event().wait()

    await rig.make(do).start()
    await rig.settled(1)
    assert (await rig.row())["error_code"] == "timeout"


async def test_a_temporary_error_is_tried_again_soon_then_later_each_time(rig: Rig) -> None:
    await rig.validation()
    await rig.work()
    await rig.make(raises(*[TemporaryFailure("http_429")] * 5)).start()
    for n, seconds in enumerate((10, 60, 300, 900), start=1):
        await rig.settled(n)
        row = await rig.row()
        minutes = round(seconds / 60)
        assert (row["waiting_for"], row["minutes"], row["retries"]) == ("time", minutes, n)
        assert rig.clock.pending == [about(seconds)]
        await rig.make_due()
        rig.clock.advance(seconds)
    await rig.settled(5)
    row = await rig.row()
    assert (row["state"], row["error_code"]) == ("failed", "http_429")
    assert rig.clock.pending == []


async def test_a_new_answer_resets_the_retries_and_storing_it_again_does_not(rig: Rig) -> None:
    await rig.validation()
    await rig.work(retries=2)

    async def do(work: Work, token: str, store: Store) -> None:
        await answer(store, "a")
        raise TemporaryFailure("http_503")

    await rig.make(do).start()
    await rig.settled(1)
    assert (await rig.row())["retries"] == 1
    await rig.make_due()
    rig.clock.advance(60)
    await rig.settled(2)
    assert (await rig.row())["retries"] == 2


async def test_no_rows_yet_waits_an_hour_and_the_24th_wait_is_the_last(rig: Rig) -> None:
    await rig.validation()
    await rig.work(polls=23, retries=2)

    async def do(work: Work, token: str, store: Store) -> None:
        if not work.last_poll:
            raise NotYet
        await store.observe("a", "log", "x/y", "not_found", {})

    await rig.make(do).start()
    await rig.settled(1)
    row = await rig.row()
    assert (row["waiting_for"], row["minutes"], row["polls"], row["retries"]) == ("time", 60, 24, 0)
    await rig.make_due()
    rig.clock.advance(3600)
    await rig.settled(2)
    assert (await rig.row())["state"] == "done"
    assert await rig.scalar("SELECT observation FROM codaf.validation_observations") == "not_found"


# Every (state, waiting_for) a row can have, and what moves it on: nothing is stranded
WAKES = {
    ("ready", None): "any pass",
    ("running", None): "the next pass, once its process is gone",
    ("waiting", "time"): "the timer",
    ("waiting", "owner"): "a sign-in",
    ("failed", None): "the owner's Check, as a new row",
    ("done", None): None,
    ("cancelled", None): None,
}


async def test_every_state_a_row_can_be_in_has_something_that_moves_it_on(rig: Rig) -> None:
    checks = await (await rig.conn.execute(
        "SELECT string_agg(pg_get_constraintdef(oid), ' ') FROM pg_constraint"
        " WHERE conrelid = 'codaf.validation_work'::regclass AND contype = 'c'"
    )).fetchone()
    assert checks is not None
    states = ("waiting", "ready", "running", "done", "failed", "cancelled")
    assert all(f"'{s}'" in checks[0] for s in states) and {s for s, _ in WAKES} == set(states)

    # A real validation, so that Check has something to create
    vid = await record.create_validation(
        rig.pool, partner_name="Acme", product_name="Sync", launched_by=OWNER)
    await record.set_user_agent(rig.pool, vid, "acme-sync", owner=OWNER)
    cycle = await record.confirm_track(rig.pool, vid, "connected_isv", owner=OWNER)
    await rig.conn.execute("DELETE FROM codaf.validation_work")
    rig.bearer.clear()
    ids = {}
    for n, (state, waits) in enumerate(WAKES):
        ids[state, waits] = f"w{n}"
        await rig.work(
            f"w{n}", cycle_id=cycle, state=state, waiting_for=waits,
            due_at="2100-01-01" if waits == "time" else None,
            leader_epoch=0 if state == "running" else None,
        )

    async def states_now() -> dict[tuple[str, str | None], str]:
        return {key: (await rig.row(i))["state"] for key, i in ids.items()}

    # Signed out: what could run waits for the owner, and nothing else moves
    await rig.make().start()
    await rig.settled(1)
    before = await states_now()
    assert before == {k: k[0] for k in WAKES} | {
        ("ready", None): "waiting", ("running", None): "waiting"}
    rig.bearer.update("token-2")
    await rig.settled(2)
    now = await states_now()
    assert {k for k in WAKES if now[k] != before[k]} == {
        ("ready", None), ("running", None), ("waiting", "owner")}
    await rig.make_due()
    rig.clock.advance(80 * 365 * DAY)
    await rig.settled(3)
    assert (await states_now())["waiting", "time"] == "done"
    created = await record.request_check(rig.pool, vid, owner=OWNER)
    assert created
    rig.runners[0].kick("check")
    await rig.settled(4)
    assert (await rig.row(created[0]))["state"] == "done"


# --- Sign-in ---------------------------------------------------------------------------------


async def test_a_rejected_token_sent_again_starts_nothing_and_a_new_one_does(rig: Rig) -> None:
    await rig.validation()
    await rig.work()
    tokens: list[str] = []

    async def do(work: Work, token: str, store: Store) -> None:
        tokens.append(token)
        if token != "good":
            raise AuthExpired("http_401")

    await rig.make(do).start()
    await rig.settled(1)
    row = await rig.row()
    assert (row["state"], row["waiting_for"]) == ("waiting", "owner")
    for _ in range(3):  # what an open page does with an old token
        rig.bearer.update("token-1")
    await asyncio.sleep(0.05)
    await rig.settled(1)
    assert not rig.bearer.has_valid()

    rig.bearer.update("token-2")
    await rig.settled(2)
    for token in ("token-1", "token-2") * 2:  # two old tabs taking turns
        rig.bearer.update(token)
    await asyncio.sleep(0.05)
    await rig.settled(2)
    rig.bearer.update("good")
    await rig.settled(3)
    assert tokens == ["token-1", "token-2", "good"] and (await rig.row())["state"] == "done"


async def test_a_token_replaced_while_the_old_one_was_refused_is_used(rig: Rig) -> None:
    # Replacing a token that still looks valid is no new sign-in, so no listener would fire
    await rig.validation()
    await rig.work()

    async def do(work: Work, token: str, store: Store) -> None:
        if token == "token-1":
            rig.bearer.update("token-2")
            raise AuthExpired("http_401")

    await rig.make(do).start()
    await rig.settled(2)
    assert (await rig.row())["state"] == "done" and rig.bearer.get() == "token-2"


# --- Crashes, stops and the fence ------------------------------------------------------------


async def test_a_killed_pass_resumes_without_repeating_a_stored_item(rig: Rig) -> None:
    await rig.validation()
    await rig.work()
    asked: list[str] = []
    hang = asyncio.Event()

    async def do(work: Work, token: str, store: Store) -> None:
        for item in ("a", "b", "c"):
            if store.has(item, "log", "2026-12-01/2026-12-14"):
                continue
            asked.append(item)
            if item == "b" and not hang.is_set():
                hang.set()
                await asyncio.Event().wait()
            await answer(store, item)

    first = rig.make(do)
    first._hand_back = _nothing  # type: ignore[method-assign]  # killed: no goodbye
    await first.start()
    await hang.wait()
    await first.stop()
    assert (await rig.row())["state"] == "running"
    await rig.make(do).start()
    await rig.settled(2)
    row = await rig.row()
    # An answer came since, so the crash no longer counts
    assert (row["state"], row["attempt"]) == ("done", 0)
    assert asked == ["a", "b", "b", "c"]
    assert await rig.scalar("SELECT count(*) FROM codaf.validation_observations") == 3


async def _nothing(*_: Any) -> None:
    return None


async def test_a_row_in_its_fifth_crash_gives_up(rig: Rig) -> None:
    await rig.validation()
    await rig.work("w1", state="running", leader_epoch=0, attempt=3)
    await rig.work("w2", state="running", leader_epoch=0, attempt=4)
    await rig.make().start()
    await rig.settled(1)
    assert (await rig.row("w1"))["state"] == "done"
    row = await rig.row("w2")
    assert (row["state"], row["error_code"], row["attempt"]) == ("failed", "gave_up", 5)


async def test_a_clean_stop_gives_its_row_back_and_frees_the_lease(rig: Rig) -> None:
    await rig.validation()
    await rig.work()
    inside = asyncio.Event()

    async def do(work: Work, token: str, store: Store) -> None:
        inside.set()
        await asyncio.Event().wait()

    made = rig.make(do)
    await made.start()
    await inside.wait()
    await made.stop()
    row = await rig.row()
    assert (row["state"], row["attempt"]) == ("ready", 0)
    made.kick("too late")
    rig.bearer.clear()
    rig.bearer.update("token-2")
    await asyncio.sleep(0.05)
    assert rig.passes == 1
    lease = PostgresLeaderLease(rig.dsn, table="validation_leader")
    await lease.acquire(VALIDATION_ADVISORY_LOCK_KEY, "test")
    await lease.release()


@pytest.mark.parametrize("how", ["new epoch", "lost connection"])
async def test_losing_the_lease_in_a_pass_writes_nothing_more(rig: Rig, how: str) -> None:
    await rig.validation()
    await rig.work()
    refused: list[str] = []
    looked = asyncio.Event()

    async def do(work: Work, token: str, store: Store) -> None:
        if refused:
            return
        await looked.wait()
        if how == "new epoch":
            await rig.conn.execute("UPDATE codaf.validation_leader SET epoch = epoch + 1")
        else:
            await rig.conn.execute(
                "SELECT pg_terminate_backend(pid) FROM pg_locks WHERE locktype = 'advisory'"
                " AND objid = %s", (VALIDATION_ADVISORY_LOCK_KEY & 0xFFFFFFFF,))
        try:
            await answer(store, "a")
        except FencingLostError:
            refused.append(work.work_id)  # and a handler that swallows it still cannot finish

    made = rig.make(do)
    claim = made._claim

    async def claimed(fence: Any) -> Any:
        work = await claim(fence)
        if work is None:  # so that the pass does not notice the loss before the handler does
            looked.set()
        return work

    made._claim = claimed  # type: ignore[method-assign]
    await made.start()
    await rig.until(lambda: rig.clock.pending == [5])
    assert refused == ["w1"]
    assert await rig.scalar("SELECT count(*) FROM codaf.validation_observations") == 0
    assert (await rig.row())["state"] == "running"
    rig.clock.advance(5)
    await rig.settled(1)
    row = await rig.row()
    assert (row["state"], row["attempt"]) == ("done", 1)


async def test_work_whose_cycle_ended_or_file_went_stores_nothing(rig: Rig) -> None:
    await rig.validation()
    await rig.work("w1")
    await rig.work("w2")

    async def do(work: Work, token: str, store: Store) -> None:
        # As a send does: the rows that have not started are left as a race could leave them
        await rig.conn.execute("UPDATE codaf.validation_cycles SET sent_at = NOW()")
        await answer(store, "a")

    rig.bearer.clear()
    await rig.make(do).start()
    await rig.settled(1)
    await rig.conn.execute(
        "UPDATE codaf.validation_work SET state = 'waiting', waiting_for = 'time',"
        " due_at = '2100-01-01' WHERE work_id = 'w2'")
    rig.bearer.update("token-2")
    await rig.settled(2)
    await rig.make_due()
    rig.runners[0].kick("test")
    await rig.settled(3)
    assert [w.work_id for w in rig.runs] == ["w1"]
    assert {(await rig.row(i))["state"] for i in ("w1", "w2")} == {"cancelled"}
    assert await rig.scalar("SELECT count(*) FROM codaf.validation_observations") == 0


async def test_a_handler_writes_the_record_through_the_fence_and_what_follows_runs(
    rig: Rig,
) -> None:
    await rig.validation()
    await rig.insert(
        "validation_files", file_id="f1", cycle_id="v1-c1", kind="demo", name="d.mp4",
        size_bytes=1, sha256="a" * 64, volume_path="/Volumes/main/pf/private/f1",
        team_id="default", launched_by=OWNER)
    await rig.work(kind="check_file", input='{"file_id": "f1", "target": "f1"}')
    read: list[Any] = []

    async def check(work: Work, token: str, store: Store) -> None:
        assert await store(
            record.mark_file_checked, work.input["file_id"], media_type="video/mp4", duration_s=9.0)

    async def demo(work: Work, token: str, store: Store) -> None:
        read.append((work.input["file_id"], work.validation_id, work.launched_by))

    await rig.make(check_file=check, read_demo=demo).start()
    await rig.settled(1)
    assert read == [("f1", "v1", OWNER)] and set(rig.changes) == {"v1"}


# --- The two shared files --------------------------------------------------------------------


async def test_the_runner_and_the_worker_never_fence_each_other_out(
    pg_dsn: str, db_conn: psycopg.AsyncConnection
) -> None:
    worker = PostgresLeaderLease(pg_dsn)
    mine = PostgresLeaderLease(pg_dsn, table="validation_leader")
    worker_epoch = await worker.acquire(WORKER_ADVISORY_LOCK_KEY, "worker")
    for want in (1, 2):
        assert await mine.acquire(VALIDATION_ADVISORY_LOCK_KEY, "runner") == want
    async with fenced_tx(db_conn, expected_epoch=worker_epoch):
        pass
    async with fenced_tx(db_conn, expected_epoch=2, table="validation_leader"):
        pass
    with pytest.raises(FencingLostError):
        async with fenced_tx(db_conn, expected_epoch=1, table="validation_leader"):
            pass
    await worker.release()
    # A lock taken on the wrong row would hand out an epoch that fences nothing
    for lease, key in (
        (worker, VALIDATION_ADVISORY_LOCK_KEY), (mine, WORKER_ADVISORY_LOCK_KEY),
        (mine, OMNIGENT_ADVISORY_LOCK_KEY),
    ):
        with pytest.raises(ValueError, match="does not own"):
            await lease.acquire(key, "wrong")
    with pytest.raises(ValueError, match="Unknown leader table"):
        PostgresLeaderLease(pg_dsn, table="runs; DROP TABLE x")  # type: ignore[arg-type]
    await mine.release()


@pytest.mark.parametrize("during", ["acquire", "release"])
async def test_a_lease_cancelled_midway_leaves_no_connection_with_the_lock(
    pg_dsn: str, db_conn: psycopg.AsyncConnection, during: str
) -> None:
    lease = PostgresLeaderLease(pg_dsn)
    key = WORKER_ADVISORY_LOCK_KEY
    made: list[psycopg.AsyncConnection] = []
    connect = psycopg.AsyncConnection.connect

    async def kept(*args: Any, **kwargs: Any) -> psycopg.AsyncConnection:
        made.append(await connect(*args, **kwargs))
        return made[-1]

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(psycopg.AsyncConnection, "connect", kept)
        if during == "acquire":  # it has the lock and waits for the epoch row
            async with db_conn.transaction():
                await db_conn.execute("SELECT 1 FROM codaf.leader FOR UPDATE")
                with pytest.raises(TimeoutError):
                    async with asyncio.timeout(0.3):
                        await lease.acquire(key, "cancelled")
        else:
            await lease.acquire(key, "cancelled")
            async with made[0].lock:  # another statement is still using it
                with pytest.raises(TimeoutError):
                    async with asyncio.timeout(0.1):
                        await lease.release()
    assert [conn.closed for conn in made] == [True]
    await lease.acquire(key, "next")
    await lease.release()


def test_clearing_a_refused_token_keeps_a_newer_one() -> None:
    cache, told = OboTokenCache(), []
    cache.add_listener(lambda: told.append(cache.get()))
    cache.update("old")
    cache.update("new")
    cache.clear("old")
    cache.update("old")
    assert cache.get() == "new" and told == ["old"]
    cache.clear("new")
    cache.update("new")
    assert cache.get() is None and told == ["old"]
    assert not any(t in repr(vars(cache)) for t in ("'old'", "'new'"))
    cache.update("next")
    cache.clear()  # a plain clear says nothing about the token
    cache.update("next")
    assert told == ["old", "next", "next"]


# --- What a renewal found to be different ----------------------------------------------------

ITEM = "connected.uc.namespace"


@pytest.mark.parametrize("code", ["no_running_warehouse", "warehouse_not_running", "http_503"])
async def test_only_a_missing_warehouse_stays_named_while_it_is_tried_again(
    rig: Rig, code: str
) -> None:
    """The package says it, and must not change with each try (#480)."""
    await rig.validation()
    await rig.work()
    seen = []

    async def do(work: Work, token: str, store: Store) -> None:
        seen.append((await rig.row())["error_code"])
        if len(seen) < 3:
            raise TemporaryFailure(code)

    await rig.make(do).start()
    for n in range(1, 4):
        await rig.settled(n)
        if n < 3:
            await rig.make_due()
            rig.runners[0].kick("test")
    kept = None if code == "http_503" else code
    assert seen == [None, kept, kept]
    assert (await rig.row())["error_code"] is None  # once the search worked


class Renewal:
    """A validation whose package was sent with these statuses, and its renewal, now open."""

    def __init__(self, rig: Rig) -> None:
        self.rig, self.vid, self.cycle, self.passes = rig, "", "", 0
        self.answers: dict[str, list[tuple[str, str]]] = {}
        self.error: Exception | None = None

    async def open(self, *, answered: bool = True, **before: str) -> None:
        """``answered``: the partner said that the product touches data, so ``ITEM`` applies."""
        rig = self.rig
        self.vid = await record.create_validation(
            rig.pool, partner_name="Acme", product_name="Sync", launched_by=OWNER)
        cycle = await record.confirm_track(rig.pool, self.vid, "connected_isv", owner=OWNER)
        if answered:
            await record.set_fact(rig.pool, self.vid, "touches_data", True, owner=OWNER)
        items = [{"id": i.replace("__", "."), "status": status} for i, status in before.items()]
        await rig.insert(
            "validation_packages", package_id="p1", cycle_id=cycle, state="written",
            manifest=json.dumps({"items": items}), manifest_sha256="a" * 64, zip_sha256="a" * 64,
            approved_at="2026-01-01", written_at="2026-01-01",
            outbox_path="/Volumes/main/pf/outbox/p1.zip", team_id="default", launched_by=OWNER)
        await record.mark_sent(rig.pool, cycle, owner=OWNER)
        await rig.conn.execute("UPDATE codaf.validations SET next_check_at = NOW()")
        rig.make(self.read)
        await rig.runners[0].start()
        await self.settle()
        self.cycle = (await self.now()).cycle["cycle_id"]
        for fid in ("f1", "f2"):
            await rig.insert(
                "validation_files", file_id=fid, cycle_id=self.cycle, kind="demo", name="d.mp4",
                size_bytes=1, sha256=fid[1] * 64, volume_path=f"/Volumes/main/pf/private/{fid}",
                state="checked", checked_at="2026-01-01", team_id="default", launched_by=OWNER)

    async def read(self, work: Work, token: str, store: Store) -> None:
        for item, said in self.answers[work.work_id]:
            await store.observe(item, "demo", work.input["file_id"], said, {})
        if self.error is not None:
            raise self.error

    async def settle(self) -> None:
        self.passes += 1
        await self.rig.settled(self.passes)

    async def answer(
        self, work_id: str, *answers: tuple[str, str], file_id: str = "f1", wanted: str = ITEM
    ) -> None:
        self.answers[work_id] = list(answers)
        await self.rig.work(
            work_id, "read_demo", cycle_id=self.cycle,
            input=json.dumps({"target": work_id, "file_id": file_id, "item_ids": [wanted]}))
        self.rig.runners[0].kick("test")
        await self.settle()

    async def now(self) -> record.Snapshot:
        return await record.get_validation(self.rig.pool, self.vid, owner=OWNER)

    async def alerts(self) -> list[tuple[str, str | None]]:
        cur = await self.rig.conn.execute(
            "SELECT kind, item_id FROM codaf.validation_alerts"
            " WHERE kind <> 'renewal_started' ORDER BY alert_id")
        return await cur.fetchall()


@pytest.fixture
def renewal(rig: Rig) -> Renewal:
    return Renewal(rig)


VERIFIED = {"connected__uc__namespace": "verified", "connected__docs": "verified"}


async def test_an_item_the_evidence_now_speaks_against_is_told_once(renewal: Renewal) -> None:
    await renewal.open(**VERIFIED)
    changes = len(renewal.rig.changes)
    await renewal.answer("w1", (ITEM, "contradicts"))
    assert await renewal.alerts() == [("no_longer_compliant", ITEM)]
    assert len(renewal.rig.changes) > changes
    await record.mark_alert_seen(
        renewal.rig.pool, renewal.vid, (await renewal.now()).alerts[-1]["alert_id"], owner=OWNER)
    await renewal.answer("w2", (ITEM, "contradicts"), file_id="f2")
    assert await renewal.alerts() == [("no_longer_compliant", ITEM)]


@pytest.mark.parametrize("applies", [True, False])
async def test_an_item_nobody_said_applies_no_longer_holds_only_after_a_yes(
    renewal: Renewal, applies: bool
) -> None:
    await renewal.open(answered=False, **VERIFIED)
    await renewal.answer("w1", (ITEM, "contradicts"))
    assert await renewal.alerts() == []
    await record.set_fact(
        renewal.rig.pool, renewal.vid, "touches_data", applies, "It does not", owner=OWNER)
    renewal.rig.runners[0].kick("test")  # as the route does after an answer
    await renewal.settle()
    assert await renewal.alerts() == ([("no_longer_compliant", ITEM)] if applies else [])


@pytest.mark.parametrize("before", ["failed", "conflict", None])
async def test_an_item_that_was_already_bad_or_is_new_did_not_change(
    renewal: Renewal, before: str | None
) -> None:
    await renewal.open(**({"connected__uc__namespace": before} if before else {}))
    await renewal.answer("w1", (ITEM, "contradicts"))
    assert await renewal.alerts() == []


async def test_evidence_that_no_longer_shows_an_item_asks_for_new(renewal: Renewal) -> None:
    await renewal.open(**VERIFIED)
    await renewal.answer("w1", (ITEM, "not_found"))
    # Only what was looked for: nobody has read anything about the other item yet
    assert await renewal.alerts() == [("needs_new_evidence", ITEM)]
    renewal.rig.runners[0].kick("test")
    await renewal.settle()
    assert await renewal.alerts() == [("needs_new_evidence", ITEM)]


@pytest.mark.parametrize("answers", [[], [(ITEM, "unusable")]], ids=["none", "unusable"])
async def test_no_answer_or_an_unusable_one_asks_for_nothing(
    renewal: Renewal, answers: list[tuple[str, str]]
) -> None:
    await renewal.open(**VERIFIED)
    await renewal.answer("w1", *answers)
    assert (await renewal.rig.row("w1"))["state"] == "done" and await renewal.alerts() == []


async def test_nothing_needs_new_evidence_before_the_demo_was_shown(renewal: Renewal) -> None:
    """The logs and the code are looked at as soon as the date comes (#531). What they do not show,
    the demo may, once it is here and its points are answered."""
    await renewal.open(**VERIFIED)
    files = "UPDATE codaf.validation_files SET state = %s"
    await renewal.rig.conn.execute(files, ("received",))
    await renewal.answer("w1", (ITEM, "not_found"))
    assert not await runner._alert_on_changes(renewal.rig.conn, renewal.vid, OWNER)
    await renewal.rig.conn.execute(files, ("checked",))
    await renewal.rig.insert(
        "validation_points", point_id="p1", cycle_id=renewal.cycle, title="It syncs",
        source="demo", file_id="f1", start_s=1, state="proposed", team_id="default",
        launched_by=OWNER)
    assert not await runner._alert_on_changes(renewal.rig.conn, renewal.vid, OWNER)
    await record.update_point(
        renewal.rig.pool, renewal.vid, "p1", state="dismissed", owner=OWNER)
    await renewal.rig.conn.execute("DELETE FROM codaf.validation_work WHERE state = 'ready'")
    assert await runner._alert_on_changes(renewal.rig.conn, renewal.vid, OWNER)


async def test_an_item_that_was_not_verified_before_asks_for_nothing(renewal: Renewal) -> None:
    await renewal.open(connected__uc__namespace="partly")
    await renewal.answer("w1", (ITEM, "not_found"))
    assert await renewal.alerts() == []


@pytest.mark.parametrize("error", [NotYet(), PermanentFailure("http_400")], ids=["waits", "failed"])
async def test_an_item_another_reader_still_owes_waits_for_it(
    renewal: Renewal, error: Exception
) -> None:
    await renewal.open(**VERIFIED)
    renewal.error = error
    await renewal.answer("w1", file_id="f2")
    renewal.error = None
    await renewal.answer("w2", (ITEM, "not_found"))
    assert await renewal.alerts() == []
    # Its answer comes: now every reader has looked
    renewal.answers["w1"] = [(ITEM, "not_found")]
    await renewal.rig.conn.execute(
        "UPDATE codaf.validation_work SET state = 'ready', waiting_for = NULL, due_at = NULL"
        " WHERE work_id = 'w1'")
    renewal.rig.runners[0].kick("test")
    await renewal.settle()
    assert await renewal.alerts() == [("needs_new_evidence", ITEM)]


async def test_a_failed_reader_of_a_removed_file_holds_nothing_back(renewal: Renewal) -> None:
    await renewal.open(**VERIFIED)
    renewal.error = PermanentFailure("http_400")
    await renewal.answer("w1", file_id="f2")
    renewal.error = None
    await record.remove_file(renewal.rig.pool, renewal.vid, "f2", owner=OWNER)
    await renewal.answer("w2", (ITEM, "not_found"))
    assert await renewal.alerts() == [("needs_new_evidence", ITEM)]


@pytest.mark.parametrize(
    ("kind", "read", "changed_to"),
    [
        ("log_check", {"user_agent": "Acme_Sync"}, "UPDATE codaf.validations"
         " SET user_agent_product = 'Acme_Two'"),
        ("repo_review", {"repo": "acme/sync", "file_id": None, "commit_sha": "a" * 40},
         "UPDATE codaf.validation_cycles SET repo = 'acme/other'"),
        ("repo_review", {"repo": "acme/sync", "file_id": None, "commit_sha": "a" * 40},
         "UPDATE codaf.validation_cycles SET commit_sha = repeat('b', 40)"),
    ],
    ids=["user agent", "repo", "commit"],
)
async def test_a_failed_reader_owes_nothing_once_what_it_read_was_replaced(
    renewal: Renewal, kind: str, read: dict[str, Any], changed_to: str
) -> None:
    await renewal.open(**VERIFIED)
    conn = renewal.rig.conn
    await conn.execute("UPDATE codaf.validations SET user_agent_product = 'Acme_Sync'")
    await conn.execute(
        "UPDATE codaf.validation_cycles SET repo = 'acme/sync', commit_sha = repeat('a', 40)")
    await renewal.rig.work(
        "w1", kind, cycle_id=renewal.cycle, state="failed", error_code="http_400",
        input=json.dumps({"target": "w1", "item_ids": [ITEM], **read}))
    assert runner._unsettled_items(await renewal.now()) == {ITEM}
    await conn.execute(changed_to)  # type: ignore[arg-type]
    assert runner._unsettled_items(await renewal.now()) == set()


async def test_work_that_is_about_to_run_holds_the_question_for_new_evidence(
    renewal: Renewal,
) -> None:
    await renewal.open(**VERIFIED)
    await renewal.answer("w1")
    await renewal.rig.work("w2", "read_demo", cycle_id=renewal.cycle)  # added, not run yet
    await record.add_observation(
        renewal.rig.pool, cycle_id=renewal.cycle, work_id="w1", item_id=ITEM, source="demo",
        subject="f1", observation="not_found", evidence={})
    assert not await runner._alert_on_changes(renewal.rig.conn, renewal.vid, OWNER)
    await renewal.rig.conn.execute("DELETE FROM codaf.validation_work WHERE work_id = 'w2'")
    assert await runner._alert_on_changes(renewal.rig.conn, renewal.vid, OWNER)


async def test_a_renewal_that_cannot_be_compared_stops_nothing(renewal: Renewal) -> None:
    await renewal.open(**VERIFIED)
    await renewal.rig.conn.execute("UPDATE codaf.validation_packages SET manifest = '{}'")
    await renewal.answer("w1", (ITEM, "contradicts"))
    assert (await renewal.rig.row("w1"))["state"] == "done" and await renewal.alerts() == []
    await renewal.rig.conn.execute("DELETE FROM codaf.validation_packages")
    renewal.rig.runners[0].kick("test")
    await renewal.settle()
    assert await renewal.alerts() == []
