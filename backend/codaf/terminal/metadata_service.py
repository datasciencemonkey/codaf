"""Loopback Databricks unified-auth `metadata-service` endpoint for Browser Terminal PTYs (#121).

Plain `databricks ...` (CLI v1.31.0, Go SDK) and Python SDK clients in a PTY run with
`DATABRICKS_AUTH_TYPE=metadata-service` + `DATABRICKS_METADATA_SERVICE_URL` pointing here, so they
authenticate as the owner with zero login and zero token material in env or on disk.

Protocol, matched against databricks-sdk-go `config/auth_metadata_service.go` and databricks-sdk-py
`MetadataServiceTokenSource`:
- The client GETs the URL with `X-Databricks-Metadata-Version: 1` and `X-Databricks-Host: <host>`.
- The Go SDK only accepts `localhost` / `127.0.0.1` URLs (we bind and advertise `127.0.0.1`).
- The server MUST 4xx on a missing/unsupported version and on a host that doesn't match.
- Success is `{"access_token", "token_type": "Bearer", "expires_on": <int unix seconds>}`
  (Go parses `expires_on` as `json.Number.Int64()`, Python with `datetime.fromtimestamp`).

Hardening: an unguessable per-boot path segment (constant-time compared), loopback-only bind,
`Host` header pinned to the loopback authority (DNS rebinding), small header caps and timeouts,
`Cache-Control: no-store`, and tokens / the path secret never reach a log line.
"""

from __future__ import annotations

import asyncio
import contextlib
import hmac
import json
import logging
import secrets
from urllib.parse import urlsplit

from codaf.terminal.bearer_source import BearerSource

logger = logging.getLogger(__name__)

METADATA_SERVICE_VERSION = "1"
VERSION_HEADER = "x-databricks-metadata-version"
HOST_HEADER = "x-databricks-host"
LOOPBACK_HOST = "127.0.0.1"
_MAX_HEAD_BYTES = 8192
_READ_TIMEOUT_SECONDS = 2.0
_DEFAULT_BEARER_TIMEOUT_SECONDS = 8.0  # under the SDKs' 10s metadata-service client timeout
_DEFAULT_MAX_CONNECTIONS = 32
_CLOSE_TIMEOUT_SECONDS = 2.0
_REASONS = {
    200: "OK",
    400: "Bad Request",
    403: "Forbidden",
    404: "Not Found",
    405: "Method Not Allowed",
    431: "Request Header Fields Too Large",
    500: "Internal Server Error",
    503: "Service Unavailable",
}


def canonical_host(value: str) -> tuple[str, str, int] | None:
    """(scheme, hostname, port) for a workspace host, with https:// assumed when bare."""
    cleaned = (value or "").strip()
    if not cleaned:
        return None
    if "://" not in cleaned:
        cleaned = f"https://{cleaned}"
    try:
        parts = urlsplit(cleaned)
        port = parts.port
    except ValueError:
        return None
    scheme = parts.scheme.lower()
    if scheme not in {"http", "https"} or not parts.hostname:
        return None
    if parts.path not in {"", "/"} or parts.query or parts.fragment or parts.username:
        return None
    return (scheme, parts.hostname.lower(), port or (443 if scheme == "https" else 80))


class TerminalMetadataService:
    """Owner-bearer metadata-service endpoint bound to 127.0.0.1 on an ephemeral port."""

    def __init__(
        self,
        *,
        workspace_host: str,
        bearer_source: BearerSource,
        path_token: str | None = None,
        bearer_timeout_seconds: float = _DEFAULT_BEARER_TIMEOUT_SECONDS,
        max_connections: int = _DEFAULT_MAX_CONNECTIONS,
    ) -> None:
        self._workspace = canonical_host(workspace_host)
        self._bearer_source = bearer_source
        self._bearer_timeout = bearer_timeout_seconds
        self._max_connections = max(1, max_connections)
        self._path = "/" + (path_token or secrets.token_urlsafe(32))
        self._server: asyncio.AbstractServer | None = None
        self._port: int | None = None
        self._writers: set[asyncio.StreamWriter] = set()

    @property
    def url(self) -> str | None:
        if self._server is None or self._port is None:
            return None
        return f"http://{LOOPBACK_HOST}:{self._port}{self._path}"

    @property
    def bound_host(self) -> str | None:
        if self._server is None or not self._server.sockets:
            return None
        return str(self._server.sockets[0].getsockname()[0])

    async def start(self) -> str:
        if self._server is not None and self.url is not None:
            return self.url
        self._server = await asyncio.start_server(
            self._handle_client, host=LOOPBACK_HOST, port=0, limit=_MAX_HEAD_BYTES * 2
        )
        self._port = int(self._server.sockets[0].getsockname()[1])
        return self.url or ""

    async def aclose(self) -> None:
        server, self._server, self._port = self._server, None, None
        if server is not None:
            server.close()
            # Python 3.12+ wait_closed() waits for every open connection: drop them first.
            for writer in list(self._writers):
                writer.transport.abort()
            with contextlib.suppress(Exception):
                await asyncio.wait_for(server.wait_closed(), timeout=_CLOSE_TIMEOUT_SECONDS)

    # ------------------------------------------------------------------ protocol
    async def respond(
        self, method: str, target: str, headers: dict[str, list[str]]
    ) -> tuple[int, dict[str, object]]:
        """Pure request -> (status, JSON body) decision; never raises, never logs secrets."""
        if not hmac.compare_digest(target.encode(), self._path.encode()):
            return 404, {"error": "not_found"}
        if method != "GET":
            return 405, {"error": "method_not_allowed"}
        authority = headers.get("host", [])
        if len(authority) != 1 or not self._is_loopback_authority(authority[0]):
            return 403, {"error": "forbidden_host"}
        version = headers.get(VERSION_HEADER, [])
        if version != [METADATA_SERVICE_VERSION]:
            return 400, {"error": "unsupported_metadata_version"}
        requested = headers.get(HOST_HEADER, [])
        if len(requested) != 1 or not requested[0].strip():
            return 400, {"error": "missing_databricks_host"}
        if self._workspace is None or canonical_host(requested[0]) != self._workspace:
            return 403, {"error": "workspace_host_mismatch"}
        try:
            bearer = await asyncio.wait_for(self._bearer_source(), timeout=self._bearer_timeout)
        except TimeoutError:
            bearer = None
        if bearer is None:
            return 503, {"error": "no_active_databricks_session"}
        return 200, {
            "access_token": bearer.token,
            "token_type": "Bearer",
            "expires_on": int(bearer.expires_on),
        }

    def _is_loopback_authority(self, value: str) -> bool:
        host, _, port = value.strip().lower().rpartition(":")
        return host in {LOOPBACK_HOST, "localhost"} and port == str(self._port)

    # ------------------------------------------------------------------ transport
    async def _handle_client(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        if len(self._writers) >= self._max_connections:
            await self._send(writer, 503, {"error": "too_many_connections"})
            return
        self._writers.add(writer)
        try:
            status = 500
            body: dict[str, object] = {"error": "internal_error"}
            try:
                parsed = await self._read_head(reader)
                if isinstance(parsed, int):
                    status, body = parsed, {"error": "bad_request"}
                else:
                    status, body = await self.respond(*parsed)
            except Exception as exc:  # never echo request data or tokens
                logger.warning("metadata-service request failed: %s", type(exc).__name__)
            logger.debug("metadata-service responded %s", status)
            await self._send(writer, status, body)
        finally:
            self._writers.discard(writer)

    @staticmethod
    async def _send(
        writer: asyncio.StreamWriter, status: int, body: dict[str, object]
    ) -> None:
        payload = json.dumps(body).encode()
        head = (
            f"HTTP/1.1 {status} {_REASONS.get(status, 'Error')}\r\n"
            "Content-Type: application/json\r\n"
            "Cache-Control: no-store\r\n"
            "Pragma: no-cache\r\n"
            f"Content-Length: {len(payload)}\r\n"
            "Connection: close\r\n\r\n"
        ).encode()
        with contextlib.suppress(Exception):
            writer.write(head + payload)
            await writer.drain()
        writer.close()
        with contextlib.suppress(Exception):
            await writer.wait_closed()

    async def _read_head(
        self, reader: asyncio.StreamReader
    ) -> tuple[str, str, dict[str, list[str]]] | int:
        try:
            raw = await asyncio.wait_for(
                reader.readuntil(b"\r\n\r\n"), timeout=_READ_TIMEOUT_SECONDS
            )
        except asyncio.LimitOverrunError:
            return 431
        except (asyncio.IncompleteReadError, TimeoutError):
            return 400
        if len(raw) > _MAX_HEAD_BYTES:
            return 431
        try:
            text = raw.decode("latin-1")
        except UnicodeDecodeError:
            return 400
        lines = text.split("\r\n")
        request_line = lines[0].split(" ")
        if len(request_line) != 3 or not request_line[2].startswith("HTTP/1."):
            return 400
        method, target, _version = request_line
        headers: dict[str, list[str]] = {}
        for line in lines[1:]:
            if not line:
                continue
            name, sep, value = line.partition(":")
            if not sep or not name or name != name.strip():
                return 400
            headers.setdefault(name.lower(), []).append(value.strip())
        return method, target, headers
