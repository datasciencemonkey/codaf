"""In-memory owner OBO token cache & 0600 Unix-socket bearer sidecar for terminal `ug` CLI."""

from __future__ import annotations

import asyncio
import contextlib
import os
import tempfile
import time
from collections.abc import Callable
from pathlib import Path

from codaf.protocols import CredentialBroker

DEFAULT_OBO_TTL_SECONDS = 3300.0  # Databricks Apps OBO tokens live ~1h; refresh continuously


class OboTokenCache:
    """Strictly in-memory holder for the owner's latest X-Forwarded-Access-Token (zero disk/DB)."""

    def __init__(
        self,
        *,
        ttl_seconds: float = DEFAULT_OBO_TTL_SECONDS,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._ttl = max(1.0, float(ttl_seconds))
        self._clock = time.monotonic if clock is None else clock
        self._token: str | None = None
        self._expires_at: float = 0.0
        self._listeners: list[Callable[[], None]] = []

    def add_listener(self, callback: Callable[[], None]) -> None:
        """Call ``callback`` (no args, never the token) when a bearer becomes available."""
        self._listeners.append(callback)

    def update(self, token: str | None) -> None:
        cleaned = (token or "").strip()
        if not cleaned or "\n" in cleaned or "\r" in cleaned:
            return
        was_valid = self.get() is not None
        self._token = cleaned
        self._expires_at = self._clock() + self._ttl
        if not was_valid:
            for callback in list(self._listeners):
                with contextlib.suppress(Exception):
                    callback()

    def get(self) -> str | None:
        if self._token is None:
            return None
        if self._clock() >= self._expires_at:
            self._token = None
            self._expires_at = 0.0
            return None
        return self._token

    def has_valid(self) -> bool:
        return self.get() is not None

    def clear(self) -> None:
        self._token = None
        self._expires_at = 0.0


class TerminalBearerSidecar:
    """0600 Unix-socket sidecar serving fresh OBO / CredentialBroker tokens to `ug` on demand.

    Zero secrets are written to disk or exported into PTY environment variables: `ug` invokes
    `DATABRICKS_BEARER_COMMAND` (`python -m codaf.terminal.bearer_helper`), which connects over
    this owner-only 0600 Unix socket and prints the current bearer to stdout.
    """

    def __init__(
        self,
        *,
        obo_cache: OboTokenCache,
        broker: CredentialBroker | None = None,
        runtime_dir: Path | None = None,
    ) -> None:
        self._obo_cache = obo_cache
        self._broker = broker
        self._runtime_dir = runtime_dir
        self._owned_temp_dir: Path | None = None
        self._socket_path: Path | None = None
        self._server: asyncio.AbstractServer | None = None

    @property
    def socket_path(self) -> Path | None:
        return self._socket_path

    async def has_bearer(self) -> bool:
        """Whether a bearer could be served right now (the value never leaves this process)."""
        return (await self.resolve_bearer()) is not None

    async def resolve_bearer(self) -> str | None:
        obo = self._obo_cache.get()
        if obo:
            return obo
        if self._broker is not None:
            try:
                state = await self._broker.auth_state()
                if state not in {"UNAUTHENTICATED", "INTERACTIVE_OBO_ONLY", "PAUSED_AUTH"}:
                    tok = (await self._broker.get_access_token()).strip()
                    if tok and "\n" not in tok and "\r" not in tok:
                        return tok
            except Exception:
                return None
        return None

    async def _handle_client(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> None:
        try:
            raw = await asyncio.wait_for(reader.readline(), timeout=2.0)
            cmd = raw.decode("utf-8", errors="ignore").strip()
            if cmd != "GET":
                writer.write(b"ERR invalid_command\n")
            else:
                token = await self.resolve_bearer()
                if token:
                    writer.write(f"OK {token}\n".encode())
                else:
                    writer.write(b"ERR no_active_databricks_session\n")
            await writer.drain()
        except Exception:
            with contextlib.suppress(Exception):
                writer.write(b"ERR internal_error\n")
                await writer.drain()
        finally:
            writer.close()
            with contextlib.suppress(Exception):
                await writer.wait_closed()

    async def start(self) -> Path:
        if self._server is not None and self._socket_path is not None:
            return self._socket_path

        if self._runtime_dir is None:
            base = Path(tempfile.mkdtemp(prefix="codaf_bearer_"))
            self._owned_temp_dir = base
        else:
            base = self._runtime_dir
            base.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(base, 0o700)

        sock_path = base / "bearer.sock"
        if sock_path.exists():
            sock_path.unlink()

        old_umask = os.umask(0o077)
        try:
            self._server = await asyncio.start_unix_server(
                self._handle_client,
                path=str(sock_path),
            )
            os.chmod(sock_path, 0o600)
        finally:
            os.umask(old_umask)

        self._socket_path = sock_path
        return sock_path

    async def aclose(self) -> None:
        if self._server is not None:
            self._server.close()
            with contextlib.suppress(Exception):
                await self._server.wait_closed()
            self._server = None
        if self._socket_path is not None:
            with contextlib.suppress(OSError):
                self._socket_path.unlink()
            self._socket_path = None
        if self._owned_temp_dir is not None:
            with contextlib.suppress(OSError):
                self._owned_temp_dir.rmdir()
            self._owned_temp_dir = None
