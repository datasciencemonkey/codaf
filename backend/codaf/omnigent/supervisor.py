"""Opt-in OmnigentHostSupervisor holding dedicated advisory lock 0x434F44410002."""

from __future__ import annotations

import asyncio
import contextlib
import inspect
import os
import shutil
import signal
from collections.abc import Callable
from pathlib import Path
from typing import Any

from codaf.db.leader import OMNIGENT_ADVISORY_LOCK_KEY
from codaf.protocols import CredentialBroker, LeaderLease
from codaf.security.child_env import build_child_env

DEFAULT_SKILL_SOURCE = Path(__file__).resolve().parents[3] / "skills" / "codaf" / "SKILL.md"


class OmnigentHostSupervisor:
    """Supervises `omni host --server <url>` strictly when opted in, under its own advisory lock."""

    def __init__(
        self,
        *,
        enabled: bool = False,
        server_url: str,
        lease: LeaderLease,
        broker: CredentialBroker,
        skill_install_dir: Path | None = None,
        process_spawner: Callable[[list[str]], Any] | None = None,
    ) -> None:
        self.enabled = enabled
        self.server_url = server_url.rstrip("/")
        self._lease = lease
        self._broker = broker
        self._skill_install_dir = skill_install_dir
        self._spawner = process_spawner
        self._running = False
        self._paused_for_auth = False
        self._restarts = 0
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
        return dest

    def build_host_argv(self) -> list[str]:
        omni_bin = shutil.which("omnigent") or shutil.which("omni") or "omni"
        return [omni_bin, "host", "--server", self.server_url]

    def status(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "running": self._running,
            "paused_for_auth": self._paused_for_auth,
            "server_url": self.server_url,
            "restarts": self._restarts,
            "advisory_lock_key": hex(OMNIGENT_ADVISORY_LOCK_KEY),
        }

    async def _spawn_host(self, argv: list[str]) -> Any:
        clean_env = build_child_env()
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
            if auth_state in {"UNAUTHENTICATED", "PAUSED_AUTH", "INTERACTIVE_OBO_ONLY"}:
                self._paused_for_auth = True
                self._running = False
                return self.status()

            await self._lease.acquire(OMNIGENT_ADVISORY_LOCK_KEY, holder="codaf-omnigent-host")
            self.install_path_a_skill()
            argv = self.build_host_argv()
            self._proc = await self._spawn_host(argv)
            self._paused_for_auth = False
            self._running = True
            return self.status()

    async def check_and_supervise_once(self) -> dict[str, Any]:
        """Single health check tick: pause on PAUSED_AUTH or restart crashed process."""
        if not self.enabled:
            return self.status()
        auth_state = await self._broker.auth_state()
        if auth_state in {"UNAUTHENTICATED", "PAUSED_AUTH", "INTERACTIVE_OBO_ONLY"}:
            await self.stop(paused_for_auth=True)
            return self.status()
        if self._paused_for_auth and not self._running:
            return await self.start()
        if self._running and self._proc is not None and self._proc.returncode is not None:
            self._restarts += 1
            argv = self.build_host_argv()
            self._proc = await self._spawn_host(argv)
        return self.status()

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
                    with contextlib.suppress(Exception):
                        await asyncio.wait_for(wait_fn(), timeout=2.0)
                    if proc.returncode is None:
                        if isinstance(pid, int) and pid > 0:
                            with contextlib.suppress(ProcessLookupError, PermissionError, OSError):
                                os.killpg(os.getpgid(pid), signal.SIGKILL)
                        kill_fn = getattr(proc, "kill", None)
                        if callable(kill_fn):
                            with contextlib.suppress(Exception):
                                kill_fn()
            self._running = False
            self._paused_for_auth = paused_for_auth
            await self._lease.release()
            return self.status()
