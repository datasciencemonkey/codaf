"""Auto-registered Marketplace-clean /api/auth router (zero optional-plugin code in core)."""

from __future__ import annotations

import os
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from codaf.auth.databricks_oidc import (
    DatabricksOIDCError,
    DeviceCodeUnsupportedError,
    discover_oidc_capabilities,
)

router = APIRouter(prefix="/api/auth", tags=["auth"])


class DeviceCodePollRequest(BaseModel):
    device_code: str = Field(..., min_length=1, max_length=512)
    token_endpoint: str | None = Field(default=None, max_length=512)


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


@router.get("/oidc/capabilities")
async def oidc_capabilities(request: Request) -> dict[str, Any]:
    """Inspect live workspace OIDC discovery metadata & device-code vs OBO fallback status."""
    oidc_client = getattr(request.app.state, "oidc_client", None)
    try:
        if oidc_client is not None:
            caps = await oidc_client.discover_capabilities()
        else:
            settings = request.app.state.settings
            ws_host = (
                os.environ.get("DATABRICKS_HOST") or f"https://{settings.app_host}"
            ).strip()
            caps = await discover_oidc_capabilities(ws_host)
    except DatabricksOIDCError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return caps.to_dict()


@router.post("/device-code/start")
async def start_device_code(request: Request) -> dict[str, Any]:
    """WebAuthn-guarded (default-deny) initiation of scoped custom-app OIDC login (#15, #35)."""
    settings = request.app.state.settings
    if not settings.enable_offline_oauth or not settings.oauth_client_id:
        raise HTTPException(
            status_code=503,
            detail=(
                "Offline OAuth broker is disabled in default INTERACTIVE_OBO_ONLY mode "
                "(set CODAF_ENABLE_OFFLINE_OAUTH=true and CODAF_OAUTH_CLIENT_ID to opt in)"
            ),
        )
    owner_user = request.scope["state"]["owner_user"]
    oidc_client = getattr(request.app.state, "oidc_client", None)
    if oidc_client is None:
        return {
            "status": "device_code_ready",
            "client_id": settings.oauth_client_id,
            "scopes": settings.oauth_scopes.split(),
            "owner_user": owner_user,
        }
    try:
        started = await oidc_client.start_device_login(scopes=settings.oauth_scopes)
    except DeviceCodeUnsupportedError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except DatabricksOIDCError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return {
        "status": "device_code_started",
        "client_id": settings.oauth_client_id,
        "scopes": settings.oauth_scopes.split(),
        "owner_user": owner_user,
        **started,
    }


@router.post("/device-code/poll")
async def poll_device_code(
    body: DeviceCodePollRequest,
    request: Request,
) -> dict[str, Any]:
    """WebAuthn-guarded poll that persists encrypted OAuth bundle to Lakebase (zero token echo)."""
    settings = request.app.state.settings
    if not settings.enable_offline_oauth or not settings.oauth_client_id:
        raise HTTPException(
            status_code=503,
            detail="Offline OAuth broker is disabled in INTERACTIVE_OBO_ONLY mode",
        )
    oidc_client = getattr(request.app.state, "oidc_client", None)
    if oidc_client is None:
        raise HTTPException(
            status_code=503,
            detail="Databricks OIDC device-code client is not configured on this runtime",
        )
    try:
        result = await oidc_client.poll_device_login(
            device_code=body.device_code,
            token_endpoint=body.token_endpoint,
        )
    except DatabricksOIDCError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return result
