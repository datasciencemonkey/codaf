"""Pure-ASGI trust-boundary middleware: owner check, JWKS, Origin, CSRF, body hash, CSP."""

from __future__ import annotations

import hashlib
import hmac
import logging
from collections.abc import Awaitable, Callable
from typing import Any

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from codaf.config import Settings

logger = logging.getLogger(__name__)

MUTATING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
JwksVerifier = Callable[[str], Awaitable[bool]]


def issue_csrf_token(secret: str, owner_user: str) -> str:
    """Derive a deterministic HMAC-SHA256 CSRF token bound to secret and owner_user."""
    return hmac.new(
        secret.encode("utf-8"),
        f"codaf-csrf:{owner_user}".encode(),
        hashlib.sha256,
    ).hexdigest()


def verify_csrf_token(secret: str, owner_user: str, token: str | None) -> bool:
    """Constant-time verification of X-CoDAF-CSRF token."""
    if not token:
        return False
    expected = issue_csrf_token(secret, owner_user)
    return hmac.compare_digest(expected, token.strip())


def build_csp_header(app_host: str, *, dev_mode: bool = False) -> str:
    """Build CoDAF's strict Content-Security-Policy header scoped to app_host."""
    host = app_host.strip() or "localhost"
    connect_src = f"'self' ws://{host} wss://{host}" if dev_mode else f"'self' wss://{host}"
    return (
        "default-src 'self'; "
        "script-src 'self'; "
        "style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data:; "
        "media-src 'none'; "
        f"connect-src {connect_src}; "
        "object-src 'none'; "
        "base-uri 'none'; "
        "form-action 'self'; "
        "frame-ancestors 'none'"
    )


_SINGLETON_PROXY_HEADERS = frozenset({"x-forwarded-user", "x-forwarded-access-token"})


def _parse_headers_checked(scope: Scope) -> tuple[dict[str, str], str | None]:
    """Parse headers and reject duplicate or comma-stuffed X-Forwarded-* identity headers."""
    out: dict[str, str] = {}
    counts: dict[str, int] = {}
    for raw_k, raw_v in scope.get("headers", []):
        k = raw_k.decode("latin1").lower()
        v = raw_v.decode("latin1")
        if k in _SINGLETON_PROXY_HEADERS:
            counts[k] = counts.get(k, 0) + 1
            if counts[k] > 1:
                return {}, f"Duplicate {k} header rejected"
            if k == "x-forwarded-user" and "," in v:
                return {}, "Multiple values in x-forwarded-user header rejected"
        out[k] = v
    return out, None


class TrustBoundaryMiddleware:
    """Enforces owner_browser principal, JWKS hook, Origin, CSRF, body hashing, and CSP."""

    def __init__(
        self,
        app: ASGIApp,
        settings: Settings,
        jwks_verifier: JwksVerifier | None = None,
    ) -> None:
        self.app = app
        self.settings = settings
        self.jwks_verifier = jwks_verifier
        self._csp = build_csp_header(settings.app_host, dev_mode=settings.dev_mode).encode("latin1")

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        scope_type = scope["type"]
        if scope_type not in {"http", "websocket"}:
            await self.app(scope, receive, send)
            return

        state = scope.setdefault("state", {})

        async def send_with_security_headers(message: Message) -> None:
            if scope_type == "http" and message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                existing = {k.lower() for k, _ in headers}
                if b"content-security-policy" not in existing:
                    headers.append((b"content-security-policy", self._csp))
                if b"x-content-type-options" not in existing:
                    headers.append((b"x-content-type-options", b"nosniff"))
                if b"referrer-policy" not in existing:
                    headers.append((b"referrer-policy", b"no-referrer"))
                message = {**message, "headers": headers}
            await send(message)

        method = scope.get("method", "").upper() if scope_type == "http" else "WEBSOCKET"
        path = scope.get("path", "")

        # Liveness and readiness probes are unauthenticated read-only
        if (
            scope_type == "http"
            and method == "GET"
            and path in {"/api/health", "/api/health/ready"}
        ):
            state["principal"] = "anonymous_health"
            await self.app(scope, receive, send_with_security_headers)
            return

        headers, dup_err = _parse_headers_checked(scope)
        if dup_err is not None:
            await self._deny(scope_type, receive, send_with_security_headers, 400, dup_err)
            return
        forwarded_user = headers.get("x-forwarded-user", "").strip()
        if not forwarded_user and self.settings.dev_mode:
            forwarded_user = self.settings.owner_user

        if not forwarded_user or not hmac.compare_digest(forwarded_user, self.settings.owner_user):
            await self._deny(
                scope_type, receive, send_with_security_headers, 403, "Owner authentication failed"
            )
            return

        if self.jwks_verifier is not None:
            access_token = headers.get("x-forwarded-access-token", "").strip()
            if not access_token:
                logger.warning("JWKS reject: missing x-forwarded-access-token header")
                await self._deny(
                    scope_type,
                    receive,
                    send_with_security_headers,
                    403,
                    "Access token JWKS verification failed",
                )
                return
            if not await self.jwks_verifier(access_token):
                await self._deny(
                    scope_type,
                    receive,
                    send_with_security_headers,
                    403,
                    "Access token JWKS verification failed",
                )
                return

        state["principal"] = "owner_browser"
        state["owner_user"] = forwarded_user
        obo_cache = getattr(getattr(scope.get("app"), "state", None), "obo_token_cache", None)
        if obo_cache is not None:
            obo_cache.update(headers.get("x-forwarded-access-token"))

        is_mutating_http = scope_type == "http" and method in MUTATING_METHODS
        if scope_type == "websocket" or is_mutating_http:
            origin = headers.get("origin", "").strip().rstrip("/")
            if not origin or origin not in self.settings.allowed_origins:
                await self._deny(
                    scope_type,
                    receive,
                    send_with_security_headers,
                    403,
                    "Origin header missing or not allowed",
                )
                return

        if is_mutating_http:
            csrf_token = headers.get("x-codaf-csrf")
            if not verify_csrf_token(self.settings.csrf_secret, forwarded_user, csrf_token):
                await self._deny(
                    scope_type,
                    receive,
                    send_with_security_headers,
                    403,
                    "Missing or invalid X-CoDAF-CSRF token",
                )
                return

            # Buffer and hash raw request body with strict size cap (1 MB default)
            chunks: list[bytes] = []
            total_bytes = 0
            while True:
                event = await receive()
                if event["type"] == "http.disconnect":
                    return
                chunk = event.get("body", b"")
                total_bytes += len(chunk)
                if total_bytes > self.settings.max_body_bytes:
                    await self._deny(
                        scope_type,
                        receive,
                        send_with_security_headers,
                        413,
                        "Request body exceeds maximum allowed size",
                    )
                    return
                if chunk:
                    chunks.append(chunk)
                if not event.get("more_body", False):
                    break

            raw_body = b"".join(chunks)
            state["raw_body_sha256"] = hashlib.sha256(raw_body).hexdigest()

            sent_body = False

            async def replay_receive() -> Message:
                nonlocal sent_body
                if not sent_body:
                    sent_body = True
                    return {"type": "http.request", "body": raw_body, "more_body": False}
                return {"type": "http.disconnect"}

            await self.app(scope, replay_receive, send_with_security_headers)
            return

        await self.app(scope, receive, send_with_security_headers)

    @staticmethod
    async def _deny(
        scope_type: str,
        receive: Receive,
        send: Send,
        status_code: int,
        detail: str,
    ) -> None:
        if scope_type == "websocket":
            msg: Message = {"type": "websocket.close", "code": 4403, "reason": detail}
            await send(msg)
            return
        response: Any = JSONResponse({"detail": detail}, status_code=status_code)
        await response({"type": "http"}, receive, send)
