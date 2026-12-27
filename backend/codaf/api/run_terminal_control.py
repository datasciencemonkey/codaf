"""Auto-registered owner route for Take control's ticket (#350):
``POST /api/runs/{run_id}/terminal/control``.

It mints a ticket that makes one open ``WS /ws/runs/{run_id}/terminal`` socket the run's writer
(``codaf.terminal.control``). It lives outside ``run_terminal`` so the contract
(``shared/openapi.json``, exported with the flag off) carries it, but it does nothing unless
``CODAF_ENABLE_RUN_TERMINAL`` is on: with the flag off it answers 404, as an unmounted route
would, and no terminal socket can exist for it to name anyway.

The middleware checks owner, JWKS, Origin and the CSRF header first. The ticket is random,
single-use, 30 s long, bound to the owner, the run and the socket, kept only as its sha256 in
this process, and never put in a URL or logged.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from codaf.api.run_terminal import control_board
from codaf.api.views import TerminalTicketReply
from codaf.observability import emit_security_audit
from codaf.terminal import control
from codaf.terminal.run_relay import iso

MOUNTED_WHEN = "developer_mode"  # #373: these routes do not exist in the validation app
router = APIRouter(tags=["runs"])


class TakeControlRequest(BaseModel):
    """Take control of one open terminal socket (its ``terminal_control.socket_id``)."""

    model_config = ConfigDict(extra="forbid")
    socket_id: str = Field(min_length=16, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")


@router.post("/api/runs/{run_id}/terminal/control", response_model=TerminalTicketReply)
async def take_control_ticket(
    run_id: str, body: TakeControlRequest, request: Request, response: Response,
) -> TerminalTicketReply:
    """A single-use ticket that makes that socket the run's writer (owner, JWKS, Origin and
    CSRF checked by the middleware). 404: no such socket on this run; 409: not now, and why."""
    if not getattr(request.app.state.settings, "enable_run_terminal", False):
        raise HTTPException(status_code=404, detail="Not Found")
    owner = str(request.scope["state"]["owner_user"])
    board = control_board(request.app)
    session = board.session(body.socket_id)
    if session is None or session.run_id != run_id or session.owner != owner:
        raise HTTPException(status_code=404, detail=control.NO_SOCKET)
    ok, why = session.can()
    if not ok:
        raise HTTPException(status_code=409, detail=why or control.IN_CONTROL)
    ticket, expires_at = board.mint(owner, run_id, body.socket_id)
    emit_security_audit("run_terminal_ticket_minted", actor=owner,
                        details={"run_id": run_id, "socket": body.socket_id})
    response.headers["Cache-Control"] = "no-store"
    return TerminalTicketReply(ticket=ticket, expires_at=iso(expires_at))
