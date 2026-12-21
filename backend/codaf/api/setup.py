"""Auto-registered FastAPI router for tool/setup status (/api/setup)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from fastapi import APIRouter, Request

from codaf.bootstrap.verifier import MIN_DATABRICKS_CLI_VERSION, inspect_installed_tools
from codaf.execution.worker_bootstrap.files import (
    INJECTION_BLOCK_THRESHOLD,
    INJECTION_FLAG_THRESHOLD,
)

if TYPE_CHECKING:
    from codaf.execution.sandbox_sdk import SandboxReachability

router = APIRouter(prefix="/api/setup", tags=["setup"])


async def sandbox_reachability(state: Any) -> SandboxReachability | None:
    """The cached Sandboxes answer (#163): never a create, at most one list probe per TTL.

    None when this build has no SDK Sandbox client. Also the Agent view's ``install`` (#278).
    """
    reachability = getattr(getattr(state, "sandbox_client", None), "reachability", None)
    return None if reachability is None else await reachability()


def injection_judge(state: Any) -> dict[str, Any] | None:
    """What workers' pf-judge is configured with: the warehouse (None = discovered inside the
    Sandbox, spec §9.2) and the guard.json score bands. Config only, no call."""
    settings = getattr(getattr(state, "prepare_worker", None), "settings", None)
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
    reach = await sandbox_reachability(request.app.state)
    return {
        "min_databricks_cli": MIN_DATABRICKS_CLI_VERSION,
        "tools": inspect_installed_tools(),
        "databricks_auth_state": broker_state,
        "github_authenticated": bool(gh_status.get("authenticated", False)),
        "github_login": gh_status.get("login"),
        "sandboxes": None if reach is None else {
            "state": reach.state, "checked_at": reach.checked_at, "error": reach.error,
        },
        "injection_judge": injection_judge(request.app.state),
        # The workspace's unified tracing setting has no cheap read the app can make: say so
        "unified_tracing": {"state": "unknown"},
    }

