"""Session cap + cgroup v1/v2 memory admission guard excluding reclaimable file cache."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from pathlib import Path

DEFAULT_MAX_SESSIONS = 2
DEFAULT_RESERVE_BYTES = 512 * 1024 * 1024  # 512 MiB per terminal session


class CapacityExceededError(RuntimeError):
    """Raised when session cap or cgroup memory pressure forbids starting another PTY."""


@dataclass(frozen=True, slots=True)
class MemorySnapshot:
    limit_bytes: int
    effective_used_bytes: int  # current minus reclaimable active/inactive file cache


def read_cgroup_memory(cgroup_root: Path = Path("/sys/fs/cgroup")) -> MemorySnapshot | None:
    """Read cgroup v2 (memory.max/current/stat) excluding reclaimable file cache."""
    max_file = cgroup_root / "memory.max"
    cur_file = cgroup_root / "memory.current"
    stat_file = cgroup_root / "memory.stat"
    if not (max_file.exists() and cur_file.exists()):
        return None
    raw_max = max_file.read_text(encoding="utf-8").strip()
    if raw_max == "max" or not raw_max.isdigit():
        return None
    limit = int(raw_max)
    current = int(cur_file.read_text(encoding="utf-8").strip())
    reclaimable = 0
    if stat_file.exists():
        for line in stat_file.read_text(encoding="utf-8").splitlines():
            parts = line.split()
            if len(parts) == 2 and parts[0] in {"inactive_file", "active_file"}:
                reclaimable += int(parts[1])
    effective = max(0, current - reclaimable)
    return MemorySnapshot(limit_bytes=limit, effective_used_bytes=effective)


class CapacityGuard:
    """Enforces session cap + cgroup memory budget with atomic in-flight launch reservation."""

    def __init__(
        self,
        *,
        max_sessions: int = DEFAULT_MAX_SESSIONS,
        per_session_reserve_bytes: int = DEFAULT_RESERVE_BYTES,
        headroom_ratio: float = 0.85,
        memory_reader=read_cgroup_memory,
    ) -> None:
        self._max_sessions = max_sessions
        self._reserve_bytes = per_session_reserve_bytes
        self._headroom_ratio = headroom_ratio
        self._memory_reader = memory_reader
        self._lock = asyncio.Lock()
        self._active_sessions: set[str] = set()
        self._in_flight_reservations = 0

    @property
    def max_sessions(self) -> int:
        return self._max_sessions

    @property
    def active_count(self) -> int:
        return len(self._active_sessions)

    async def admit(self, session_id: str) -> None:
        """Atomically admit session_id or raise CapacityExceededError."""
        async with self._lock:
            if len(self._active_sessions) + self._in_flight_reservations >= self._max_sessions:
                msg = f"Terminal session limit ({self._max_sessions}) reached"
                raise CapacityExceededError(msg)

            snap = self._memory_reader()
            if snap is not None:
                projected = (
                    snap.effective_used_bytes
                    + (self._in_flight_reservations + 1) * self._reserve_bytes
                )
                budget = int(snap.limit_bytes * self._headroom_ratio)
                if projected > budget:
                    msg = (
                        f"Container memory pressure: projected {projected} bytes > "
                        f"budget {budget} bytes (excluding reclaimable file cache)"
                    )
                    raise CapacityExceededError(msg)

            self._in_flight_reservations += 1
            try:
                self._active_sessions.add(session_id)
            finally:
                self._in_flight_reservations -= 1

    async def release(self, session_id: str) -> None:
        async with self._lock:
            self._active_sessions.discard(session_id)
