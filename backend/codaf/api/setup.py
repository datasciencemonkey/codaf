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
