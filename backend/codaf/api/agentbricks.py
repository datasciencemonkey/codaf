"""Auto-registered read routes of the embedded Agent Bricks ``DurableAgentServer`` (#182).

Mounted in the main TCP app through ``api/registry.py``, so the owner + JWKS + Origin + CSRF
middleware guards them like every other route; the Path A app never includes registry routers.

* ``GET /api/agentbricks/invocations/{id}``: one turn's durable status and token-free result.
* ``GET /api/agentbricks/invocations/{id}/events``: its stored events as SSE, replayed after
  ``?after=`` or ``Last-Event-ID`` (reconnect does not resume execution).

The server's ``POST /api/invocations`` is deliberately not exposed: a turn must enter through
``POST /api/a2ui/turn`` so its owner, OBO token and A2UI surface come from the trusted request
(the server refuses invocations the adapter did not admit anyway).
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import JSONResponse, StreamingResponse

router = APIRouter(prefix="/api/agentbricks", tags=["agentbricks"])


def _main_agent(request: Request) -> Any:
    agent = getattr(request.app.state, "main_agent", None)
    if agent is None or not callable(getattr(agent, "forward_get", None)):
        raise HTTPException(status_code=404, detail="The Agent Bricks main agent is not enabled")
    return agent


@router.get("/invocations/{invocation_id}")
async def get_invocation(invocation_id: UUID, request: Request) -> JSONResponse:
    agent = _main_agent(request)
    async with agent.forward_get(f"/api/invocations/{invocation_id}") as response:
        return JSONResponse(await response.json(), status_code=response.status)


@router.get("/invocations/{invocation_id}/events")
async def replay_invocation_events(
    invocation_id: UUID, request: Request, after: int = Query(default=0, ge=0)
) -> StreamingResponse:
    agent = _main_agent(request)
    raw_last = (request.headers.get("last-event-id") or "").strip()
    cursor = int(raw_last) if raw_last.isdigit() else after
    path = f"/api/invocations/{invocation_id}/events"
    async with agent.forward_get(f"/api/invocations/{invocation_id}") as probe:
        if probe.status != 200:
            raise HTTPException(status_code=probe.status, detail="invocation not found")

    async def _stream() -> AsyncIterator[bytes]:
        async with agent.forward_get(path, query=f"after={cursor}") as response:
            async for chunk in response.chunks:
                yield chunk

    return StreamingResponse(
        _stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
