"""Async PTY session manager with FD-fenced WS detach & SIGTERM/SIGKILL reaping."""

from __future__ import annotations

import asyncio
import contextlib
import fcntl
import os
import pty
import signal
import struct
import termios
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from codaf.terminal.capacity import CapacityGuard
from codaf.terminal.env import build_safe_pty_env

_SIGTERM_GRACE_SECONDS = 0.5


@dataclass(slots=True)
class PtySession:
    session_id: str
    pid: int
    master_fd: int
    shell: str
    ssh_command: str | None = None
    ws_attached: bool = False
    fd_closed: bool = False
    closed: asyncio.Event = field(default_factory=asyncio.Event)
    ws_detach: Callable[[], Awaitable[None]] | None = None


class PtySessionManager:
    """Manages capacity-guarded browser PTY sessions with scrubbed environments."""

    def __init__(
        self,
        *,
        capacity: CapacityGuard | None = None,
        extra_env_provider: Callable[[], dict[str, str]] | None = None,
    ) -> None:
        self._capacity = capacity or CapacityGuard()
        self._extra_env_provider = extra_env_provider
        self._sessions: dict[str, PtySession] = {}

    @property
    def max_sessions(self) -> int:
        return self._capacity.max_sessions

    async def create_session(
        self,
        *,
        shell: str = "/bin/sh",
        ssh_command: str | None = None,
    ) -> dict[str, Any]:
        await self.reap_exited_sessions()
        session_id = f"term_{uuid.uuid4().hex[:10]}"
        await self._capacity.admit(session_id)
        extra_env = self._extra_env_provider() if self._extra_env_provider is not None else None
        try:
            pid, master_fd = pty.fork()
            if pid == 0:
                try:
                    env = build_safe_pty_env(extra_safe=extra_env)
                    os.execve(shell, [shell], env)  # noqa: S606
                except BaseException:
                    os._exit(127)
            os.set_blocking(master_fd, False)
            sess = PtySession(
                session_id=session_id,
                pid=pid,
                master_fd=master_fd,
                shell=shell,
                ssh_command=ssh_command,
            )
            self._sessions[session_id] = sess
            return {
                "session_id": session_id,
                "pid": pid,
                "shell": shell,
                "ssh_command": ssh_command,
            }
        except Exception:
            await self._capacity.release(session_id)
            raise

    async def _detach_and_close_fd(self, sess: PtySession) -> None:
        """Fence FD lifecycle: detach & close attached WS bridge BEFORE calling os.close(fd)."""
        sess.closed.set()
        detach_cb = sess.ws_detach
        sess.ws_detach = None
        if detach_cb is not None:
            with contextlib.suppress(Exception):
                await detach_cb()
        if not sess.fd_closed:
            sess.fd_closed = True
            with contextlib.suppress(OSError):
                os.close(sess.master_fd)

    async def _terminate_and_reap(self, pid: int) -> None:
        """Terminate process group/child with SIGTERM, escalating to SIGKILL + blocking reap."""

        def _reaped_now() -> bool:
            try:
                waited, _ = os.waitpid(pid, os.WNOHANG)
                return waited != 0
            except ChildProcessError:
                return True

        def _signal_group(sig: signal.Signals) -> None:
            # Only the child's own session group: right after fork, before the child's setsid(),
            # getpgid(pid) is still the server's group, and killpg on it would kill CoDAF itself.
            with contextlib.suppress(ProcessLookupError, PermissionError, OSError):
                pgid = os.getpgid(pid)
                if pgid == pid and pgid != os.getpgrp():
                    os.killpg(pgid, sig)

        if _reaped_now():
            return
        _signal_group(signal.SIGTERM)
        with contextlib.suppress(ProcessLookupError):
            os.kill(pid, signal.SIGTERM)

        deadline = time.monotonic() + _SIGTERM_GRACE_SECONDS
        while time.monotonic() < deadline:
            if _reaped_now():
                return
            await asyncio.sleep(0.025)

        _signal_group(signal.SIGKILL)
        with contextlib.suppress(ProcessLookupError):
            os.kill(pid, signal.SIGKILL)

        def _blocking_reap() -> None:
            with contextlib.suppress(ChildProcessError):
                os.waitpid(pid, 0)

        await asyncio.to_thread(_blocking_reap)

    async def reap_exited_sessions(self) -> list[str]:
        """Reap any PTY child processes that exited voluntarily and free their capacity slots."""
        dead_ids: list[str] = []
        for sid, sess in list(self._sessions.items()):
            try:
                waited_pid, _status = os.waitpid(sess.pid, os.WNOHANG)
                if waited_pid != 0:
                    dead_ids.append(sid)
            except ChildProcessError:
                dead_ids.append(sid)
        for sid in dead_ids:
            sess = self._sessions.pop(sid, None)
            if sess is not None:
                await self._detach_and_close_fd(sess)
                await self._capacity.release(sid)
        return dead_ids

    def try_attach_ws(self, session_id: str) -> bool:
        """Atomically claim the single active WebSocket attachment for a PTY session."""
        sess = self._sessions.get(session_id)
        if sess is None or sess.ws_attached or sess.closed.is_set():
            return False
        sess.ws_attached = True
        return True

    def register_ws_detach(
        self,
        session_id: str,
        detach_cb: Callable[[], Awaitable[None]],
    ) -> None:
        """Register async teardown callback awaited before master_fd is closed."""
        sess = self._sessions.get(session_id)
        if sess is not None:
            sess.ws_detach = detach_cb

    def detach_ws(self, session_id: str) -> None:
        """Release the active WebSocket attachment for a PTY session."""
        sess = self._sessions.get(session_id)
        if sess is not None:
            sess.ws_attached = False
            sess.ws_detach = None

    def list_sessions(self) -> list[dict[str, Any]]:
        return [
            {
                "session_id": s.session_id,
                "pid": s.pid,
                "shell": s.shell,
                "ssh_command": s.ssh_command,
            }
            for s in self._sessions.values()
        ]

    def get_session(self, session_id: str) -> PtySession | None:
        return self._sessions.get(session_id)

    def resize(self, session_id: str, *, rows: int, cols: int) -> bool:
        sess = self._sessions.get(session_id)
        if sess is None or sess.fd_closed or sess.closed.is_set():
            return False
        winsize = struct.pack("HHHH", max(1, rows), max(1, cols), 0, 0)
        with contextlib.suppress(OSError):
            fcntl.ioctl(sess.master_fd, termios.TIOCSWINSZ, winsize)
        return True

    async def close_session(self, session_id: str) -> bool:
        sess = self._sessions.pop(session_id, None)
        if sess is None:
            return False
        # CRITICAL (A1): detach WS & remove fd reader BEFORE closing master_fd!
        await self._detach_and_close_fd(sess)
        await self._terminate_and_reap(sess.pid)
        await self._capacity.release(session_id)
        return True
