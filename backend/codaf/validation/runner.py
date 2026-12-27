"""Background work for validations, only when there is a reason (#377).

``ValidationRunner`` runs the rows of ``codaf.validation_work``. It has no interval: a pass starts
from ``kick(reason)``, from one in-memory timer set for the earliest stored date, or once at boot.
Between passes it holds no lease and no connection, so an idle app sends the database nothing.

What each row state waits for:

- ``ready``: the pass that is running, or the kick its creator sends after committing.
- ``running``: its handler. If the app dies, the next pass takes it back (its epoch is not ours).
- ``waiting`` for ``time``: the timer. ``waiting`` for ``owner``: a new sign-in (the token cache's
  listener). Any other pass wakes both too, when they are due.
- ``failed``: the owner's Check, which creates a new row. ``done``, ``cancelled``: nothing.

One process at a time makes a pass: it holds an advisory lock, and every write first checks the
epoch of ``codaf.validation_leader`` in the same transaction.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import socket
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Any, Concatenate, Final, ParamSpec, Protocol, TypeVar

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from codaf.db.leader import (
    VALIDATION_ADVISORY_LOCK_KEY,
    DsnSource,
    FencingLostError,
    LeaderAcquisitionError,
    LeaderTable,
    PostgresLeaderLease,
    fenced_tx,
)
from codaf.terminal.bearer_sidecar import OboTokenCache
from codaf.validation import record
from codaf.validation.gateway import AuthExpired, GatewayError, TemporaryFailure

logger = logging.getLogger(__name__)

Row = dict[str, Any]
P = ParamSpec("P")
R = TypeVar("R")

_TABLE: Final[LeaderTable] = "validation_leader"
AT_ONCE = 2
MAX_ATTEMPTS = 5  # crashes one row may be part of
MAX_POLLS = 24
POLL_SECONDS = 3600.0
RETRY_SECONDS = (60.0, 300.0, 900.0)  # a row's temporary errors
PASS_RETRY_SECONDS = (5.0, 30.0, 120.0)  # a pass that ended in an error, such as a lost database
LEASE_RETRY_SECONDS = 30.0  # another process holds the lease, as in a redeploy
LEASE_RETRIES = 10
# A handler that hangs would hold up every other row. What it stored so far is kept.
HANDLER_SECONDS = 1800.0
# A date the database says is not quite due yet must not be asked about in a tight loop
MIN_TIMER_SECONDS = 1.0

# Whether a row's work still counts: its cycle is open, and the file it reads was not withdrawn
_LIVE = """(c.sent_at IS NULL AND c.closed_at IS NULL AND NOT EXISTS (
    SELECT 1 FROM codaf.validation_files f
    WHERE f.file_id = w.input ->> 'file_id' AND f.state IN ('removed', 'rejected')))"""

# Validations whose last sent cycle still has to be marked as lapsed one day
_SENT = """codaf.validations v JOIN LATERAL (
    SELECT cycle_id FROM codaf.validation_cycles
    WHERE validation_id = v.validation_id AND sent_at IS NOT NULL ORDER BY number DESC LIMIT 1
  ) c ON TRUE
  WHERE NOT EXISTS (SELECT 1 FROM codaf.validation_alerts a
                    WHERE a.cycle_id = c.cycle_id AND a.kind = 'lapsed')"""


class NotYet(Exception):
    """A handler looked and there is nothing to read yet: look again in an hour.

    At ``Work.last_poll`` a handler stores what it has (``not_found``) instead of raising this.
    """


class WorkEnded(Exception):
    """Raised by ``Store``: the cycle was sent or closed, or the file removed, meanwhile."""


@dataclass(frozen=True, slots=True)
class Work:
    """One row of ``validation_work``, as its handler sees it."""

    work_id: str
    kind: str
    cycle_id: str
    validation_id: str
    launched_by: str
    input: Mapping[str, Any]
    polls: int
    retries: int

    @property
    def last_poll(self) -> bool:
        return self.polls >= MAX_POLLS


class Clock(Protocol):
    async def sleep(self, seconds: float) -> None: ...


class _RealClock:
    async def sleep(self, seconds: float) -> None:
        await asyncio.sleep(seconds)


@dataclass(frozen=True, slots=True)
class _Fence:
    """This pass's right to write. It ends with the lock's connection or with a newer epoch."""

    pool: AsyncConnectionPool[Any]
    lease: PostgresLeaderLease
    epoch: int

    @contextlib.asynccontextmanager
    async def tx(self) -> AsyncIterator[psycopg.AsyncConnection]:
        if not await self.lease.is_alive():
            raise FencingLostError("The validation runner's lock connection is gone")
        async with (
            self.pool.connection() as conn,
            fenced_tx(conn, expected_epoch=self.epoch, table=_TABLE) as tx,
        ):
            yield tx


async def _rows(conn: psycopg.AsyncConnection, query: str, *args: Any) -> list[Row]:
    async with conn.cursor(row_factory=dict_row) as cur:
        await cur.execute(query, args)  # type: ignore[arg-type]
        return await cur.fetchall() if cur.description else []


class Store:
    """How a handler writes. Each call is one fenced transaction, and only while the work counts.

    ``await store(record.mark_file_checked, file_id, media_type=...)`` runs a function of
    ``record`` in it. ``observe`` stores one checklist item's answer. Call it as soon as there is
    one, and skip every item that ``has`` one: that is what a crash or a retry resumes from.
    """

    def __init__(
        self, fence: _Fence, work: Work, seen: set[tuple[str, str, str]],
        changed: Callable[[str], None],
    ) -> None:
        self._fence = fence
        self._work = work
        self._seen = seen
        self._changed = changed
        self.retries = work.retries

    def has(self, item_id: str, source: str, subject: str) -> bool:
        return (item_id, source, subject) in self._seen

    async def __call__(
        self,
        write: Callable[Concatenate[Any, P], Awaitable[R]],
        *args: P.args,
        **kwargs: P.kwargs,
    ) -> R:
        async with self._tx() as tx:
            result = await write(tx, *args, **kwargs)
        self._changed(self._work.validation_id)
        return result

    async def observe(
        self, item_id: str, source: str, subject: str, observation: str,
        evidence: Mapping[str, Any],
    ) -> None:
        if self.has(item_id, source, subject):
            return
        async with self._tx() as tx:
            await record.add_observation(
                tx, cycle_id=self._work.cycle_id, work_id=self._work.work_id, item_id=item_id,
                source=source, subject=subject, observation=observation, evidence=evidence,
            )
            # Only a new answer resets the count. Resetting on any write would let a handler that
            # writes and then fails, every time, be retried for ever.
            await tx.execute(
                "UPDATE codaf.validation_work SET retries = 0, updated_at = NOW()"
                " WHERE work_id = %s",
                (self._work.work_id,),
            )
        self.retries = 0
        self._seen.add((item_id, source, subject))
        self._changed(self._work.validation_id)

    @contextlib.asynccontextmanager
    async def _tx(self) -> AsyncIterator[psycopg.AsyncConnection]:
        async with self._fence.tx() as tx:
            # Locked before it is read, so it cannot be sent or closed until this commits
            await tx.execute(
                "SELECT 1 FROM codaf.validations WHERE validation_id = %s FOR NO KEY UPDATE",
                (self._work.validation_id,),
            )
            live = await _rows(
                tx,
                "SELECT 1 FROM codaf.validation_work w"  # noqa: S608 - a constant
                " JOIN codaf.validation_cycles c USING (cycle_id)"
                " WHERE w.work_id = %s AND w.state = 'running' AND w.leader_epoch = %s"
                f" AND {_LIVE}",
                self._work.work_id, self._fence.epoch,
            )
            if not live:
                raise WorkEnded
            yield tx


# ``str`` is the owner's token: held in memory for this call only, never stored or logged.
# Raise the classes of ``validation.gateway`` for a failed call: they decide what happens next.
Handler = Callable[[Work, str, Store], Awaitable[None]]


class ValidationRunner:
    """``start`` it once, ``kick`` it whenever there may be something to do, ``stop`` it at exit.

    ``handlers`` maps a work kind to its reader. ``on_change`` gets a validation's id after each
    committed change to it; it must not block.
    """

    def __init__(
        self,
        db: AsyncConnectionPool[Any],
        lease_dsn: DsnSource,
        handlers: Mapping[str, Handler],
        *,
        on_change: Callable[[str], None],
        bearer: OboTokenCache,
        clock: Clock | None = None,
    ) -> None:
        self._db = db
        self._lease_dsn = lease_dsn
        self._handlers = handlers
        self._on_change = on_change
        self._bearer = bearer
        self._clock: Clock = clock or _RealClock()
        self._holder = f"validation-runner-{socket.gethostname()}-{os.getpid()}"
        self._wake = asyncio.Event()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._main: asyncio.Task[None] | None = None
        self._timer: asyncio.Task[None] | None = None

    # --- When a pass starts ---------------------------------------------------------------------

    async def start(self) -> None:
        """Start listening for reasons. The first one is that the app started."""
        if self._main is not None:
            raise RuntimeError("A ValidationRunner starts once")
        self._loop = asyncio.get_running_loop()
        self._bearer.add_listener(lambda: self.kick("owner signed in"))
        self._main = asyncio.create_task(self._run(), name="validation-runner")
        self.kick("boot")

    def kick(self, reason: str) -> None:
        """Ask for a pass, from any thread. During a pass, any number of these is one more pass."""
        if self._loop is None:
            return  # not started, or stopped: the pass at boot finds everything
        logger.info("validation work: %s", reason)
        with contextlib.suppress(RuntimeError):  # the loop closed first
            self._loop.call_soon_threadsafe(self._wake.set)

    async def stop(self) -> None:
        """Stop now. Work in progress goes back to ``ready`` for the next start."""
        self._loop = None
        tasks = [t for t in (self._timer, self._main) if t is not None]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def _run(self) -> None:
        while True:
            await self._wake.wait()
            await self._settle()

    async def _settle(self) -> None:
        """Make a pass, and again if it could not finish. A kick while it waits starts afresh."""
        errors = held = 0
        while True:
            self._wake.clear()
            try:
                next_date = await self._pass()
            except LeaderAcquisitionError:
                held += 1
                if held > LEASE_RETRIES:
                    logger.warning("validation work: another process kept the lease")
                    return
                delay = LEASE_RETRY_SECONDS
            except Exception as exc:  # noqa: BLE001 - the timer keeps its last date
                # The type only: a database error can quote a row
                logger.warning("validation work: a pass failed (%s)", type(exc).__name__)
                if errors == len(PASS_RETRY_SECONDS):
                    return
                delay = PASS_RETRY_SECONDS[errors]
                errors += 1
            else:
                self._arm(next_date)
                return
            if await self._kicked_within(delay):
                return

    async def _kicked_within(self, seconds: float) -> bool:
        waits = [
            asyncio.ensure_future(self._clock.sleep(seconds)),
            asyncio.ensure_future(self._wake.wait()),
        ]
        try:
            await asyncio.wait(waits, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for wait in waits:
                wait.cancel()
        return self._wake.is_set()

    def _arm(self, seconds: float | None) -> None:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None
        if seconds is not None:
            self._timer = asyncio.create_task(self._fire(max(seconds, MIN_TIMER_SECONDS)))

    async def _fire(self, seconds: float) -> None:
        await self._clock.sleep(seconds)
        self.kick("a date came")

    # --- A pass ---------------------------------------------------------------------------------

    async def _pass(self) -> float | None:
        """Do everything there is to do now; returns the seconds until the next stored date."""
        lease = PostgresLeaderLease(self._lease_dsn, table=_TABLE)
        epoch = await lease.acquire(VALIDATION_ADVISORY_LOCK_KEY, self._holder)
        fence = _Fence(self._db, lease, epoch)
        try:
            await self._reclaim_and_wake(fence)
            await self._run_ready(fence)
            # After the rows, so that a date that cannot be handled never holds up the work
            await self._keep_dates(fence)
            return await self._next_date(fence)
        except asyncio.CancelledError:
            await self._hand_back(fence)
            raise
        finally:
            await lease.release()

    async def _reclaim_and_wake(self, fence: _Fence) -> None:
        async with fence.tx() as tx:
            gave_up = await _rows(
                tx,
                """
                WITH taken AS (
                  UPDATE codaf.validation_work SET attempt = attempt + 1, leader_epoch = NULL,
                    state = CASE WHEN attempt + 1 >= %s THEN 'failed' ELSE 'ready' END,
                    error_code = CASE WHEN attempt + 1 >= %s THEN 'gave_up' END,
                    updated_at = NOW()
                  WHERE state = 'running' AND leader_epoch <> %s
                  RETURNING cycle_id, state)
                SELECT DISTINCT c.validation_id FROM taken
                JOIN codaf.validation_cycles c USING (cycle_id) WHERE taken.state = 'failed'
                """,
                MAX_ATTEMPTS, MAX_ATTEMPTS, fence.epoch,
            )
            await tx.execute(
                "UPDATE codaf.validation_work SET state = 'ready', waiting_for = NULL,"
                " due_at = NULL, updated_at = NOW() WHERE state = 'waiting' AND"
                " ((waiting_for = 'time' AND due_at <= NOW()) OR (waiting_for = 'owner' AND %s))",
                (self._bearer.has_valid(),),
            )
        for row in gave_up:
            self._changed(row["validation_id"])

    async def _run_ready(self, fence: _Fence) -> None:
        running: set[asyncio.Task[None]] = set()
        try:
            while True:
                while len(running) < AT_ONCE and (work := await self._claim(fence)) is not None:
                    running.add(asyncio.create_task(self._run_row(fence, work)))
                if not running:
                    return
                done, running = await asyncio.wait(
                    running, return_when=asyncio.FIRST_COMPLETED
                )
                for task in done:
                    task.result()
        finally:
            for task in running:
                task.cancel()
            await asyncio.gather(*running, return_exceptions=True)

    async def _claim(self, fence: _Fence) -> Work | None:
        """Take the oldest ready row; one whose work no longer counts is cancelled instead."""
        while True:
            async with fence.tx() as tx:
                rows = await _rows(
                    tx,
                    f"""
                    UPDATE codaf.validation_work w
                    SET state = CASE WHEN {_LIVE} THEN 'running' ELSE 'cancelled' END,
                        leader_epoch = %s, error_code = NULL, updated_at = NOW()
                    FROM codaf.validation_cycles c
                    WHERE c.cycle_id = w.cycle_id AND w.work_id = (
                      SELECT work_id FROM codaf.validation_work WHERE state = 'ready'
                      ORDER BY created_at, work_id LIMIT 1 FOR UPDATE SKIP LOCKED)
                    RETURNING w.*, c.validation_id
                    """,  # noqa: S608 - a constant
                    fence.epoch,
                )
            if not rows:
                return None
            row = rows[0]
            self._changed(row["validation_id"])
            if row["state"] == "running":
                return Work(**{name: row[name] for name in Work.__dataclass_fields__})

    async def _run_row(self, fence: _Fence, work: Work) -> None:
        """Run one row to its next state. Only a fault of the pass itself is raised."""
        token = self._bearer.get()
        if token is None:
            await self._move(fence, work, "waiting", waiting_for="owner")
            return
        handler = self._handlers.get(work.kind)
        if handler is None:
            await self._move(fence, work, "failed", error="no_reader")
            return
        async with fence.tx() as tx:
            seen = await _rows(
                tx,
                "SELECT item_id, source, subject FROM codaf.validation_observations"
                " WHERE work_id = %s",
                work.work_id,
            )
        store = Store(
            fence, work, {(o["item_id"], o["source"], o["subject"]) for o in seen}, self._changed
        )
        try:
            async with asyncio.timeout(HANDLER_SECONDS):
                await handler(work, token, store)
        except NotYet:
            if work.last_poll:
                await self._move(fence, work, "failed", error="no_rows")
            else:
                await self._move(
                    fence, work, "waiting", waiting_for="time", seconds=POLL_SECONDS,
                    polls=work.polls + 1, retries=0,
                )
        except AuthExpired as exc:
            self._bearer.clear(token)
            await self._move(fence, work, "waiting", waiting_for="owner", error=exc.code)
            if self._bearer.has_valid():
                # A newer token came while this ran. It was no new sign-in, so nobody was told.
                self.kick("a newer sign-in is there")
        except TemporaryFailure as exc:
            await self._try_later(fence, work, store.retries, exc.code)
        except TimeoutError:
            await self._try_later(fence, work, store.retries, "timeout")
        except asyncio.CancelledError:
            task = asyncio.current_task()
            if task is None or task.cancelling():
                raise
            # Something inside the handler was cancelled, not this pass
            await self._try_later(fence, work, store.retries, "interrupted")
        except WorkEnded:
            await self._move(fence, work, "cancelled")
        except (FencingLostError, psycopg.OperationalError, psycopg.InterfaceError):
            raise  # nothing to do with the row: the next pass takes it back
        except (GatewayError, record.RecordError) as exc:
            await self._move(fence, work, "failed", error=exc.code)
        except Exception as exc:  # noqa: BLE001 - a bug in one reader ends one row
            # The type only: the message can quote a file, a reply or a header
            logger.error("validation %s failed (%s)", work.kind, type(exc).__name__)
            await self._move(fence, work, "failed", error="reader_error")
        else:
            await self._move(fence, work, "done")

    async def _try_later(self, fence: _Fence, work: Work, retries: int, code: str) -> None:
        if retries >= len(RETRY_SECONDS):
            await self._move(fence, work, "failed", error=code)
        else:
            await self._move(
                fence, work, "waiting", waiting_for="time", seconds=RETRY_SECONDS[retries],
                error=code, retries=retries + 1,
            )

    async def _move(
        self,
        fence: _Fence,
        work: Work,
        state: str,
        *,
        waiting_for: str | None = None,
        seconds: float | None = None,
        error: str | None = None,
        polls: int | None = None,
        retries: int | None = None,
    ) -> None:
        async with fence.tx() as tx:
            await tx.execute(
                "UPDATE codaf.validation_work SET state = %s, waiting_for = %s,"
                " due_at = NOW() + make_interval(secs => %s), error_code = %s,"
                " polls = COALESCE(%s, polls), retries = COALESCE(%s, retries),"
                " leader_epoch = NULL, updated_at = NOW() WHERE work_id = %s AND state = 'running'"
                " AND leader_epoch = %s",
                (state, waiting_for, seconds, error, polls, retries, work.work_id, fence.epoch),
            )
        self._changed(work.validation_id)

    async def _hand_back(self, fence: _Fence) -> None:
        """The app is stopping: its rows are ready again, and it does not count as a crash."""
        with contextlib.suppress(Exception):
            async with asyncio.timeout(5), fence.tx() as tx:
                await tx.execute(
                    "UPDATE codaf.validation_work SET state = 'ready', leader_epoch = NULL,"
                    " updated_at = NOW() WHERE state = 'running' AND leader_epoch = %s",
                    (fence.epoch,),
                )

    # --- Dates ----------------------------------------------------------------------------------

    async def _keep_dates(self, fence: _Fence) -> None:
        """Open the renewals that are due, and mark what lapsed. Each happens once."""
        async with fence.tx() as tx:
            due = await _rows(
                tx, "SELECT validation_id FROM codaf.validations WHERE next_check_at <= NOW()"
            )
            for row in due:
                await record.open_renewal(tx, row["validation_id"])
            # Locked, so a package sent at this moment moves the date first
            lapsed = await _rows(
                tx,
                f"SELECT v.validation_id, c.cycle_id FROM {_SENT}"  # noqa: S608 - a constant
                " AND v.valid_until <= NOW() FOR NO KEY UPDATE OF v",
            )
            for row in lapsed:
                await record.raise_alert(tx, row["cycle_id"], "lapsed")
        for row in (*due, *lapsed):
            self._changed(row["validation_id"])

    async def _next_date(self, fence: _Fence) -> float | None:
        """Seconds until the earliest date, by the database's clock: it also decides what is due."""
        async with fence.tx() as tx:
            rows = await _rows(
                tx,
                f"""
                SELECT EXTRACT(EPOCH FROM LEAST(
                  (SELECT min(due_at) FROM codaf.validation_work
                   WHERE state = 'waiting' AND waiting_for = 'time'),
                  (SELECT min(next_check_at) FROM codaf.validations),
                  (SELECT min(v.valid_until) FROM {_SENT})) - NOW()) AS seconds
                """,  # noqa: S608 - a constant
            )
        seconds = rows[0]["seconds"]
        return None if seconds is None else float(seconds)

    def _changed(self, validation_id: str) -> None:
        with contextlib.suppress(Exception):
            self._on_change(validation_id)
