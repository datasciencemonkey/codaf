"""Auto-registered FastAPI router for Factories CRUD (/api/factories)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from codaf.db.repos import FactoryConfig, FactoryRepo

router = APIRouter(prefix="/api/factories", tags=["factories"])


class UpsertFactoryRequest(BaseModel):
    factory_id: str = Field(min_length=1, max_length=128)
    team_id: str = Field(default="default", min_length=1, max_length=128)
    name: str = Field(min_length=1, max_length=200)
    config: FactoryConfig


def _get_repo(request: Request) -> FactoryRepo:
    conn = getattr(request.app.state, "db_conn", None)
    if conn is None:
        raise HTTPException(status_code=503, detail="Database connection not configured")
    return FactoryRepo(conn)


@router.get("")
async def list_factories(request: Request) -> dict[str, Any]:
    owner = str(request.scope["state"]["owner_user"])
    items = await _get_repo(request).list_factories(owner=owner)
    return {"factories": items}


@router.post("")
async def upsert_factory(payload: UpsertFactoryRequest, request: Request) -> dict[str, Any]:
    owner = str(request.scope["state"]["owner_user"])
    return await _get_repo(request).upsert_factory(
        factory_id=payload.factory_id,
        team_id=payload.team_id,
        launched_by=owner,
        owner=owner,
        name=payload.name,
        config=payload.config,
    )
