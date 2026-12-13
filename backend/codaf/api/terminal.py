"""Auto-registered FastAPI router for WebSocket browser terminal & session CRUD."""

from __future__ import annotations

import asyncio
import contextlib
import os
from typing import Any

from fastapi import APIRouter, HTTPException, Request, WebSocket, WebSocketDisconnect
from pydantic import BaseModel

from codaf.terminal.capacity import CapacityExceededError
from codaf.terminal.manager import PtySessionManager

router = APIRouter(tags=["terminal"])


class CreateTerminalRequest(BaseModel):
    ssh_command: str | None = None


def _get_manager(app: Any) -> PtySessionManager:
    mgr = getattr(app.state, "terminal_manager", None)
    if mgr is None:
        mgr = PtySessionManager()
        app.state.terminal_manager = mgr
    return mgr


@router.get("/api/terminal/sessions")
async def list_terminal_sessions(request: Request) -> dict[str, Any]:
    return {"sessions": _get_manager(request.app).list_sessions()}


@router.post("/api/terminal/sessions")
async def create_terminal_session(
    payload: CreateTerminalRequest,
    request: Request,
) -> dict[str, Any]:
    """WebAuthn-guarded (default-deny) PTY session creation."""
    try:
        return await _get_manager(request.app).create_session(ssh_command=payload.ssh_command)
    except CapacityExceededError as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc


@router.delete("/api/terminal/sessions/{session_id}")
async def delete_terminal_session(session_id: str, request: Request) -> dict[str, Any]:
    """WebAuthn-guarded PTY teardown."""
    closed = await _get_manager(request.app).close_session(session_id)
    if not closed:
        raise HTTPException(status_code=404, detail="Terminal session not found")
    return {"closed": True, "session_id": session_id}


@router.websocket("/ws/terminal/{session_id}")
async def terminal_websocket(websocket: WebSocket, session_id: str) -> None:
    """WebSocket PTY bridge (Origin & single-use WebAuthn WS ticket verified by middleware)."""
    mgr = _get_manager(websocket.app)
    sess = mgr.get_session(session_id)
    if sess is None:
        await websocket.close(code=4404, reason="Terminal session not found")
        return

    await websocket.accept()
    stop = asyncio.Event()

    async def _read_pty() -> None:
        while not stop.is_set():
            try:
                data = os.read(sess.master_fd, 4096)
                if not data:
                    break
                await websocket.send_text(data.decode("utf-8", errors="replace"))
            except BlockingIOError:
                await asyncio.sleep(0.02)
            except OSError:
                break

    reader = asyncio.create_task(_read_pty())
    try:
        while True:
            msg = await websocket.receive_text()
            if msg.startswith("\x1b]resize:"):
                parts = msg.removeprefix("\x1b]resize:").split(",")
                if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
                    mgr.resize(session_id, rows=int(parts[0]), cols=int(parts[1]))
            else:
                os.write(sess.master_fd, msg.encode("utf-8"))
    except WebSocketDisconnect:
        pass
    finally:
        stop.set()
        reader.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await reader
