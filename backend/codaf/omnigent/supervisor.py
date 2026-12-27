"""Opt-in OmnigentHostSupervisor holding dedicated advisory lock 0x434F44410002."""

from __future__ import annotations

import asyncio
import contextlib
import inspect
import os
import shutil
import signal
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from codaf.db.leader import OMNIGENT_ADVISORY_LOCK_KEY, LeaderAcquisitionError
from codaf.protocols import CredentialBroker, LeaderLease
from codaf.security.child_env import build_child_env

DEFAULT_SKILL_SOURCE = Path(__file__).resolve().parents[3] / "skills" / "codaf" / "SKILL.md"
_PAUSED_AUTH_STATES: frozenset[str] = frozenset(
    {"UNAUTHENTICATED", "PAUSED_AUTH", "INTERACTIVE_OBO_ONLY"}
)


class OmnigentHostSupervisor:
    """Supervises `omnigent host --server <url>` strictly when opted in, under its own lock."""

    def __init__(
        self,
        *,
        enabled: bool = False,
        server_url: str,
        lease: LeaderLease,
        broker: CredentialBroker,
        skill_install_dir: Path | None = None,
        path_a_socket: str | None = None,
        process_spawner: Callable[..., Any] | None = None,
        initial_backoff_seconds: float = 1.0,
        max_backoff_seconds: float = 60.0,
        stable_uptime_reset_seconds: float = 60.0,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.enabled = enabled
        self.server_url = server_url.rstrip("/")
        self._lease = lease
        self._broker = broker
        self._skill_install_dir = skill_install_dir
        self._path_a_socket = path_a_socket
        self._spawner = process_spawner
        self._initial_backoff = max(0.0, float(initial_backoff_seconds))
        self._max_backoff = max(self._initial_backoff, float(max_backoff_seconds))
        self._stable_reset = max(0.0, float(stable_uptime_reset_seconds))
        self._clock = time.monotonic if clock is None else clock

        self._running = False
        self._standby = False
        self._paused_for_auth = False
        self._awaiting_backoff = False
        self._restarts = 0
        self._consecutive_failures = 0
        self._current_backoff = 0.0
        self._next_restart_at = 0.0
        self._last_spawn_at: float | None = None
        self._installed_skill_path: Path | None = None
        self._proc: Any = None
        self._lock = asyncio.Lock()

    def install_path_a_skill(self, source: Path = DEFAULT_SKILL_SOURCE) -> Path | None:
        """Install packaged skills/codaf/SKILL.md into the Omnigent host workspace."""
        if self._skill_install_dir is None or not source.exists():
            return None
        dest_dir = self._skill_install_dir / "codaf"
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / "SKILL.md"
        shutil.copy2(source, dest)
        self._installed_skill_path = dest
        return dest

    def build_host_argv(self) -> list[str]:
        omni_bin = shutil.which("omnigent") or shutil.which("omni") or "omnigent"
        return [
            omni_bin,
            "host",
            "--server",
            self.server_url,
            "--no-open",
            "--non-interactive",
        ]

    def status(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "running": self._running,
            "standby": self._standby,
            "paused_for_auth": self._paused_for_auth,
            "server_url": self.server_url,
            "restarts": self._restarts,
            "backoff_seconds": self._current_backoff,
            "next_restart_at": self._next_restart_at if self._awaiting_backoff else None,
            "skill_installed_path": (
                str(self._installed_skill_path) if self._installed_skill_path else None
            ),
            "advisory_lock_key": hex(OMNIGENT_ADVISORY_LOCK_KEY),
        }

    async def _spawn_host(self, argv: list[str]) -> Any:
        extra = {"CODAF_PATH_A_SOCKET": self._path_a_socket} if self._path_a_socket else None
        clean_env = build_child_env(extra_safe=extra)
        if self._spawner is not None:
            sig = inspect.signature(self._spawner)
            if len(sig.parameters) >= 2:
                return self._spawner(argv, clean_env)
            return self._spawner(argv)
        return await asyncio.create_subprocess_exec(
            *argv,
            env=clean_env,
            start_new_session=True,
        )

    async def start(self) -> dict[str, Any]:
        async with self._lock:
            if not self.enabled:
                return self.status()
            # Idempotent: never spawn/leak a duplicate child if already running & healthy
            if self._running and self._proc is not None and self._proc.returncode is None:
                return self.status()
            auth_state = await self._broker.auth_state()
            if auth_state in _PAUSED_AUTH_STATES:
                self._paused_for_auth = True
                self._running = False
                self._standby = False
                return self.status()

            try:
                await self._lease.acquire(
                    OMNIGENT_ADVISORY_LOCK_KEY, holder="codaf-omnigent-host"
                )
            except LeaderAcquisitionError:
                self._standby = True
                self._running = False
                return self.status()

            self._standby = False
            self.install_path_a_skill()
            argv = self.build_host_argv()
            self._proc = await self._spawn_host(argv)
            self._last_spawn_at = self._clock()
            self._paused_for_auth = False
            self._awaiting_backoff = False
            self._running = True
            return self.status()

    async def check_and_supervise_once(self) -> dict[str, Any]:
        """Single health check tick: standby failover, auth pause/resume, or backoff restart."""
        if not self.enabled:
            return self.status()
        auth_state = await self._broker.auth_state()
        if auth_state in _PAUSED_AUTH_STATES:
            if self._running or not self._paused_for_auth:
                await self.stop(paused_for_auth=True)
            return self.status()
        if (self._paused_for_auth or self._standby) and not self._running:
            return await self.start()

        crashed = self._proc is not None and self._proc.returncode is not None
        if crashed or self._awaiting_backoff:
            now = self._clock()
            if (
                crashed
                and not self._awaiting_backoff
                and self._last_spawn_at is not None
                and (now - self._last_spawn_at) >= self._stable_reset
            ):
                self._consecutive_failures = 0
                self._next_restart_at = 0.0
            if now < self._next_restart_at:
                self._running = False
                self._awaiting_backoff = True
                return self.status()

            delay = min(
                self._initial_backoff * (2**self._consecutive_failures),
                self._max_backoff,
            )
            self._consecutive_failures += 1
            self._current_backoff = delay
            self._next_restart_at = now + delay
            self._restarts += 1
            argv = self.build_host_argv()
            self._proc = await self._spawn_host(argv)
            self._last_spawn_at = now
            self._awaiting_backoff = False
            self._running = True
        return self.status()

    @staticmethod
    def _kill(proc: Any, pid: Any) -> None:
        if isinstance(pid, int) and pid > 0:
            with contextlib.suppress(ProcessLookupError, PermissionError, OSError):
                os.killpg(os.getpgid(pid), signal.SIGKILL)
        kill_fn = getattr(proc, "kill", None)
        if callable(kill_fn):
            with contextlib.suppress(Exception):
                kill_fn()

    async def stop(self, *, paused_for_auth: bool = False) -> dict[str, Any]:
        async with self._lock:
            proc = self._proc
            self._proc = None
            if proc is not None:
                pid = getattr(proc, "pid", None)
                killed_pg = False
                if isinstance(pid, int) and pid > 0:
                    with contextlib.suppress(ProcessLookupError, PermissionError, OSError):
                        os.killpg(os.getpgid(pid), signal.SIGTERM)
                        killed_pg = True
                if not killed_pg:
                    with contextlib.suppress(Exception):
                        proc.terminate()
                wait_fn = getattr(proc, "wait", None)
                if callable(wait_fn):
                    try:
                        with contextlib.suppress(Exception):
                            async with asyncio.timeout(2.0):
                                await wait_fn()
                    finally:  # also when the caller's own limit ends this wait
                        if proc.returncode is None:
                            self._kill(proc, pid)
            self._running = False
            self._standby = False
            self._awaiting_backoff = False
            self._consecutive_failures = 0
            self._current_backoff = 0.0
            self._next_restart_at = 0.0
            self._paused_for_auth = paused_for_auth
            await self._lease.release()
            return self.status()
