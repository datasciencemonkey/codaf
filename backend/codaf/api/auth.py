"""Auto-registered Marketplace-clean /api/auth router (zero Night Owl code in core)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request

router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.get("/status")
async def auth_status(request: Request) -> dict[str, Any]:
    broker = request.app.state.broker
    state = await broker.auth_state()
    ttl = await broker.remaining_ttl_seconds()
    settings = request.app.state.settings
    return {
        "auth_state": state,
        "remaining_ttl_seconds": ttl,
        "build_variant": settings.build_variant,
        "offline_oauth_enabled": settings.enable_offline_oauth,
    }


@router.post("/device-code/start")
async def start_device_code(request: Request) -> dict[str, Any]:
    """WebAuthn-guarded (default-deny) initiation of scoped custom-app OIDC login (#35)."""
    settings = request.app.state.settings
    if not settings.enable_offline_oauth or not settings.oauth_client_id:
        raise HTTPException(
            status_code=503,
            detail=(
                "Offline OAuth broker is disabled in default INTERACTIVE_OBO_ONLY mode "
                "(set CODAF_ENABLE_OFFLINE_OAUTH=true and CODAF_OAUTH_CLIENT_ID to opt in)"
            ),
        )
    return {
        "status": "device_code_ready",
        "client_id": settings.oauth_client_id,
        "scopes": settings.oauth_scopes.split(),
        "owner_user": request.scope["state"]["owner_user"],
    }
