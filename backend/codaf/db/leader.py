"""Dedicated-connection Postgres advisory lock lease and single-row codaf.leader fencing."""

from __future__ import annotations

import contextlib
from collections.abc import AsyncIterator, Awaitable, Callable

import psycopg

DsnSource = str | Callable[[], Awaitable[str]]

WORKER_ADVISORY_LOCK_KEY = 0x434F44410001
OMNIGENT_ADVISORY_LOCK_KEY = 0x434F44410002


class LeaderAcquisitionError(RuntimeError):
    """Raised when another instance currently holds the advisory lock."""


class FencingLostError(RuntimeError):
    """Raised when codaf.leader.epoch no longer matches this leader's fencing epoch."""


@contextlib.asynccontextmanager
async def fenced_tx(
    conn: psycopg.AsyncConnection,
    *,
    expected_epoch: int,
) -> AsyncIterator[psycopg.AsyncConnection]:
    """Run a transaction pinned against codaf.leader.epoch FOR SHARE to prevent split-brain."""
    async with conn.transaction():
        cur = await conn.execute("SELECT epoch FROM codaf.leader WHERE id = 1 FOR SHARE")
        row = await cur.fetchone()
        if row is None or int(row[0]) != expected_epoch:
            actual = None if row is None else int(row[0])
            msg = f"Leader fencing lost (expected epoch={expected_epoch}, actual={actual})"
            raise FencingLostError(msg)
        yield conn


class PostgresLeaderLease:
    """Dedicated non-pooled Postgres advisory-lock lease implementing LeaderLease."""

    def __init__(self, dsn: DsnSource) -> None:
        self._dsn: DsnSource = dsn
        self._conn: psycopg.AsyncConnection | None = None
        self._lock_key: int | None = None
        self._epoch: int = 0

    def __repr__(self) -> str:
        return f"PostgresLeaderLease(epoch={self._epoch}, alive={self._conn is not None})"

    async def acquire(self, lock_key: int, holder: str) -> int:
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

            if lock_key == WORKER_ADVISORY_LOCK_KEY:
                cur_ep = await conn.execute(
                    """
                    UPDATE codaf.leader
                    SET epoch = epoch + 1, holder = %s, renewed_at = NOW()
                    WHERE id = 1
                    RETURNING epoch
                    """,
                    (holder,),
                )
                ep_row = await cur_ep.fetchone()
                if ep_row is None:
                    await conn.close()
                    raise LeaderAcquisitionError("codaf.leader singleton row missing")
                self._epoch = int(ep_row[0])
            else:
                # Non-worker locks (e.g., Omnigent supervisor) do not bump worker fencing epoch
                self._epoch = 1

            self._conn = conn
            self._lock_key = lock_key
            return self._epoch
        except Exception:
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
            with contextlib.suppress(Exception):
                if lock_key is not None:
                    await conn.execute("SELECT pg_advisory_unlock(%s)", (lock_key,))
            with contextlib.suppress(Exception):
                await conn.close()
