"""Auto-registered FastAPI router for tool/setup status (/api/setup)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request

from codaf.bootstrap.verifier import MIN_DATABRICKS_CLI_VERSION, inspect_installed_tools
from codaf.execution.worker_bootstrap.files import (
    INJECTION_BLOCK_THRESHOLD,
    INJECTION_FLAG_THRESHOLD,
)

router = APIRouter(prefix="/api/setup", tags=["setup"])


async def _sandboxes(request: Request) -> dict[str, Any] | None:
    """The cached Sandboxes answer (#163): never a create, at most one list probe per TTL."""
    client = getattr(request.app.state, "sandbox_client", None)
    reachability = getattr(client, "reachability", None)
    if reachability is None:
        return None
    status = await reachability()
    return {"state": status.state, "checked_at": status.checked_at, "error": status.error}


def _injection_judge(request: Request) -> dict[str, Any] | None:
    """What workers' pf-judge is configured with: the warehouse (None = discovered inside the
    Sandbox, spec §9.2) and the guard.json score bands. Config only, no call."""
    settings = getattr(getattr(request.app.state, "prepare_worker", None), "settings", None)
    if settings is None:
        return None
    return {
        "warehouse_id": settings.warehouse_id,
        "block_threshold": INJECTION_BLOCK_THRESHOLD,
        "flag_threshold": INJECTION_FLAG_THRESHOLD,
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
        "sandboxes": await _sandboxes(request),
        "injection_judge": _injection_judge(request),
        # The workspace's unified tracing setting has no cheap read the app can make: say so
        "unified_tracing": {"state": "unknown"},
    }

