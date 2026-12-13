"""Single-writer fenced FactoryWorker joined on singleton codaf.leader.epoch."""

from __future__ import annotations

import shutil
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from codaf.db.leader import WORKER_ADVISORY_LOCK_KEY
from codaf.db.pool import DbTarget, acquire_connection
from codaf.protocols import CredentialBroker, LeaderLease

DEFAULT_STALL_WINDOW_SECONDS = 3600
DEFAULT_RUN_RETENTION_DAYS = 14


class FactoryWorker:
    """Deterministic always-on worker fenced by codaf.leader and LeaderLease."""

    def __init__(
        self,
        *,
        conn: DbTarget,
        lease: LeaderLease,
        broker: CredentialBroker,
        worker_id: str = "codaf-worker-1",
        stall_window_seconds: int = DEFAULT_STALL_WINDOW_SECONDS,
        runs_root: Path | None = None,
    ) -> None:
        self._conn = conn
        self._lease = lease
        self.broker = broker
        self.worker_id = worker_id
        self.stall_window_seconds = stall_window_seconds
        self.runs_root = runs_root
        self.paused = False
        self._epoch = 0

    @property
    def fencing_epoch(self) -> int:
        return self._epoch

    @property
    def epoch(self) -> int:
        return self._epoch

    @property
    def is_leader(self) -> bool:
        return self._epoch > 0

    async def start_leader(self, lock_key: int = WORKER_ADVISORY_LOCK_KEY) -> int:
        self._epoch = await self._lease.acquire(lock_key, holder=self.worker_id)
        await self._recover_interrupted_in_app_runs()
        return self._epoch

    async def stop(self) -> None:
        await self._lease.release()

    async def _require_live_lease(self) -> bool:
        if self._epoch <= 0:
            return False
        return await self._lease.is_alive()

    async def _recover_interrupted_in_app_runs(self) -> int:
        """Mark any running/dispatched in_app runs from before a restart as failed (fenced)."""
        if not await self._require_live_lease():
            return 0
        async with acquire_connection(self._conn) as db:
            cur = await db.execute(
                """
                UPDATE codaf.runs r
                SET state = 'failed',
                    fencing_epoch = %s,
                    summary = 'Interrupted by app restart (in_app run)',
                    ended_at = NOW(),
                    last_event_at = NOW()
                FROM codaf.leader l
                WHERE r.target = 'in_app'
                  AND r.state IN ('dispatched', 'running')
                  AND l.id = 1
                  AND l.epoch = %s
                RETURNING r.run_id
                """,
                (self._epoch, self._epoch),
            )
            rows = await cur.fetchall()
        return len(rows)

    async def write_heartbeat(self) -> None:
        if not await self._require_live_lease():
            return
        auth_state = await self.broker.auth_state()
        ttl = await self.broker.remaining_ttl_seconds()
        expires_at = datetime.now(UTC) + timedelta(seconds=ttl) if ttl > 0 else None
        async with acquire_connection(self._conn) as db:
            await db.execute(
                """
                INSERT INTO codaf.heartbeat
                  (worker_id, fencing_epoch, at, signin_expires_at, auth_state)
                VALUES (%s, %s, NOW(), %s, %s)
                ON CONFLICT (worker_id) DO UPDATE
                SET fencing_epoch = EXCLUDED.fencing_epoch,
                    at = NOW(),
                    signin_expires_at = EXCLUDED.signin_expires_at,
                    auth_state = EXCLUDED.auth_state
                """,
                (self.worker_id, self._epoch, expires_at, auth_state),
            )

    async def detect_stalls(self) -> list[str]:
        """Flag stalled running runs -> needs_human; SUSPENDED during PAUSED_AUTH."""
        if not await self._require_live_lease():
            return []
        auth_state = await self.broker.auth_state()
        if auth_state == "PAUSED_AUTH":
            return []

        async with acquire_connection(self._conn) as db:
            cur = await db.execute(
                """
                UPDATE codaf.runs r
                SET state = 'needs_human',
                    fencing_epoch = %s,
                    summary = 'Run exceeded stall window without observable events',
                    last_event_at = NOW()
                FROM codaf.leader l
                WHERE r.state = 'running'
                  AND r.last_event_at < NOW() - make_interval(secs => %s)
                  AND l.id = 1
                  AND l.epoch = %s
                RETURNING r.run_id
                """,
                (self._epoch, self.stall_window_seconds, self._epoch),
            )
            return [str(r[0]) for r in await cur.fetchall()]

    def prune_old_run_folders(self, retention_days: int = DEFAULT_RUN_RETENTION_DAYS) -> list[Path]:
        """Remove local run folders older than retention_days."""
        if self.runs_root is None or not self.runs_root.exists():
            return []
        cutoff = time.time() - retention_days * 86400
        removed: list[Path] = []
        for child in self.runs_root.iterdir():
            if child.is_dir() and child.stat().st_mtime < cutoff:
                shutil.rmtree(child, ignore_errors=True)
                removed.append(child)
        return removed

    async def tick(self) -> dict[str, Any]:
        """Execute one deterministic fenced worker cycle (halts immediately if lease dropped)."""
        if not await self._require_live_lease():
            return {"status": "lease_lost"}
        await self.write_heartbeat()
        if self.paused:
            return {"status": "paused", "epoch": self._epoch}
        stalled = await self.detect_stalls()
        pruned = self.prune_old_run_folders()
        return {
            "status": "ok",
            "epoch": self._epoch,
            "stalled_runs": stalled,
            "pruned_folders": len(pruned),
        }
