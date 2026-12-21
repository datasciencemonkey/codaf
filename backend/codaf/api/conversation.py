"""Auto-registered owner actions on the owner's conversation (#206, #220, #303).

* ``POST /api/conversation/new`` → ``ConversationView`` (the new, empty current conversation):
  "New conversation" (#303), an optional fresh start. The agent gets a new conversation id, so a
  new Agent Bricks session, no rolling summary and no Genie conversation; the owner's learned
  preferences carry over. The conversation it replaces stays readable, read-only, at
  ``GET /api/conversation/earlier``. A current conversation with no turns yet is already fresh,
  so the reply is that one and nothing changes. 409 while a reply is still being written, so no
  reply lands in a conversation that already ended (the turn route and this one share
  ``conversation_lock``).
* ``POST /api/conversation/memory/reset`` → 204: "Reset conversation memory" (#220), on the
  current conversation. The rolling summary (``codaf.conversation_summaries``) is model-written
  and untrusted, and text that reached it stays until newer turns push it out; the reset empties
  it and marks every turn so far as covered, so none of them is folded into a later summary. The
  conversation itself (what ``GET /api/conversation`` shows) is unchanged, and the agent still
  replays its latest turns verbatim until newer ones replace them (``codaf.agentbricks.memory``).
  #303 folds it into New conversation, which clears the replay too: the Floor offers only that,
  and this route stays for the API until a contract PR removes it.

Guarded like every mutating route by ``TrustBoundaryMiddleware`` (owner + JWKS + Origin + CSRF);
the Path A socket never mounts registry routers, so only the owner's browser can call them.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request, Response

from codaf.api.a2ui import conversation_lock, main_agent_turns_in_flight
from codaf.api.floorplan import current_conversation_view
from codaf.api.views import ConversationView
from codaf.db.pool import request_db_connection
from codaf.memory.conversation import (
    ConversationSummaryStore,
    current_conversation_id,
    start_new_conversation,
)
from codaf.observability import emit_security_audit

router = APIRouter(prefix="/api/conversation", tags=["floorplan"])

REPLY_IN_FLIGHT = "Wait for the agent's reply to finish, then start a new conversation."


@router.post("/new", response_model=ConversationView)
async def new_conversation(request: Request) -> ConversationView:
    owner = str(request.scope["state"]["owner_user"])
    async with conversation_lock(request.app):
        if main_agent_turns_in_flight(request.app):
            raise HTTPException(status_code=409, detail=REPLY_IN_FLIGHT)
        async with request_db_connection(request) as conn:
            assert conn is not None
            fresh = await start_new_conversation(conn, owner=owner, team_id="default")
    if fresh is not None:
        emit_security_audit("conversation_started", actor=owner, details={"conversation_id": fresh})
    return await current_conversation_view(request)


@router.post("/memory/reset", status_code=204)
async def reset_conversation_memory(request: Request) -> Response:
    owner = str(request.scope["state"]["owner_user"])
    async with request_db_connection(request) as conn:
        assert conn is not None
        conversation_id = await current_conversation_id(conn, owner=owner)
        await ConversationSummaryStore(conn).reset(owner=owner, conversation_id=conversation_id)
    emit_security_audit(
        "conversation_memory_reset", actor=owner, details={"conversation_id": conversation_id}
    )
    return Response(status_code=204)
