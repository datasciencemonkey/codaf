"""Auto-registered FastAPI router for anti-injection PreferenceStore (/api/preferences)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from codaf.db.pool import request_db_connection
from codaf.memory.preferences import PreferenceError, PreferenceStore

router = APIRouter(prefix="/api/preferences", tags=["preferences"])


class SuggestPreferenceRequest(BaseModel):
    team_id: str = Field(default="default", min_length=1, max_length=128)
    factory_id: str = Field(min_length=1, max_length=128)
    pref_key: str = Field(min_length=1, max_length=128)
    value_text: str = Field(min_length=1, max_length=200)
    raw_signal: str = Field(min_length=1, max_length=2000)
    source_type: str = Field(default="human_prefer", min_length=1, max_length=64)
    source_ref: str | None = None
    expires_at: datetime | None = None


@router.get("")
async def list_preferences(
    request: Request,
    factory_id: str | None = None,
) -> dict[str, Any]:
    owner = str(request.scope["state"]["owner_user"])
    async with request_db_connection(request) as conn:
        assert conn is not None
        items = await PreferenceStore(conn).list_preferences(owner=owner, factory_id=factory_id)
    return {"preferences": items}


@router.post("/suggest")
async def suggest_preference(
    payload: SuggestPreferenceRequest,
    request: Request,
) -> dict[str, Any]:
    """Exempt non-privileged route: strictly creates a quarantined factory-scope suggestion."""
    owner = str(request.scope["state"]["owner_user"])
    principal = str(request.scope["state"]["principal"])
    try:
        async with request_db_connection(request) as conn:
            assert conn is not None
            return await PreferenceStore(conn).suggest_quarantined(
                principal=principal,
                team_id=payload.team_id,
                owner=owner,
                factory_id=payload.factory_id,
                pref_key=payload.pref_key,
                value_text=payload.value_text,
                raw_signal=payload.raw_signal,
                source_type=payload.source_type,
                source_ref=payload.source_ref,
                expires_at=payload.expires_at,
            )
    except PreferenceError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/{pref_id}/activate")
async def activate_preference(pref_id: str, request: Request) -> dict[str, Any]:
    """WebAuthn-guarded (default-deny) activation of a quarantined preference."""
    owner = str(request.scope["state"]["owner_user"])
    principal = str(request.scope["state"]["principal"])
    try:
        async with request_db_connection(request) as conn:
            assert conn is not None
            return await PreferenceStore(conn).activate(
                pref_id=pref_id, owner=owner, principal=principal
            )
    except PreferenceError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/{pref_id}/promote")
async def promote_preference(pref_id: str, request: Request) -> dict[str, Any]:
    """WebAuthn-guarded (default-deny) promotion to global scope."""
    owner = str(request.scope["state"]["owner_user"])
    principal = str(request.scope["state"]["principal"])
    try:
        async with request_db_connection(request) as conn:
            assert conn is not None
            return await PreferenceStore(conn).promote_to_global(
                pref_id=pref_id, owner=owner, principal=principal
            )
    except PreferenceError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.delete("/{pref_id}")
async def delete_preference(pref_id: str, request: Request) -> dict[str, Any]:
    """WebAuthn-guarded (default-deny) preference deletion."""
    owner = str(request.scope["state"]["owner_user"])
    principal = str(request.scope["state"]["principal"])
    async with request_db_connection(request) as conn:
        assert conn is not None
        deleted = await PreferenceStore(conn).delete_preference(
            pref_id=pref_id, owner=owner, principal=principal
        )
    if not deleted:
        raise HTTPException(status_code=404, detail="Preference not found")
    return {"deleted": True, "pref_id": pref_id}
