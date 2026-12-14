"""Auto-registered /api/omnigent endpoints (opt-in, off by default, WebAuthn-guarded)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request

from codaf.omnigent.supervisor import OmnigentHostSupervisor

router = APIRouter(prefix="/api/omnigent", tags=["omnigent"])


def _get_supervisor(request: Request) -> OmnigentHostSupervisor | None:
    return getattr(request.app.state, "omnigent_supervisor", None)


@router.get("/status")
async def omnigent_status(request: Request) -> dict[str, Any]:
    sup = _get_supervisor(request)
    if sup is None:
        return {"enabled": False, "running": False, "paused_for_auth": False, "server_url": None}
    return sup.status()


@router.post("/start")
async def start_omnigent(request: Request) -> dict[str, Any]:
    """WebAuthn-guarded opt-in start of OmnigentHostSupervisor."""
    settings = getattr(request.app.state, "settings", None)
    if settings is not None and not settings.enable_omnigent_host:
        raise HTTPException(
            status_code=503,
            detail="Omnigent host is disabled (set CODAF_ENABLE_OMNIGENT_HOST=true to opt in)",
        )
    if getattr(request.app.state, "enforce_process_hardening", False) and not getattr(
        request.app.state, "process_hardened", False
    ):
        raise HTTPException(
            status_code=503,
            detail="Process isolation (prctl PR_SET_DUMPABLE=0 & non-root UID) failed",
        )
    sup = _get_supervisor(request)
    if sup is None:
        raise HTTPException(
            status_code=503,
            detail="Omnigent host is disabled (set CODAF_ENABLE_OMNIGENT_HOST=true to opt in)",
        )
    sup.enabled = True
    return await sup.start()


@router.post("/stop")
async def stop_omnigent(request: Request) -> dict[str, Any]:
    """WebAuthn-guarded stop of OmnigentHostSupervisor."""
    sup = _get_supervisor(request)
    if sup is None:
        return {"enabled": False, "running": False}
    return await sup.stop()
