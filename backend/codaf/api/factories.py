"""Auto-registered FastAPI router for Factories CRUD (/api/factories)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from codaf.db.pool import request_db_connection
from codaf.db.repos import FactoryConfig, FactoryRepo

router = APIRouter(prefix="/api/factories", tags=["factories"])

# #205: every run goes to a Sandbox. This route is the only writer of factory configs, so no new
# factory can name in_app. FactoryConfig still parses it, for configs saved before #205 (the
# worker fails their queued runs with the fix) and for the committed contract, which drops the
# enum member only in a contract-first PR (removing one is a breaking change, #204).
IN_APP_REMOVED = (
    "execution_target 'in_app' was removed: every run goes to a Sandbox. "
    "Use execution_target 'sandbox'."
)


class UpsertFactoryRequest(BaseModel):
    factory_id: str = Field(min_length=1, max_length=128)
    team_id: str = Field(default="default", min_length=1, max_length=128)
    name: str = Field(min_length=1, max_length=200)
    config: FactoryConfig


@router.get("")
async def list_factories(request: Request) -> dict[str, Any]:
    owner = str(request.scope["state"]["owner_user"])
    async with request_db_connection(request) as conn:
        assert conn is not None
        items = await FactoryRepo(conn).list_factories(owner=owner)
    return {"factories": items}


@router.post("")
async def upsert_factory(payload: UpsertFactoryRequest, request: Request) -> dict[str, Any]:
    if payload.config.execution_target == "in_app":
        raise HTTPException(status_code=422, detail=IN_APP_REMOVED)
    owner = str(request.scope["state"]["owner_user"])
    async with request_db_connection(request) as conn:
        assert conn is not None
        return await FactoryRepo(conn).upsert_factory(
            factory_id=payload.factory_id,
            team_id=payload.team_id,
            launched_by=owner,
            owner=owner,
            name=payload.name,
            config=payload.config,
        )
