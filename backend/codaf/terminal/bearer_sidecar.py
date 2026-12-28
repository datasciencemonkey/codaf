"""0600 Unix-socket bearer sidecar for terminal `ug` CLI."""

from __future__ import annotations

import asyncio
import contextlib
import os
import tempfile
from pathlib import Path

from codaf.auth.obo_cache import OboTokenCache
from codaf.protocols import CredentialBroker
from codaf.terminal.bearer_source import TerminalBearerSource, obo_bearer_source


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
        bearer_source: TerminalBearerSource | None = None,
    ) -> None:
        self._bearer_source = bearer_source or TerminalBearerSource(
            obo_bearer_source(obo_cache, broker)
        )
        self._runtime_dir = runtime_dir
        self._owned_temp_dir: Path | None = None
        self._socket_path: Path | None = None
        self._server: asyncio.AbstractServer | None = None

    @property
    def socket_path(self) -> Path | None:
        return self._socket_path

    @property
    def bearer_source(self) -> TerminalBearerSource:
        return self._bearer_source

    async def has_bearer(self) -> bool:
        """Whether a bearer could be served right now (the value never leaves this process)."""
        return (await self.resolve_bearer()) is not None

    async def resolve_bearer(self) -> str | None:
        bearer = await self._bearer_source()
        return bearer.token if bearer is not None else None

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
