"""Core liveness (/api/health), readiness (/api/health/ready), and owner identity (/api/me)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from codaf import __version__
from codaf.auth.middleware import issue_csrf_token
from codaf.config import Settings
from codaf.db.pool import request_db_connection

router = APIRouter(tags=["core"])


@router.get("/api/health")
async def health() -> dict[str, str]:
    return {"status": "ok", "version": __version__}


@router.get("/api/health/ready")
async def health_ready(request: Request) -> JSONResponse:
    """Readiness probe: verifies DB connectivity and worker supervision health (503 if degraded)."""
    reasons: list[str] = []
    db_status = "unconfigured"
    try:
        async with request_db_connection(request, required=False) as conn:
            if conn is not None:
                cur = await conn.execute("SELECT 1")
                row = await cur.fetchone()
                db_status = "ok" if row and row[0] == 1 else "failed"
                if db_status != "ok":
                    reasons.append("db_ping_failed")
    except Exception as exc:
        db_status = "error"
        reasons.append(f"db_error:{type(exc).__name__}")

    worker = getattr(request.app.state, "worker", None)
    worker_info: dict[str, Any] = {"configured": worker is not None}
    if worker is not None:
        degraded = getattr(worker, "degraded_reason", None)
        worker_info["is_leader"] = bool(getattr(worker, "is_leader", False))
        worker_info["paused"] = bool(getattr(worker, "paused", False))
        worker_info["degraded_reason"] = degraded
        if degraded:
            reasons.append(f"worker:{degraded}")

    if reasons:
        return JSONResponse(
            status_code=503,
            content={
                "status": "degraded",
                "version": __version__,
                "db": db_status,
                "worker": worker_info,
                "reasons": reasons,
            },
            headers={"Retry-After": "5"},
        )
    return JSONResponse(
        status_code=200,
        content={
            "status": "ready",
            "version": __version__,
            "db": db_status,
            "worker": worker_info,
        },
    )


@router.get("/api/me")
async def me(request: Request) -> dict[str, object]:
    settings: Settings = request.app.state.settings
    owner_user = str(request.scope["state"]["owner_user"])
    principal = str(request.scope["state"]["principal"])
    webauthn = getattr(request.app.state, "webauthn", None)
    creds = await webauthn.store.list_credentials(owner_user) if webauthn is not None else []
    webauthn_active = (not settings.dev_mode) and (settings.require_webauthn or len(creds) > 0)
    return {
        "owner_user": owner_user,
        "principal": principal,
        "csrf_token": issue_csrf_token(settings.csrf_secret, owner_user),
        "build_variant": settings.build_variant,
        "dev_mode": settings.dev_mode,
        "require_webauthn": settings.require_webauthn,
        "webauthn_active": webauthn_active,
        "ws_ticket_required": webauthn_active,
        "passkey_count": len(creds),
        "app_host": settings.app_host,
    }
