"""Auto-registered FastAPI router for Intake queue submission (/api/intake)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from codaf.db.idempotency import (
    extract_idempotency_key,
    finalize_idempotency,
    request_body_sha256,
    reserve_or_replay_idempotency,
)
from codaf.db.pool import request_db_connection
from codaf.db.repos import MAIN_AGENT_INTAKE_SOURCE, IntakeRepo

router = APIRouter(prefix="/api/intake", tags=["intake"])


class EnqueueIntakeRequest(BaseModel):
    team_id: str = Field(default="default", min_length=1, max_length=128)
    factory_id: str = Field(min_length=1, max_length=128)
    source: str = Field(default="chat", min_length=1, max_length=64)
    body: str = Field(min_length=1, max_length=16000)


@router.post("")
async def enqueue_intake(payload: EnqueueIntakeRequest, request: Request) -> dict[str, Any]:
    if payload.source.strip().lower() == MAIN_AGENT_INTAKE_SOURCE:
        # Only `dispatch_run` files main-agent proposals, so a Proposed run card is truthful
        raise HTTPException(status_code=422, detail="source 'main_agent' is reserved")
    owner = str(request.scope["state"]["owner_user"])
    idem_key = extract_idempotency_key(request)
    body_sha = request_body_sha256(request)
    async with request_db_connection(request) as conn:
        assert conn is not None
        async with conn.transaction():
            if idem_key:
                reserved, cached = await reserve_or_replay_idempotency(
                    conn,
                    key=idem_key,
                    owner_user=owner,
                    method="POST",
                    path=request.url.path,
                    body_sha256=body_sha,
                )
                if not reserved and cached is not None:
                    return cached
            intake_id = await IntakeRepo(conn).enqueue(
                team_id=payload.team_id,
                launched_by=owner,
                factory_id=payload.factory_id,
                source=payload.source,
                body=payload.body,
            )
            result = {"intake_id": intake_id, "state": "queued"}
            if idem_key:
                await finalize_idempotency(
                    conn,
                    key=idem_key,
                    status_code=200,
                    response_json=result,
                )
    worker = getattr(request.app.state, "worker", None)
    if worker is not None and hasattr(worker, "wake"):
        worker.wake()
    return result
