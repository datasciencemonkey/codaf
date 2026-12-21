"""Auto-registered owner actions on the owner's one conversation (#206, #220).

* ``POST /api/conversation/memory/reset`` → 204: "Reset conversation memory". The rolling summary
  (``codaf.conversation_summaries``) is model-written and untrusted, and text that reached it
  stays until newer turns push it out; the reset empties it and marks every turn so far as
  covered, so none of them is folded into a later summary. The conversation itself (what
  ``GET /api/conversation`` shows) is unchanged, and the agent still replays its latest turns
  verbatim until newer ones replace them (``codaf.agentbricks.memory``).

Guarded like every mutating route by ``TrustBoundaryMiddleware`` (owner + JWKS + Origin + CSRF);
the Path A socket never mounts registry routers, so only the owner's browser can reset.
"""

from __future__ import annotations

from fastapi import APIRouter, Request, Response

from codaf.db.pool import request_db_connection
from codaf.memory.conversation import ConversationSummaryStore, owner_conversation_id
from codaf.observability import emit_security_audit

router = APIRouter(prefix="/api/conversation", tags=["floorplan"])


@router.post("/memory/reset", status_code=204)
async def reset_conversation_memory(request: Request) -> Response:
    owner = str(request.scope["state"]["owner_user"])
    conversation_id = owner_conversation_id(owner)
    async with request_db_connection(request) as conn:
        assert conn is not None
        await ConversationSummaryStore(conn).reset(owner=owner, conversation_id=conversation_id)
    emit_security_audit(
        "conversation_memory_reset", actor=owner, details={"conversation_id": conversation_id}
    )
    return Response(status_code=204)
