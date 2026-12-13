"""Core liveness (/api/health) and owner identity (/api/me) routes."""

from __future__ import annotations

from fastapi import APIRouter, Request

from codaf import __version__
from codaf.auth.middleware import issue_csrf_token
from codaf.config import Settings

router = APIRouter(tags=["core"])


@router.get("/api/health")
async def health() -> dict[str, str]:
    return {"status": "ok", "version": __version__}


@router.get("/api/me")
async def me(request: Request) -> dict[str, object]:
    settings: Settings = request.app.state.settings
    owner_user = str(request.scope["state"]["owner_user"])
    principal = str(request.scope["state"]["principal"])
    return {
        "owner_user": owner_user,
        "principal": principal,
        "csrf_token": issue_csrf_token(settings.csrf_secret, owner_user),
        "build_variant": settings.build_variant,
        "dev_mode": settings.dev_mode,
        "app_host": settings.app_host,
    }
