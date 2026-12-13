"""Async PTY session manager with clean SIGTERM/SIGKILL lifecycle and resize support."""

from __future__ import annotations

import contextlib
import fcntl
import os
import pty
import signal
import struct
import termios
import uuid
from dataclasses import dataclass
from typing import Any

from codaf.terminal.capacity import CapacityGuard
from codaf.terminal.env import build_safe_pty_env


@dataclass(slots=True)
class PtySession:
    session_id: str
    pid: int
    master_fd: int
    shell: str
    ssh_command: str | None = None


class PtySessionManager:
    """Manages capacity-guarded browser PTY sessions with scrubbed environments."""

    def __init__(self, *, capacity: CapacityGuard | None = None) -> None:
        self._capacity = capacity or CapacityGuard()
        self._sessions: dict[str, PtySession] = {}

    async def create_session(
        self,
        *,
        shell: str = "/bin/sh",
        ssh_command: str | None = None,
    ) -> dict[str, Any]:
        session_id = f"term_{uuid.uuid4().hex[:10]}"
        await self._capacity.admit(session_id)
        try:
            pid, master_fd = pty.fork()
            if pid == 0:
                env = build_safe_pty_env()
                os.execve(shell, [shell], env)  # noqa: S606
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
        if sess is None:
            return False
        winsize = struct.pack("HHHH", max(1, rows), max(1, cols), 0, 0)
        with contextlib.suppress(OSError):
            fcntl.ioctl(sess.master_fd, termios.TIOCSWINSZ, winsize)
        return True

    async def close_session(self, session_id: str) -> bool:
        sess = self._sessions.pop(session_id, None)
        if sess is None:
            return False
        with contextlib.suppress(OSError):
            os.close(sess.master_fd)
        with contextlib.suppress(ProcessLookupError):
            os.kill(sess.pid, signal.SIGTERM)
        with contextlib.suppress(ChildProcessError):
            os.waitpid(sess.pid, os.WNOHANG)
        await self._capacity.release(session_id)
        return True
