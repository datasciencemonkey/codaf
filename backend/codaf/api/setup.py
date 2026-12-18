"""Auto-registered FastAPI router for tool/setup status and harness configuration (/api/setup)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from codaf.bootstrap.adapter import AgentSetupAdapter, SetupMode
from codaf.bootstrap.verifier import MIN_DATABRICKS_CLI_VERSION, inspect_installed_tools

router = APIRouter(prefix="/api/setup", tags=["setup"])


class ConfigureSetupRequest(BaseModel):
    workspace_host: str = Field(min_length=8)
    mode: SetupMode = SetupMode.ZERO_PAT
    target: str = Field(default="sandbox")
    mcp_services: list[str] = Field(default_factory=lambda: ["system.ai.genie_one_mcp"])


def _unattended_auth(app: Any) -> dict[str, Any]:
    """Locally checkable prerequisites for unattended terminal auth (#127): config only.

    Setup & Auth names the missing DAB var from this; what only the IdP knows (device code on
    the custom OAuth app, its scopes) is reported by the sign-in itself.
    """
    settings = app.state.settings
    modes = getattr(app.state, "terminal_auth_modes", None)
    return {
        "build_variant": settings.build_variant,
        "plugin_paths": list(settings.auth_plugin_paths),
        "plugin_mode_loaded": bool(getattr(modes, "has_modes", False)),
        "offline_oauth_enabled": bool(settings.enable_offline_oauth),
        "oauth_client_configured": bool(settings.oauth_client_id),
    }


@router.get("/status")
async def setup_status(request: Request) -> dict[str, Any]:
    vault = getattr(request.app.state, "github_vault", None)
    gh_status = vault.status() if vault is not None else {"authenticated": False, "login": None}
    broker_state = await request.app.state.broker.auth_state()
    return {
        "min_databricks_cli": MIN_DATABRICKS_CLI_VERSION,
        "tools": inspect_installed_tools(),
        "databricks_auth_state": broker_state,
        "github_authenticated": bool(gh_status.get("authenticated", False)),
        "github_login": gh_status.get("login"),
        "unattended_auth": _unattended_auth(request.app),
    }


@router.post("/configure")
async def configure_setup(payload: ConfigureSetupRequest, request: Request) -> dict[str, Any]:
    """WebAuthn-guarded (default-deny) harness setup preview/apply."""
    adapter = AgentSetupAdapter(
        broker=request.app.state.broker,
        workspace_host=payload.workspace_host,
    )
    return await adapter.build_harness_config(
        mode=payload.mode,
        target=payload.target,
        mcp_services=payload.mcp_services,
    )
