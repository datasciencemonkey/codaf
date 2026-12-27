"""Dedicated-connection Postgres advisory lock lease and single-row epoch fencing.

There are two fences, each with its own lock and row: the worker's (``codaf.leader``) and the
validation runner's (``codaf.validation_leader``), so neither can fence the other out.
"""

from __future__ import annotations

import contextlib
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Literal

import psycopg
from psycopg import sql

DsnSource = str | Callable[[], Awaitable[str]]

WORKER_ADVISORY_LOCK_KEY = 0x434F44410001
OMNIGENT_ADVISORY_LOCK_KEY = 0x434F44410002
VALIDATION_ADVISORY_LOCK_KEY = 0x434F44410003

LeaderTable = Literal["leader", "validation_leader"]
# The lock that owns each epoch row: taking it is what bumps the epoch
_EPOCH_LOCKS: dict[LeaderTable, int] = {
    "leader": WORKER_ADVISORY_LOCK_KEY,
    "validation_leader": VALIDATION_ADVISORY_LOCK_KEY,
}


class LeaderAcquisitionError(RuntimeError):
    """Raised when another instance currently holds the advisory lock."""


class FencingLostError(RuntimeError):
    """Raised when the leader row's epoch no longer matches this leader's fencing epoch."""


def _row_table(table: LeaderTable) -> sql.Identifier:
    if table not in _EPOCH_LOCKS:
        raise ValueError(f"Unknown leader table {table!r}")
    return sql.Identifier("codaf", table)


@contextlib.asynccontextmanager
async def fenced_tx(
    conn: psycopg.AsyncConnection,
    *,
    expected_epoch: int,
    table: LeaderTable = "leader",
) -> AsyncIterator[psycopg.AsyncConnection]:
    """Run a transaction pinned against the leader row's epoch FOR SHARE to prevent split-brain."""
    async with conn.transaction():
        cur = await conn.execute(
            sql.SQL("SELECT epoch FROM {} WHERE id = 1 FOR SHARE").format(_row_table(table))
        )
        row = await cur.fetchone()
        if row is None or int(row[0]) != expected_epoch:
            actual = None if row is None else int(row[0])
            msg = f"Leader fencing lost (expected epoch={expected_epoch}, actual={actual})"
            raise FencingLostError(msg)
        yield conn


class PostgresLeaderLease:
    """Dedicated non-pooled Postgres advisory-lock lease implementing LeaderLease."""

    def __init__(self, dsn: DsnSource, *, table: LeaderTable = "leader") -> None:
        self._dsn: DsnSource = dsn
        self._table: LeaderTable = table
        self._row_table = _row_table(table)
        self._conn: psycopg.AsyncConnection | None = None
        self._lock_key: int | None = None
        self._epoch: int = 0

    def __repr__(self) -> str:
        return f"PostgresLeaderLease(epoch={self._epoch}, alive={self._conn is not None})"

    async def acquire(self, lock_key: int, holder: str) -> int:
        epoch_lock = _EPOCH_LOCKS[self._table]
        if lock_key != epoch_lock and (
            self._table != "leader" or lock_key in _EPOCH_LOCKS.values()
        ):
            # It would hand out the constant epoch below, and the holder would write unfenced
            raise ValueError(f"Lock {lock_key:#x} does not own codaf.{self._table}")
        if self._conn is not None and not self._conn.closed:
            await self.release()

        resolved_dsn = await self._dsn() if callable(self._dsn) else self._dsn
        conn = await psycopg.AsyncConnection.connect(resolved_dsn, autocommit=True)
        try:
            cur = await conn.execute("SELECT pg_try_advisory_lock(%s)", (lock_key,))
            row = await cur.fetchone()
            if not row or not bool(row[0]):
                await conn.close()
                msg = f"Advisory lock {lock_key:#x} is already held by another instance"
                raise LeaderAcquisitionError(msg)

            if lock_key == epoch_lock:
                cur_ep = await conn.execute(
                    sql.SQL(
                        "UPDATE {} SET epoch = epoch + 1, holder = %s, renewed_at = NOW()"
                        " WHERE id = 1 RETURNING epoch"
                    ).format(self._row_table),
                    (holder,),
                )
                ep_row = await cur_ep.fetchone()
                if ep_row is None:
                    await conn.close()
                    raise LeaderAcquisitionError(f"codaf.{self._table} singleton row missing")
                self._epoch = int(ep_row[0])
            else:
                # Non-worker locks (e.g., Omnigent supervisor) do not bump worker fencing epoch
                self._epoch = 1

            self._conn = conn
            self._lock_key = lock_key
            return self._epoch
        except BaseException:  # a cancelled acquire too: the connection may hold the lock
            if not conn.closed:
                with contextlib.suppress(Exception):
                    await conn.close()
            raise

    async def is_alive(self) -> bool:
        if self._conn is None or self._conn.closed or self._lock_key is None:
            return False
        try:
            cur = await self._conn.execute("SELECT 1")
            row = await cur.fetchone()
            return row is not None and row[0] == 1
        except Exception:
            await self.release()
            return False

    async def current_epoch(self) -> int:
        return self._epoch

    async def release(self) -> None:
        conn = self._conn
        lock_key = self._lock_key
        self._conn = None
        self._lock_key = None
        if conn is not None and not conn.closed:
            try:
                with contextlib.suppress(Exception):
                    if lock_key is not None:
                        await conn.execute("SELECT pg_advisory_unlock(%s)", (lock_key,))
            finally:  # cancelled while unlocking: closing frees the lock too
                with contextlib.suppress(Exception):
                    await conn.close()
