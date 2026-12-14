"""Peer-IP filtering middleware rejecting all container-local addresses in production."""

from __future__ import annotations

import ipaddress
import socket
from collections.abc import Iterable
from typing import Any

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from codaf.config import ConfigurationError, PeerPolicy, Settings

IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address


def normalize_ip(raw: str) -> IPAddress:
    """Parse an IP string, stripping IPv6 zone IDs and unwrapping IPv4-mapped IPv6."""
    cleaned = raw.strip().split("%", 1)[0]
    addr = ipaddress.ip_address(cleaned)
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        return addr.ipv4_mapped
    return addr


def enumerate_local_ips(*, require_psutil: bool = False) -> frozenset[IPAddress]:
    """Enumerate every IP address bound to any local network interface."""
    found: set[IPAddress] = set()
    try:
        import psutil

        for addrs in psutil.net_if_addrs().values():
            for item in addrs:
                if item.family in (socket.AF_INET, socket.AF_INET6) and item.address:
                    try:
                        found.add(normalize_ip(item.address))
                    except ValueError:
                        continue
    except Exception as exc:
        if require_psutil:
            raise ConfigurationError(
                f"psutil local network interface enumeration failed under reject_local: {exc}"
            ) from exc

    try:
        hostname = socket.gethostname()
        for info in socket.getaddrinfo(hostname, None):
            sockaddr = info[4]
            if sockaddr:
                try:
                    found.add(normalize_ip(str(sockaddr[0])))
                except ValueError:
                    continue
    except OSError:
        pass
    return frozenset(found)


def is_rejected_local(addr: IPAddress, local_ips: Iterable[IPAddress]) -> bool:
    """Return True if addr is loopback (127.0.0.0/8 or ::1), link-local, unspecified, or local."""
    if addr.is_loopback or addr.is_link_local or addr.is_unspecified:
        return True
    return addr in local_ips


class PeerPolicyMiddleware:
    """Pure ASGI middleware enforcing CODAF_PEER_POLICY on the main TCP listener."""

    def __init__(
        self,
        app: ASGIApp,
        settings: Settings,
        local_ips: frozenset[IPAddress] | None = None,
    ) -> None:
        self.app = app
        self.settings = settings
        require_psutil = (
            not self.settings.dev_mode and self.settings.peer_policy is PeerPolicy.REJECT_LOCAL
        )
        self.local_ips = (
            enumerate_local_ips(require_psutil=require_psutil) if local_ips is None else local_ips
        )
        if (
            not self.settings.dev_mode
            and self.settings.peer_policy is PeerPolicy.REJECT_LOCAL
            and not self.local_ips
        ):
            raise ConfigurationError(
                "PeerPolicyMiddleware failed closed: local interface IP enumeration returned "
                "empty under CODAF_PEER_POLICY=reject_local (ensure psutil is installed)."
            )

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        scope_type = scope["type"]
        if scope_type not in {"http", "websocket"}:
            await self.app(scope, receive, send)
            return

        # Allow local platform liveness & readiness probes on read-only /api/health*
        if (
            scope_type == "http"
            and scope.get("method", "").upper() == "GET"
            and scope.get("path") in {"/api/health", "/api/health/ready"}
        ):
            await self.app(scope, receive, send)
            return

        policy = self.settings.peer_policy
        if self.settings.dev_mode or policy is PeerPolicy.OFF:
            await self.app(scope, receive, send)
            return

        client = scope.get("client")
        peer_host = client[0] if client and len(client) >= 1 else None
        if not peer_host:
            await self._deny(scope_type, receive, send, "Missing peer client address")
            return

        try:
            peer_ip = normalize_ip(peer_host)
        except ValueError:
            await self._deny(scope_type, receive, send, "Invalid peer client address")
            return

        if policy is PeerPolicy.REJECT_LOCAL:
            if is_rejected_local(peer_ip, self.local_ips):
                await self._deny(
                    scope_type,
                    receive,
                    send,
                    "Direct container-local peer connections are rejected",
                )
                return
        elif policy is PeerPolicy.ALLOW_CIDRS:
            if not any(peer_ip in net for net in self.settings.allowed_peer_cidrs):
                await self._deny(scope_type, receive, send, "Peer address outside allowed CIDRs")
                return

        await self.app(scope, receive, send)

    @staticmethod
    async def _deny(scope_type: str, receive: Receive, send: Send, detail: str) -> None:
        if scope_type == "websocket":
            msg: Message = {"type": "websocket.close", "code": 4403, "reason": detail}
            await send(msg)
            return
        response: Any = JSONResponse({"detail": detail}, status_code=403)
        await response({"type": "http"}, receive, send)
