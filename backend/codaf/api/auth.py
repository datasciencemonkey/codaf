"""Auto-registered Marketplace-clean /api/auth router (zero optional-plugin code in core)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request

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
    }
