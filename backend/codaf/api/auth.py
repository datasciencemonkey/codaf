"""Auto-registered Marketplace-clean /api/auth router (zero optional-plugin code in core)."""

from __future__ import annotations

import os
import secrets
import time
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from codaf.auth.databricks_oidc import (
    DatabricksOIDCError,
    DeviceCodeUnsupportedError,
    discover_oidc_capabilities,
)

router = APIRouter(prefix="/api/auth", tags=["auth"])


class DeviceCodePollRequest(BaseModel):
    """Only the opaque flow id: device_code and the token endpoint never leave the server."""

    model_config = ConfigDict(extra="forbid")

    flow_id: str = Field(..., min_length=8, max_length=64)


_MAX_PENDING_FLOWS = 4


def _pending_flows(app: Any) -> dict[str, dict[str, Any]]:
    flows: dict[str, dict[str, Any]] | None = getattr(app.state, "device_code_flows", None)
    if flows is None:
        flows = {}
        app.state.device_code_flows = flows
    now = time.time()
    for fid in [f for f, v in flows.items() if v["expires_at"] <= now]:
        flows.pop(fid, None)
    return flows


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
    flows = _pending_flows(request.app)
    while len(flows) >= _MAX_PENDING_FLOWS:
        flows.pop(next(iter(flows)))
    flow_id = secrets.token_urlsafe(16)
    flows[flow_id] = {
        "device_code": started["device_code"],
        "token_endpoint": started.get("token_endpoint"),
        "expires_at": time.time() + int(started.get("expires_in", 600)),
    }
    return {
        "status": "device_code_started",
        "client_id": settings.oauth_client_id,
        "scopes": settings.oauth_scopes.split(),
        "owner_user": owner_user,
        "flow_id": flow_id,
        "user_code": started["user_code"],
        "verification_uri": started["verification_uri"],
        "expires_in": started.get("expires_in"),
        "interval": started.get("interval"),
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
    flows = _pending_flows(request.app)
    flow = flows.get(body.flow_id)
    if flow is None:
        raise HTTPException(status_code=404, detail="Unknown or expired device-code flow")
    try:
        result = await oidc_client.poll_device_login(
            device_code=flow["device_code"],
            token_endpoint=flow["token_endpoint"],
        )
    except DatabricksOIDCError as exc:
        flows.pop(body.flow_id, None)
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    if result.get("status") != "pending":
        flows.pop(body.flow_id, None)
    return result
