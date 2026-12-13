"""Auto-registered FastAPI router for WebSocket browser terminal & session CRUD."""

from __future__ import annotations

import asyncio
import codecs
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
    mgr = _get_manager(request.app)
    await mgr.reap_exited_sessions()
    return {"sessions": mgr.list_sessions()}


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
    await mgr.reap_exited_sessions()
    sess = mgr.get_session(session_id)
    if sess is None:
        await websocket.close(code=4404, reason="Terminal session not found")
        return
    if not mgr.try_attach_ws(session_id):
        await websocket.close(code=4409, reason="Terminal session already attached")
        return

    await websocket.accept()
    loop = asyncio.get_running_loop()
    readable = asyncio.Event()
    stop = asyncio.Event()
    decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
    fd = sess.master_fd

    with contextlib.suppress(NotImplementedError, ValueError, OSError):
        loop.add_reader(fd, readable.set)

    async def _read_pty() -> None:
        try:
            while not stop.is_set():
                try:
                    data = os.read(fd, 4096)
                    if not data:
                        break
                    text = decoder.decode(data, final=False)
                    if text:
                        await websocket.send_text(text)
                except BlockingIOError:
                    readable.clear()
                    with contextlib.suppress(TimeoutError):
                        await asyncio.wait_for(readable.wait(), timeout=0.5)
                except OSError:
                    break
            tail = decoder.decode(b"", final=True)
            if tail:
                with contextlib.suppress(Exception):
                    await websocket.send_text(tail)
        finally:
            await mgr.reap_exited_sessions()

    reader = asyncio.create_task(_read_pty())
    try:
        while True:
            msg = await websocket.receive_text()
            if msg.startswith("\x1b]resize:"):
                parts = msg.removeprefix("\x1b]resize:").split(",")
                if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
                    mgr.resize(session_id, rows=int(parts[0]), cols=int(parts[1]))
            else:
                raw = msg.encode("utf-8")
                view = memoryview(raw)
                written = 0
                while written < len(view):
                    try:
                        n = os.write(fd, view[written:])
                        if n <= 0:
                            break
                        written += n
                    except BlockingIOError:
                        await asyncio.sleep(0.005)
                    except OSError:
                        break
    except WebSocketDisconnect:
        pass
    finally:
        stop.set()
        readable.set()
        with contextlib.suppress(NotImplementedError, ValueError, OSError):
            loop.remove_reader(fd)
        reader.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await reader
        mgr.detach_ws(session_id)
        await mgr.reap_exited_sessions()
