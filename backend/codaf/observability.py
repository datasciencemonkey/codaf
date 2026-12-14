"""Outermost X-Request-ID, security headers, JSON audit logs & ErrorEnvelope (#43, #62)."""

from __future__ import annotations

import json
import logging
import re
import time
import uuid
from typing import Any

import psycopg
from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from codaf.config import Settings
from codaf.execution.in_app import InAppDisabledError

logger = logging.getLogger("codaf.audit")

_SAFE_REQ_ID_RE = re.compile(r"^[A-Za-z0-9_.-]{4,64}$")

STATUS_TO_CODE: dict[int, str] = {
    400: "BAD_REQUEST",
    401: "UNAUTHORIZED",
    403: "FORBIDDEN",
    404: "NOT_FOUND",
    409: "CONFLICT",
    413: "PAYLOAD_TOO_LARGE",
    422: "VALIDATION_ERROR",
    429: "RATE_LIMITED",
    502: "UPSTREAM_ERROR",
    503: "SERVICE_UNAVAILABLE",
}


def emit_security_audit(
    event: str,
    *,
    actor: str | None = None,
    request_id: str | None = None,
    details: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Emit a token-free structured JSON security audit log record."""
    record: dict[str, Any] = {
        "audit_event": event,
        "actor": actor or "unknown",
        "request_id": request_id,
        "ts": round(time.time(), 3),
        "details": details or {},
    }
    logger.info(json.dumps(record, sort_keys=True, default=str))
    return record


def build_error_envelope(
    *,
    status_code: int,
    message: str,
    request_id: str | None = None,
    code: str | None = None,
    details: Any = None,
) -> dict[str, Any]:
    """Build backward-compatible uniform ErrorEnvelope with both `detail` and `error`."""
    err_obj: dict[str, Any] = {
        "code": code or STATUS_TO_CODE.get(status_code, "INTERNAL_ERROR"),
        "message": message,
        "request_id": request_id,
    }
    if details is not None:
        err_obj["details"] = details
    return {"detail": message, "error": err_obj}


def register_error_handlers(app: FastAPI) -> None:
    """Register uniform machine-readable ErrorEnvelope handlers on the FastAPI app."""

    @app.exception_handler(HTTPException)
    async def _http_exc_handler(request: Request, exc: HTTPException) -> JSONResponse:
        req_id = str(request.scope.get("state", {}).get("request_id") or "")
        msg = exc.detail if isinstance(exc.detail, str) else json.dumps(exc.detail)
        body = build_error_envelope(
            status_code=exc.status_code,
            message=msg,
            request_id=req_id or None,
        )
        headers = dict(exc.headers or {})
        if exc.status_code == 503 and "Retry-After" not in headers:
            headers["Retry-After"] = "5"
        return JSONResponse(status_code=exc.status_code, content=body, headers=headers)

    @app.exception_handler(RequestValidationError)
    async def _validation_exc_handler(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        req_id = str(request.scope.get("state", {}).get("request_id") or "")
        body = build_error_envelope(
            status_code=422,
            message="Request payload validation failed",
            request_id=req_id or None,
            code="VALIDATION_ERROR",
            details=exc.errors(),
        )
        return JSONResponse(status_code=422, content=body)

    @app.exception_handler(psycopg.OperationalError)
    async def _db_down_handler(request: Request, exc: psycopg.OperationalError) -> JSONResponse:
        req_id = str(request.scope.get("state", {}).get("request_id") or "")
        emit_security_audit("db_unavailable", request_id=req_id, details={"error": str(exc)[:200]})
        body = build_error_envelope(
            status_code=503,
            message="Database temporarily unavailable",
            request_id=req_id or None,
            code="SERVICE_UNAVAILABLE",
        )
        return JSONResponse(status_code=503, content=body, headers={"Retry-After": "5"})

    @app.exception_handler(InAppDisabledError)
    async def _in_app_disabled_handler(
        request: Request, exc: InAppDisabledError
    ) -> JSONResponse:
        req_id = str(request.scope.get("state", {}).get("request_id") or "")
        body = build_error_envelope(
            status_code=503,
            message=str(exc),
            request_id=req_id or None,
            code="SERVICE_UNAVAILABLE",
        )
        return JSONResponse(status_code=503, content=body, headers={"Retry-After": "5"})


class SecurityHeadersAndRequestIdMiddleware:
    """Outermost pure-ASGI middleware adding X-Request-ID, security headers & structured logs."""

    def __init__(self, app: ASGIApp, *, settings: Settings) -> None:
        self.app = app
        self.settings = settings

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in {"http", "websocket"}:
            await self.app(scope, receive, send)
            return

        raw_req_id = ""
        for k, v in scope.get("headers", []):
            if k.decode("latin1").lower() == "x-request-id":
                raw_req_id = v.decode("latin1").strip()
                break
        req_id = (
            raw_req_id
            if _SAFE_REQ_ID_RE.fullmatch(raw_req_id)
            else f"req_{uuid.uuid4().hex[:12]}"
        )
        scope.setdefault("state", {})["request_id"] = req_id

        if scope["type"] == "websocket":
            await self.app(scope, receive, send)
            return

        path = str(scope.get("path") or "")
        method = str(scope.get("method") or "GET")
        t0 = time.monotonic()
        status_holder = {"status": 500}

        async def _send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                status_holder["status"] = int(message.get("status", 200))
                headers = list(message.get("headers", []))
                present = {k.decode("latin1").lower() for k, _ in headers}

                def _add(name: str, value: str) -> None:
                    if name.lower() not in present:
                        headers.append((name.lower().encode("latin1"), value.encode("latin1")))
                        present.add(name.lower())

                _add("x-request-id", req_id)
                _add("x-content-type-options", "nosniff")
                _add("referrer-policy", "no-referrer")
                _add(
                    "permissions-policy",
                    "camera=(), microphone=(), geolocation=(), payment=()",
                )
                _add("cross-origin-opener-policy", "same-origin")
                _add("cross-origin-resource-policy", "same-origin")
                if not self.settings.dev_mode:
                    _add(
                        "strict-transport-security",
                        "max-age=31536000; includeSubDomains",
                    )
                if path.startswith("/api/"):
                    _add("cache-control", "no-store")
                message = {**message, "headers": headers}
            await send(message)

        try:
            await self.app(scope, receive, _send_with_headers)
        finally:
            elapsed_ms = round((time.monotonic() - t0) * 1000, 2)
            logger.info(
                json.dumps(
                    {
                        "event": "http_request",
                        "request_id": req_id,
                        "method": method,
                        "path": path,
                        "status": status_holder["status"],
                        "duration_ms": elapsed_ms,
                    },
                    sort_keys=True,
                )
            )
