"""Auto-registered owner routes for a run's worker chat (#312).

* ``POST /api/runs/{run_id}/close`` (no body, or ``{"stop_turn": true}``) → ``CloseRunReply``:
  end the run's open chat. The app makes a final push of anything new, stops that run's worker
  (its Omni host and claude, never another run's) and deletes the run's own Sandbox or frees its
  place in the shared one. While the worker is mid-reply it needs ``stop_turn: true`` (the owner
  confirmed): that reply is stopped and only what the last finished reply left is pushed.
* ``POST /api/runs/{run_id}/messages`` ``{"text": "..."}`` → ``WorkerMessageView``: post the
  owner's message to that run's own Omni session as the owner, as the task is posted. It waits
  there while the worker is busy and starts a turn while it is idle. Every message is recorded
  on the run, never with a token. Messages are owner input: they turn no guardrail off.

The contract PR declares these before the backend can keep a chat open, so every run's
``RunView.chat`` is null and both routes refuse in plain words: 404 for a run that is not the
owner's, 409 for one that is. The backend PR that keeps chats open replaces the bodies; the
paths, bodies and replies are the contract. Guarded like every mutating route by
``TrustBoundaryMiddleware`` (owner + JWKS + Origin + CSRF); the Path A socket never mounts
registry routers.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from codaf.api.views import CloseRunReply, WorkerMessageView
from codaf.db.pool import request_db_connection

router = APIRouter(tags=["runs"])

MAX_MESSAGE_CHARS = 8000
NO_OPEN_CHAT = "This run has no open chat."
NO_MESSAGES_YET = "Messages to the worker aren't available yet."


class CloseRunRequest(BaseModel):
    """Close the run's chat."""

    model_config = ConfigDict(extra="forbid")
    stop_turn: bool = Field(
        default=False,
        description=(
            "true: the owner confirmed closing while the worker is mid-reply (ChatView"
            ".worker_busy). Without it, a close then answers 409"
        ),
    )


class WorkerMessageRequest(BaseModel):
    """A message from the owner to the run's worker."""

    model_config = ConfigDict(extra="forbid")
    # At least one character that is not whitespace (a pattern is a search, not a full match)
    text: str = Field(min_length=1, max_length=MAX_MESSAGE_CHARS, pattern=r"\S")


async def _require_owned_run(request: Request, run_id: str) -> None:
    owner = str(request.scope["state"]["owner_user"])
    async with request_db_connection(request) as conn:
        assert conn is not None
        cur = await conn.execute(
            "SELECT 1 FROM codaf.runs WHERE run_id = %s AND launched_by = %s", (run_id, owner)
        )
        if await cur.fetchone() is None:
            raise HTTPException(status_code=404, detail="Run not found")


@router.post("/api/runs/{run_id}/close", response_model=CloseRunReply)
async def close_run(
    run_id: str, request: Request, body: CloseRunRequest | None = None
) -> CloseRunReply:
    await _require_owned_run(request, run_id)
    raise HTTPException(status_code=409, detail=NO_OPEN_CHAT)


@router.post("/api/runs/{run_id}/messages", response_model=WorkerMessageView)
async def message_worker(
    run_id: str, body: WorkerMessageRequest, request: Request
) -> WorkerMessageView:
    await _require_owned_run(request, run_id)
    raise HTTPException(status_code=409, detail=NO_MESSAGES_YET)
