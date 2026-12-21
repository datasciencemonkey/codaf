"""Auto-registered FastAPI router for Factories CRUD (/api/factories)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field
from pydantic.json_schema import SkipJsonSchema

from codaf.db.pool import request_db_connection
from codaf.db.repos import FactoryConfig as StoredFactoryConfig
from codaf.db.repos import FactoryRepo, RemovedTargetError

router = APIRouter(prefix="/api/factories", tags=["factories"])


# The contract's FactoryConfig (#257): the stored model without mcp_services, which no worker
# loads (#259). A value sent anyway is ignored (excluded from the stored dump); a be- PR can drop
# the field from codaf.db.repos.FactoryConfig too.
class FactoryConfig(StoredFactoryConfig):
    """Versioned factory configuration a client sends (workers load no factory MCP services)."""

    # Any value: an unknown key to a client, so never a 422; nothing reads it here
    mcp_services: SkipJsonSchema[Any] = Field(default=None, exclude=True)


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
    owner = str(request.scope["state"]["owner_user"])
    async with request_db_connection(request) as conn:
        assert conn is not None
        try:
            return await FactoryRepo(conn).upsert_factory(
                factory_id=payload.factory_id,
                team_id=payload.team_id,
                launched_by=owner,
                owner=owner,
                name=payload.name,
                config=payload.config,
            )
        except RemovedTargetError as exc:  # #205: a string detail the old UI shows
            raise HTTPException(status_code=422, detail=str(exc)) from exc
