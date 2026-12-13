"""Auto-registered Marketplace-clean /api/auth router (zero Night Owl code in core)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request

router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.get("/status")
async def auth_status(request: Request) -> dict[str, Any]:
    broker = request.app.state.broker
    state = await broker.auth_state()
    ttl = await broker.remaining_ttl_seconds()
    return {
        "auth_state": state,
        "remaining_ttl_seconds": ttl,
        "build_variant": request.app.state.settings.build_variant,
    }


@router.post("/device-code/start")
async def start_device_code(request: Request) -> dict[str, Any]:
    """WebAuthn-guarded (default-deny) initiation of Databricks device-code OIDC login."""
    return {
        "status": "device_code_ready",
        "client_id": "databricks-cli",
        "owner_user": request.scope["state"]["owner_user"],
    }
