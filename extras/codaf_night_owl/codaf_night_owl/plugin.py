"""codaf.auth_plugins entry point contributing Night Owl routes ONLY in dev builds."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from codaf_night_owl.rotator import NightOwlError, NightOwlRotator


class _EnableNightOwlRequest(BaseModel):
    workspace_host: str = Field(min_length=8)
    bootstrap_token: str = Field(min_length=8)


class NightOwlAuthPlugin:
    """Implements codaf.protocols.AuthPlugin for dev-variant Night Owl installs."""

    name = "night-owl"

    def get_router(self) -> APIRouter:
        router = APIRouter(prefix="/api/auth/night-owl", tags=["night-owl"])

        @router.get("/status")
        async def night_owl_status(request: Request) -> dict[str, Any]:
            rot: NightOwlRotator | None = getattr(request.app.state, "night_owl_rotator", None)
            if rot is None:
                return {"enabled": False, "active_token_id": None}
            return rot.status()

        @router.post("/enable")
        async def enable_night_owl(
            payload: _EnableNightOwlRequest,
            request: Request,
        ) -> dict[str, Any]:
            rot = NightOwlRotator(workspace_host=payload.workspace_host)
            try:
                st = await rot.enable(bootstrap_token=payload.bootstrap_token)
            except NightOwlError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            request.app.state.night_owl_rotator = rot
            return st

        @router.post("/disable")
        async def disable_night_owl(request: Request) -> dict[str, Any]:
            rot: NightOwlRotator | None = getattr(request.app.state, "night_owl_rotator", None)
            if rot is None:
                return {"enabled": False, "active_token_id": None}
            return await rot.disable()

        return router
