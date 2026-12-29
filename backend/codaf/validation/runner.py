"""Background work for validations, only when there is a reason (#377).

``ValidationRunner`` runs the rows of ``codaf.validation_work``. It has no interval: a pass starts
from ``kick(reason)``, from one in-memory timer set for the earliest stored date, or once at boot.
Between passes it holds no lease and no connection, so an idle app sends the database nothing.
A pass that could not finish always leaves a timer: a row may be ready or running (#446).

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
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Coroutine, Mapping
from dataclasses import dataclass, field
from typing import Any, Concatenate, Final, ParamSpec, Protocol, TypeVar

import psycopg
from psycopg.pq import TransactionStatus
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from codaf.auth.obo_cache import OboTokenCache
from codaf.db.leader import (
    VALIDATION_ADVISORY_LOCK_KEY,
    DsnSource,
    FencingLostError,
    LeaderAcquisitionError,
    LeaderTable,
    PostgresLeaderLease,
    fenced_tx,
)
from codaf.validation import record
from codaf.validation.gateway import AccessDenied, AuthExpired, GatewayError, TemporaryFailure
from codaf.validation.status import ItemResult, Observation, _is_current

logger = logging.getLogger(__name__)

Row = dict[str, Any]
P = ParamSpec("P")
R = TypeVar("R")

_TABLE: Final[LeaderTable] = "validation_leader"
AT_ONCE = 2
MAX_ATTEMPTS = 5  # crashes one row may be part of without a new answer
MAX_POLLS = 24
POLL_SECONDS = 3600.0
# A row's temporary errors. Most are over in seconds (a dropped connection, a busy model). A limit
# per minute has passed by the second try. The last two are for an outage. 21 minutes in all.
RETRY_SECONDS = (10.0, 60.0, 300.0, 900.0)
PASS_RETRY_SECONDS = (5.0, 30.0, 120.0)  # a pass that ended in an error, such as a lost database
LEASE_RETRY_SECONDS = 30.0  # another process holds the lease, as in a redeploy
LEASE_RETRIES = 10
# A handler that hangs would hold up every other row. What it stored so far is kept.
HANDLER_SECONDS = 1800.0
# How long a handler told to stop may take. After that it is left behind, and cannot store anything.
LIMIT_GRACE_SECONDS = 10.0
STOP_GRACE_SECONDS = 2.0
# ``stop`` as a whole: the app gives its background work 5 s of the 10 s it has to shut down
STOP_SECONDS = 4.5
# To end the transaction of a handler that was left behind in one, so that its locks go
ABORT_SECONDS = 1.0
# For moving a row on. Nothing holds one for long, so a longer wait is a fault of the pass.
MOVE_LOCK_SECONDS = 5.0
# When a pass gave up, or a date could not be handled, and no later date would bring a new try.
# After a pass that gave up it doubles twice, to an hour, and goes on until a pass finishes.
LATE_RETRY_SECONDS = 900.0
# While a handler runs, which can be minutes without a statement, the lock's connection is used
# this often: the shortest time after which a database can go to sleep is a minute.
LOCK_ALIVE_SECONDS = 30.0
# A connection that was cut without a word never answers
LOCK_ANSWER_SECONDS = 10.0
# A date the database says is not quite due yet must not be asked about in a tight loop
MIN_TIMER_SECONDS = 1.0

# Whether a row's work still counts: its cycle is open and has the checklist the row is about, and
# the file it reads was not withdrawn
_LIVE = """(c.sent_at IS NULL AND c.closed_at IS NULL
  AND COALESCE(w.input ->> 'checklist' = c.checklist, w.input ->> 'checklist' IS NULL)
  AND NOT EXISTS (
    SELECT 1 FROM codaf.validation_files f
    WHERE f.file_id = w.input ->> 'file_id' AND f.state IN ('removed', 'rejected')))"""

# Validations whose last sent cycle still has to be marked as lapsed one day
_SENT = """codaf.validations v JOIN LATERAL (
    SELECT cycle_id FROM codaf.validation_cycles
    WHERE validation_id = v.validation_id AND sent_at IS NOT NULL ORDER BY number DESC LIMIT 1
  ) c ON TRUE
  WHERE NOT EXISTS (SELECT 1 FROM codaf.validation_alerts a
                    WHERE a.cycle_id = c.cycle_id AND a.kind = 'lapsed')"""


def _told_to_stop(error: BaseException) -> bool:
    """Whether ``error`` is this task being cancelled, and not something it awaited."""
    task = asyncio.current_task()
    return isinstance(error, asyncio.CancelledError) and task is not None and task.cancelling() > 0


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
    def now(self) -> float: ...

    async def sleep(self, seconds: float) -> None: ...


class _RealClock:
    def now(self) -> float:
        return time.monotonic()

    async def sleep(self, seconds: float) -> None:
        await asyncio.sleep(seconds)


@dataclass(frozen=True, slots=True)
class _Fence:
    """This pass's right to write. It ends with the lock's connection or with a newer epoch."""

    pool: AsyncConnectionPool[Any]
    lease: PostgresLeaderLease
    epoch: int
    taken_back: set[psycopg.AsyncConnection] = field(default_factory=set)

    async def check_lock(self) -> None:
        try:
            async with asyncio.timeout(LOCK_ANSWER_SECONDS):
                alive = await self.lease.is_alive()
        except TimeoutError:
            alive = False
        if not alive:
            raise FencingLostError("The validation runner's lock connection is gone")

    @contextlib.asynccontextmanager
    async def tx(
        self, *, lock_seconds: float | None = None
    ) -> AsyncIterator[psycopg.AsyncConnection]:
        """A transaction that may write; with ``lock_seconds``, one that waits no longer than that
        for a lock on what it writes (``psycopg.errors.LockNotAvailable``)."""
        await self.check_lock()
        conn = await self.pool.getconn()
        try:
            async with (
                conn, fenced_tx(conn, expected_epoch=self.epoch, table=_TABLE) as tx
            ):
                if lock_seconds is not None:  # for this transaction only
                    await tx.execute(
                        "SELECT set_config('lock_timeout', %s, true)",
                        (f"{int(lock_seconds * 1000)}",),
                    )
                yield tx
        finally:
            if conn not in self.taken_back:  # or the pool would replace it twice
                await self.pool.putconn(conn)

    async def take_back(
        self, conn: psycopg.AsyncConnection, still_held: Callable[[], bool]
    ) -> None:
        """Close a connection that its user will not give back. The pool replaces it.

        ``still_held`` is asked again after each wait: once its user let go, it may be another's.
        """
        async with asyncio.timeout(ABORT_SECONDS):
            if still_held() and conn.pgconn.transaction_status == TransactionStatus.ACTIVE:
                await conn.cancel_safe(timeout=ABORT_SECONDS)
            # Not while a statement still waits on the socket: its number could be reused
            async with conn.lock:
                if not still_held():
                    return
                self.taken_back.add(conn)
                await conn.close()
            await self.pool.putconn(conn)


async def _rows(conn: psycopg.AsyncConnection, query: str, *args: Any) -> list[Row]:
    async with conn.cursor(row_factory=dict_row) as cur:
        await cur.execute(query, args)  # type: ignore[arg-type]
        return await cur.fetchall() if cur.description else []


async def _lapse(tx: psycopg.AsyncConnection, validation_id: str) -> None:
    # Locked, so a package sent at this moment moves the date first
    for row in await _rows(
        tx,
        f"SELECT c.cycle_id FROM {_SENT}"  # noqa: S608 - a constant
        " AND v.validation_id = %s AND v.valid_until <= NOW() FOR NO KEY UPDATE OF v",
        validation_id,
    ):
        await record.raise_alert(tx, row["cycle_id"], "lapsed")


async def _alert_on_changes(
    tx: psycopg.AsyncConnection, validation_id: str, owner: str
) -> bool:
    """Compare an open renewal with the last package written. True when an alert was raised.

    With the manifest, not with statuses worked out again: what an old cycle's answers count for
    can change with the validation. An item that manifest does not have is new, not changed.
    """
    await tx.execute(
        "SELECT 1 FROM codaf.validations WHERE validation_id = %s FOR NO KEY UPDATE",
        (validation_id,),
    )
    sent = await _rows(
        tx,
        "SELECT p.manifest -> 'items' AS items FROM codaf.validation_packages p"
        " JOIN codaf.validation_cycles c USING (cycle_id)"
        " WHERE c.validation_id = %s AND p.state = 'written' ORDER BY c.number DESC LIMIT 1",
        validation_id,
    )
    now = await record.get_validation(tx, validation_id, owner=owner)
    if not sent or not now.is_open or now.cycle["origin"] != "renewal":
        return False
    before = {item["id"]: item["status"] for item in sent[0]["items"]}
    busy = any(w["state"] in ("ready", "running") for w in now.work)
    unsettled = _unsettled_items(now)
    raised = False
    for result in now.results:
        item_id, was = result.item.id, before.get(result.item.id)
        kind: record.AlertKind
        if result.status in ("failed", "conflict"):
            # Nothing counts against an item before the partner said that it applies (#455). The
            # answer starts a pass, and then this is told
            if was is None or was in ("failed", "conflict") or result.unanswered:
                continue
            kind = "no_longer_compliant"
        elif was == "verified" and not busy and _looked_for_in_vain(now, result):
            if item_id in unsettled:
                continue
            kind = "needs_new_evidence"
        else:
            continue
        raised |= await record.raise_alert(tx, now.cycle["cycle_id"], kind, item_id)
    return raised


def _still_asked(now: record.Snapshot, work: Row) -> bool:
    """Whether a row reads something that still counts: not a removed file, or an old source."""
    given = work["input"]
    if work["kind"] == "repo_review":
        source = (now.cycle["repo"], now.cycle["source_file_id"], now.cycle["commit_sha"])
        return (given.get("repo"), given.get("file_id"), given.get("commit_sha")) == source
    if work["kind"] == "log_check":
        return given.get("user_agent") in (None, now.basis.user_agent_product)
    return given.get("file_id") in now.basis.checked_files


def _unsettled_items(now: record.Snapshot) -> set[str]:
    """Items a reader still owes an answer: its newest row waits, or failed before it got there.

    A row about something that no longer counts owes nothing: no other row would ever replace it.
    """
    newest = {(w["kind"], w["input"].get("target")): w for w in now.work}  # oldest first
    answered = {(o["work_id"], o["item_id"]) for o in now.observations}
    return {
        item_id
        for w in newest.values() if w["state"] in ("waiting", "failed") and _still_asked(now, w)
        for item_id in w["input"].get("item_ids") or ()
        if (w["work_id"], item_id) not in answered
    }


def _looked_for_in_vain(now: record.Snapshot, result: ItemResult) -> bool:
    """Whether a source that could prove what is missing was read and did not show it.

    No answer yet is no reason to ask the partner for more, and neither is an unusable one.
    """
    if result.status in ("verified", "not_applicable", "databricks"):
        return False
    could_prove = {source for group in result.unmet for source in group}
    return any(
        o["item_id"] == result.item.id and o["observation"] == "not_found"
        and o["source"] in could_prove
        and _is_current(
            Observation(o["observation_id"], o["item_id"], o["source"], o["subject"],
                        o["observation"], o["evidence"]),
            now.basis,
        )
        for o in now.observations
    )


class Store:
    """How a handler writes. Each call is one fenced transaction, and only while the work counts.

    ``await store(record.mark_file_checked, file_id, media_type=...)`` runs a function of
    ``record`` in it. ``observe`` stores one checklist item's answer. Call it as soon as there is
    one, and skip every item that ``has`` one: that is what a crash or a retry resumes from.
    """

    def __init__(
        self, fence: _Fence, work: Work, seen: dict[tuple[str, str, str], str | None],
        changed: Callable[[str], None],
    ) -> None:
        self._fence = fence
        self._work = work
        self._seen = seen
        self._changed = changed
        self._closed = False
        self._open: set[psycopg.AsyncConnection] = set()
        self.retries = work.retries
        self.answered = False  # whether this run stored a new answer

    def close(self) -> None:
        """Nothing may be stored from here on: the handler was told to stop."""
        self._closed = True

    async def abort(self) -> None:
        """End what the handler still has open, whatever it is doing: its locks go with it.

        If the handler ever goes on, it finds the connection closed.
        """
        for conn in list(self._open):
            try:
                await self._fence.take_back(conn, lambda conn=conn: conn in self._open)
            except Exception as exc:  # noqa: BLE001 - its locks stay until the database drops it
                logger.warning("a write that hangs was not ended (%s)", type(exc).__name__)

    def has(self, item_id: str, source: str, subject: str, asked: str | None = None) -> bool:
        """Whether the row's last answer about this was to the same question."""
        return self._seen.get((item_id, source, subject), False) == asked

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
        asked = evidence.get("asked_with")
        if self.has(item_id, source, subject, asked):
            return
        async with self._tx() as tx:
            await record.add_observation(
                tx, cycle_id=self._work.cycle_id, work_id=self._work.work_id, item_id=item_id,
                source=source, subject=subject, observation=observation, evidence=evidence,
            )
            # Only a new answer resets the counts. Resetting on any write would let a handler that
            # writes and then fails, or crashes the app, every time, be tried for ever.
            await tx.execute(
                "UPDATE codaf.validation_work SET retries = 0, attempt = 0, updated_at = NOW()"
                " WHERE work_id = %s",
                (self._work.work_id,),
            )
        self.retries = 0
        self.answered = True
        self._seen[item_id, source, subject] = asked
        self._changed(self._work.validation_id)

    @contextlib.asynccontextmanager
    async def _tx(self) -> AsyncIterator[psycopg.AsyncConnection]:
        if self._closed:
            raise WorkEnded
        async with self._fence.tx() as tx:
            self._open.add(tx)
            try:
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
                    # Locked, so the row moves on either before this or after its commit
                    f" AND {_LIVE} FOR NO KEY UPDATE OF w",
                    self._work.work_id, self._fence.epoch,
                )
                if not live:
                    raise WorkEnded
                yield tx
                if self._closed:
                    raise WorkEnded
            finally:
                self._open.discard(tx)


# ``str`` is the owner's token: held in memory for this call only, never stored or logged.
# Raise the classes of ``validation.gateway`` for a failed call: they decide what happens next.
Handler = Callable[[Work, str, Store], Coroutine[Any, Any, None]]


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
        self._date_at = self._clock.now()  # the next date, once a pass has read it
        self._late_tries = 0  # late tries since the last other reason for a pass
        self._answered = False  # whether this pass stored a new answer
        self._busy = False
        self._stale_dates = 0  # passes in a row that could not handle a date
        self._left: set[asyncio.Task[None]] = set()

    # --- When a pass starts ---------------------------------------------------------------------

    async def start(self) -> None:
        """Start listening for reasons. The first one is that the app started.

        After its task has ended it can be started again.
        """
        if self._main is None:
            self._bearer.add_listener(lambda: self.kick("owner signed in"))
        elif not self._main.done():
            raise RuntimeError("The ValidationRunner is running")
        self._loop = asyncio.get_running_loop()
        self._main = asyncio.create_task(self._run(), name="validation-runner")
        self.kick("boot")

    async def ended(self) -> None:
        """Wait until the runner's task is over: after ``stop``, or because of a bug in it."""
        if self._main is not None:
            await asyncio.wait({self._main})
            if not self._main.cancelled() and (error := self._main.exception()) is not None:
                # Read here, or asyncio logs it with its message, which can quote a row
                logger.error("validation work: the runner ended (%s)", type(error).__name__)

    def kick(self, reason: str) -> None:
        """Ask for a pass, from any thread. During a pass, any number of these is one more pass."""
        if self._loop is None:
            return  # not started, or stopped: the pass at boot finds everything
        with contextlib.suppress(RuntimeError):  # the loop closed first
            self._loop.call_soon_threadsafe(self._begin, reason, False)

    def _begin(self, reason: str, late: bool) -> None:
        logger.info("validation work: %s", reason)
        if not late:
            self._late_tries = 0
        self._wake.set()

    async def stop(self) -> None:
        """Stop now. Work in progress goes back to ``ready`` for the next start.

        Returns within ``STOP_SECONDS`` even if a handler or the database does not answer.
        """
        self._loop = None
        tasks = [t for t in (self._timer, self._main) if t is not None]
        for task in tasks:
            task.cancel()
        if tasks:
            _, pending = await asyncio.wait(tasks, timeout=STOP_SECONDS)
            if pending:
                logger.warning("validation work: did not stop in time")

    async def _run(self) -> None:
        while True:
            await self._wake.wait()
            self._busy = True
            try:
                await self._settle()
            finally:
                self._busy = False

    async def _settle(self) -> None:
        """Make a pass, and again if it could not finish. A kick while it waits starts afresh."""
        errors = held = 0
        while True:
            self._wake.clear()
            self._answered = False
            try:
                next_date = await self._pass()
            except LeaderAcquisitionError:
                held += 1
                if held > LEASE_RETRIES:
                    logger.warning("validation work: another process kept the lease")
                    self._give_up()
                    return
                delay = LEASE_RETRY_SECONDS
            except (Exception, asyncio.CancelledError) as exc:  # noqa: BLE001 - tried again below
                if _told_to_stop(exc):
                    raise
                # The type only: a database error can quote a row
                logger.warning("validation work: a pass failed (%s)", type(exc).__name__)
                if self._answered:
                    errors = 0  # as many lost connections as it takes, while answers come in
                if errors == len(PASS_RETRY_SECONDS):
                    self._give_up()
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
        """Set the one timer for the next date, or for none."""
        wait = None if seconds is None else max(seconds, MIN_TIMER_SECONDS)
        self._date_at = float("inf") if wait is None else self._clock.now() + wait
        self._set_timer(wait, "a date came")

    def _give_up(self) -> None:
        """Set a late try, or the next known date if that is sooner.

        Never no timer: the database may hold a row that is ready or running, and nothing else
        would bring that one on before the owner comes back.
        """
        ahead = self._date_at - self._clock.now()
        late = LATE_RETRY_SECONDS * 2 ** min(self._late_tries, 2)
        if 0 < ahead <= late:
            self._set_timer(ahead, "a date came")
        else:
            self._late_tries += 1
            self._set_timer(late, "a late try", late=True)

    def _set_timer(self, seconds: float | None, reason: str, *, late: bool = False) -> None:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None
        if seconds is not None:
            self._timer = asyncio.create_task(self._fire(seconds, reason, late))

    async def _fire(self, seconds: float, reason: str, late: bool) -> None:
        await self._clock.sleep(seconds)
        self._begin(reason, late)

    # --- A pass ---------------------------------------------------------------------------------

    async def _pass(self) -> float | None:
        """Do everything there is to do now; returns the seconds until the next stored date."""
        lease = PostgresLeaderLease(self._lease_dsn, table=_TABLE)
        epoch = await lease.acquire(VALIDATION_ADVISORY_LOCK_KEY, self._holder)
        fence = _Fence(self._db, lease, epoch)
        try:
            await self._reclaim_and_wake(fence)
            await self._run_ready(fence)
            await self._compare_renewals(fence)
            # After the rows, so that a date that cannot be handled never holds up the work
            if await self._keep_dates(fence):
                self._stale_dates = 0
                return await self._next_date(fence)
            # Later and later, down to once a day: such a date may never work
            again = min(LATE_RETRY_SECONDS * 2**min(self._stale_dates, 7), 86400.0)
            self._stale_dates += 1
            return min(await self._next_date(fence, ahead_only=True) or again, again)
        except asyncio.CancelledError as exc:
            if _told_to_stop(exc):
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
        """Run rows until none is ready. A kick meanwhile, or a row that is due again, fills a
        free place at once: neither must wait for a long video that is being read beside it."""
        running: set[asyncio.Task[None]] = set()
        kicked = asyncio.create_task(self._wake.wait())
        due: asyncio.Task[None] | None = None
        lock: asyncio.Task[None] | None = None
        again = False
        try:
            while True:
                while len(running) < AT_ONCE and (work := await self._claim(fence)) is not None:
                    running.add(asyncio.create_task(self._run_row(fence, work)))
                if not running:
                    return
                if lock is None:
                    lock = asyncio.create_task(self._keep_lock(fence), name="validation-lock")
                if due is not None:
                    due.cancel()
                    due = None
                # With no free place, the end of a row comes first anyway
                if len(running) < AT_ONCE and (wait := await self._next_row()) is not None:
                    due = asyncio.create_task(self._clock.sleep(max(wait, MIN_TIMER_SECONDS)))
                timers = {kicked} if due is None else {kicked, due}
                done, _ = await asyncio.wait(
                    {*running, *timers, lock}, return_when=asyncio.FIRST_COMPLETED
                )
                running -= done
                for task in done - timers:  # the lock's too: it ends only when the lock is lost
                    task.result()
                if kicked in done:
                    self._wake.clear()
                    kicked, again = asyncio.create_task(self._wake.wait()), True
                if done & timers:
                    await self._reclaim_and_wake(fence)
        finally:
            kicked.cancel()
            if due is not None:
                due.cancel()
            if again:
                self._wake.set()  # it still is one more pass
            tasks = [*running] if lock is None else [*running, lock]
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    async def _keep_lock(self, fence: _Fence) -> None:
        """Use the lock's connection now and then, or it is dropped as idle in a long model call.

        When it is lost, the pass ends at once: nothing its handlers find could be stored.
        """
        while True:
            await asyncio.sleep(LOCK_ALIVE_SECONDS)
            await fence.check_lock()

    async def _claim(self, fence: _Fence) -> Work | None:
        """Take the oldest ready row; one whose work no longer counts is cancelled instead."""
        while True:
            async with fence.tx() as tx:
                rows = await _rows(
                    tx,
                    f"""
                    UPDATE codaf.validation_work w
                    SET state = CASE WHEN {_LIVE} THEN 'running' ELSE 'cancelled' END,
                        leader_epoch = %s, updated_at = NOW(),
                        -- Kept for the length of a try, or the package would change with each one
                        error_code = CASE WHEN w.error_code IN
                          ('no_running_warehouse', 'warehouse_not_running') THEN w.error_code END,
                        input = w.input - 'again'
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
                "SELECT item_id, source, subject, evidence ->> 'asked_with' AS asked"
                " FROM codaf.validation_observations"
                " WHERE work_id = %s ORDER BY observation_id",
                work.work_id,
            )
        store = Store(
            fence, work, {(o["item_id"], o["source"], o["subject"]): o["asked"] for o in seen},
            self._changed,
        )
        try:
            await self._call(handler, work, token, store)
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
        except asyncio.CancelledError as exc:
            if _told_to_stop(exc):
                raise
            # Something inside the handler was cancelled, not this pass
            await self._try_later(fence, work, store.retries, "interrupted")
        except WorkEnded:
            await self._move(fence, work, "cancelled")
        except FencingLostError:
            raise  # nothing to do with the row: the next pass takes it back
        except (psycopg.OperationalError, psycopg.InterfaceError):
            # This row's own. If the database is really gone, moving the row ends the pass.
            await self._try_later(fence, work, store.retries, "database")
        except AccessDenied:
            # Not a sign-in problem, so the token stays
            await self._move(fence, work, "failed", error="needs_grant")
        except (GatewayError, record.RecordError) as exc:
            await self._move(fence, work, "failed", error=exc.code)
        except Exception as exc:  # noqa: BLE001 - a bug in one reader ends one row
            # The type only: the message can quote a file, a reply or a header
            logger.error("validation %s failed (%s)", work.kind, type(exc).__name__)
            await self._move(fence, work, "failed", error="reader_error")
        else:
            await self._move(fence, work, "done")

    async def _call(self, handler: Handler, work: Work, token: str, store: Store) -> None:
        """Run a handler for at most ``HANDLER_SECONDS``, and never wait for one that will not stop.

        It is a task of its own, because a cancelled ``await`` lasts as long as what it awaits.
        """
        task = asyncio.create_task(handler(work, token, store))
        grace = STOP_GRACE_SECONDS  # when it is this pass that is cancelled
        try:
            done, _ = await asyncio.wait({task}, timeout=HANDLER_SECONDS)
            if done:
                return task.result()
            grace = LIMIT_GRACE_SECONDS
        finally:
            self._answered |= store.answered
            if not task.done():
                store.close()
                self._left.add(task)  # the loop itself keeps only a weak reference
                task.add_done_callback(self._forget)
                task.cancel()
                try:
                    await asyncio.wait({task}, timeout=grace)
                finally:  # the app can stop during the longer grace
                    if not task.done():
                        await store.abort()
                        logger.error("validation %s did not stop and was left behind", work.kind)
        raise TimeoutError

    def _forget(self, task: asyncio.Task[None]) -> None:
        self._left.discard(task)
        if not task.cancelled():
            task.exception()  # read, or asyncio logs it with its message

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
        """Work that was added while the row ran (``again``) may have come too late for this run,
        so then it is ready once more instead of over."""
        async with fence.tx(lock_seconds=MOVE_LOCK_SECONDS) as tx:
            await tx.execute(
                "UPDATE codaf.validation_work SET state = CASE WHEN %s::text IN"
                " ('done', 'cancelled') AND input ? 'again' THEN 'ready' ELSE %s END,"
                " waiting_for = %s,"
                " due_at = NOW() + make_interval(secs => %s), error_code = %s,"
                " polls = COALESCE(%s, polls), retries = COALESCE(%s, retries),"
                " leader_epoch = NULL, updated_at = NOW() WHERE work_id = %s AND state = 'running'"
                " AND leader_epoch = %s",
                (state, state, waiting_for, seconds, error, polls, retries, work.work_id,
                 fence.epoch),
            )
        self._changed(work.validation_id)

    async def _hand_back(self, fence: _Fence) -> None:
        """The app is stopping: its rows are ready again, and it does not count as a crash."""
        with contextlib.suppress(Exception):
            async with asyncio.timeout(1), fence.tx(lock_seconds=1) as tx:
                await tx.execute(
                    "UPDATE codaf.validation_work SET state = 'ready', leader_epoch = NULL,"
                    " updated_at = NOW() WHERE state = 'running' AND leader_epoch = %s",
                    (fence.epoch,),
                )

    # --- Renewals and dates ---------------------------------------------------------------------

    async def _compare_renewals(self, fence: _Fence) -> None:
        """Tell the owner what a renewal found to be different from the last package sent."""
        async with fence.tx() as tx:
            renewals = await _rows(
                tx,
                "SELECT v.validation_id, v.launched_by FROM codaf.validations v"
                " JOIN codaf.validation_cycles c USING (validation_id)"
                " WHERE c.origin = 'renewal' AND c.sent_at IS NULL AND c.closed_at IS NULL",
            )
        for row in renewals:
            try:
                async with fence.tx() as tx:
                    raised = await _alert_on_changes(tx, row["validation_id"], row["launched_by"])
            except (FencingLostError, psycopg.OperationalError, psycopg.InterfaceError):
                raise
            except Exception as exc:  # noqa: BLE001 - the other renewals still count
                logger.error("validation renewal not compared (%s)", type(exc).__name__)
            else:
                if raised:
                    self._changed(row["validation_id"])

    async def _keep_dates(self, fence: _Fence) -> bool:
        """Open the renewals that are due, and mark what lapsed. Each happens once.

        False when one of them failed; the others are done all the same.
        """
        async with fence.tx() as tx:
            due = await _rows(
                tx, "SELECT validation_id FROM codaf.validations WHERE next_check_at <= NOW()"
            )
            lapsed = await _rows(
                tx,
                f"SELECT v.validation_id FROM {_SENT}"  # noqa: S608 - a constant
                " AND v.valid_until <= NOW()",
            )
        good = True
        for keep, rows in ((record.open_renewal, due), (_lapse, lapsed)):
            for row in rows:
                try:
                    async with fence.tx() as tx:
                        await keep(tx, row["validation_id"])
                except FencingLostError:
                    raise
                except Exception as exc:  # noqa: BLE001 - the other dates still count
                    logger.error("validation date failed (%s)", type(exc).__name__)
                    good = False
                else:
                    self._changed(row["validation_id"])
        if due:  # a date can give a cycle that is open new work, after this pass ran its rows
            async with fence.tx() as tx:
                if await _rows(
                    tx, "SELECT 1 FROM codaf.validation_work WHERE state = 'ready' LIMIT 1"
                ):
                    self._wake.set()
        return good

    async def _next_row(self) -> float | None:
        """Seconds until the first paused row is due, by the database's clock. Only read, so it
        needs no fence."""
        async with self._db.connection() as conn:
            (row,) = await _rows(
                conn,
                "SELECT EXTRACT(EPOCH FROM min(due_at) - NOW())::float8 AS seconds"
                " FROM codaf.validation_work WHERE state = 'waiting' AND waiting_for = 'time'",
            )
        return row["seconds"]

    async def _next_date(self, fence: _Fence, *, ahead_only: bool = False) -> float | None:
        """Seconds until the earliest date, by the database's clock: it also decides what is due.

        ``ahead_only`` leaves out the dates that have passed, which this pass could not handle.
        """
        async with fence.tx() as tx:
            rows = await _rows(
                tx,
                f"""
                SELECT EXTRACT(EPOCH FROM LEAST(
                  (SELECT min(due_at) FROM codaf.validation_work
                   WHERE state = 'waiting' AND waiting_for = 'time'),
                  (SELECT min(next_check_at) FROM codaf.validations
                   WHERE NOT %s OR next_check_at > NOW()),
                  (SELECT min(v.valid_until) FROM {_SENT}
                   AND (NOT %s OR v.valid_until > NOW()))) - NOW()) AS seconds
                """,  # noqa: S608 - a constant
                ahead_only, ahead_only,
            )
        seconds = rows[0]["seconds"]
        return None if seconds is None else float(seconds)

    def _changed(self, validation_id: str) -> None:
        with contextlib.suppress(Exception):
            self._on_change(validation_id)
