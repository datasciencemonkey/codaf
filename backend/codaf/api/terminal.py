"""Auto-registered FastAPI router for WebSocket browser terminal & session CRUD."""

from __future__ import annotations

import asyncio
import codecs
import contextlib
import os
from typing import Any

from fastapi import APIRouter, HTTPException, Request, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, ConfigDict, Field

from codaf.observability import emit_security_audit
from codaf.terminal.auth_modes import (
    OBO_MODE_ID,
    TerminalAuthModeError,
    TerminalAuthModes,
    UnknownTerminalAuthModeError,
)
from codaf.terminal.bearer_sidecar import OboTokenCache
from codaf.terminal.capacity import CapacityExceededError
from codaf.terminal.manager import PtySessionManager
from codaf.terminal.ug_wiring import UgTerminalProvisioner, disabled_terminal_status

router = APIRouter(tags=["terminal"])


class CreateTerminalRequest(BaseModel):
    ssh_command: str | None = None


def _record_obo_token(request: Request) -> None:
    cache: OboTokenCache | None = getattr(request.app.state, "obo_token_cache", None)
    if cache is not None:
        cache.update(request.headers.get("x-forwarded-access-token"))


def _get_ug_provisioner(app: Any) -> UgTerminalProvisioner:
    prov = getattr(app.state, "ug_provisioner", None)
    if prov is None:
        ws_host = (os.environ.get("DATABRICKS_HOST") or "").strip()
        prov = UgTerminalProvisioner(
            workspace_host=ws_host,
            obo_cache=getattr(app.state, "obo_token_cache", None),
        )
        app.state.ug_provisioner = prov
    return prov


def _get_manager(app: Any) -> PtySessionManager:
    mgr = getattr(app.state, "terminal_manager", None)
    if mgr is None:
        prov = getattr(app.state, "ug_provisioner", None)
        mgr = PtySessionManager(
            extra_env_provider=prov.build_pty_env if prov is not None else None
        )
        app.state.terminal_manager = mgr
    return mgr


TERMINAL_DISABLED_DETAIL = (
    "The Browser Terminal is off for this app. An admin can turn it on by redeploying "
    "with enable_terminal set to true."
)


def _terminal_enabled(app: Any) -> bool:
    settings = getattr(app.state, "settings", None)
    return settings is None or bool(settings.enable_terminal)


def _check_terminal_allowed(app: Any) -> None:
    if not _terminal_enabled(app):
        raise HTTPException(status_code=503, detail=TERMINAL_DISABLED_DETAIL)
    if getattr(app.state, "enforce_process_hardening", False) and not getattr(
        app.state, "process_hardened", False
    ):
        raise HTTPException(
            status_code=503,
            detail="Process isolation (prctl PR_SET_DUMPABLE=0 & non-root UID) failed",
        )


@router.get("/api/terminal/sessions")
async def list_terminal_sessions(request: Request) -> dict[str, Any]:
    _record_obo_token(request)
    mgr = _get_manager(request.app)
    await mgr.reap_exited_sessions()
    return {"sessions": mgr.list_sessions(), "max_sessions": mgr.max_sessions}


@router.get("/api/terminal/ug/status")
async def get_terminal_ug_status(request: Request) -> dict[str, Any]:
    """Read-only Unity Gateway (`ug`) CLI & `system.ai.*` wiring status for Browser Terminal."""
    if not _terminal_enabled(request.app):
        return disabled_terminal_status()  # #128: one truthful "off" state, nothing probed
    _record_obo_token(request)
    return await _get_ug_provisioner(request.app).status()


@router.post("/api/terminal/ug/setup")
async def setup_terminal_ug(request: Request) -> dict[str, Any]:
    """WebAuthn-guarded (default-deny) `ug` CLI install + `system.ai.*` agent wiring."""
    _check_terminal_allowed(request.app)
    _record_obo_token(request)
    prov = _get_ug_provisioner(request.app)
    try:
        return await prov.ensure_ready()
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


class TerminalAuthModeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: str = Field(min_length=2, max_length=32, pattern=r"^[a-z][a-z0-9-]{1,31}$")


def _auth_modes(app: Any) -> TerminalAuthModes:
    modes: TerminalAuthModes | None = getattr(app.state, "terminal_auth_modes", None)
    if modes is None:
        raise HTTPException(status_code=404, detail="Only OBO terminal auth is available here")
    return modes


def _require_passkey_step_up(request: Request) -> None:
    """An unattended credential mode needs a real WebAuthn assertion, even in opt-in passkey
    mode with nothing enrolled (where the middleware lets mutations through)."""
    settings = getattr(request.app.state, "settings", None)
    if settings is not None and settings.dev_mode:
        return
    if not request.scope.get("state", {}).get("webauthn_verified"):
        raise HTTPException(
            status_code=403,
            detail="Enroll a passkey in Setup & Auth first: this needs a passkey step-up.",
        )


async def _run_mode_action(
    request: Request, event: str, mode_id: str, action: Any
) -> dict[str, Any]:
    owner = str(request.scope.get("state", {}).get("owner_user", "")) or None
    try:
        await action
    except UnknownTerminalAuthModeError as exc:
        raise HTTPException(status_code=404, detail="Unknown terminal auth mode") from exc
    except TerminalAuthModeError as exc:
        emit_security_audit(f"{event}_refused", actor=owner, details={"mode": mode_id})
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    emit_security_audit(event, actor=owner, details={"mode": mode_id})
    return await _get_ug_provisioner(request.app).status()


@router.post("/api/terminal/auth-mode")
async def select_terminal_auth_mode(
    payload: TerminalAuthModeRequest, request: Request
) -> dict[str, Any]:
    """WebAuthn-guarded (default-deny) switch of the terminal bearer mode (#122).

    `obo` reverts every terminal consumer to OBO immediately; any other id is a mode a
    registered auth plugin supplied, and turning one on always needs a passkey step-up.
    """
    _check_terminal_allowed(request.app)
    _record_obo_token(request)
    modes = _auth_modes(request.app)
    if payload.mode != OBO_MODE_ID:
        _require_passkey_step_up(request)
    return await _run_mode_action(
        request, "terminal_auth_mode_select", payload.mode, modes.select(payload.mode)
    )


@router.post("/api/terminal/auth-mode/forget")
async def forget_terminal_auth_mode(
    payload: TerminalAuthModeRequest, request: Request
) -> dict[str, Any]:
    """WebAuthn-guarded (default-deny): the plugin wipes the credential its mode stored."""
    _check_terminal_allowed(request.app)
    _record_obo_token(request)
    modes = _auth_modes(request.app)
    _require_passkey_step_up(request)
    return await _run_mode_action(
        request, "terminal_auth_mode_forget", payload.mode, modes.forget(payload.mode)
    )


@router.post("/api/terminal/sessions")
async def create_terminal_session(
    payload: CreateTerminalRequest,
    request: Request,
) -> dict[str, Any]:
    """WebAuthn-guarded (default-deny) PTY session creation."""
    _check_terminal_allowed(request.app)
    _record_obo_token(request)
    prov = getattr(request.app.state, "ug_provisioner", None)
    if prov is not None:
        # Zero-click (#120): a deferred `ug configure` retries as soon as a terminal opens.
        prov.kick_if_pending()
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
    try:
        _check_terminal_allowed(websocket.app)
    except HTTPException as exc:
        await websocket.close(code=4403, reason=str(exc.detail))
        return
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
    reader_removed = False
    ws_closed_by_server = False

    def _remove_fd_reader() -> None:
        nonlocal reader_removed
        if not reader_removed:
            reader_removed = True
            with contextlib.suppress(NotImplementedError, ValueError, OSError):
                loop.remove_reader(fd)

    if not sess.closed.is_set() and not sess.fd_closed:
        with contextlib.suppress(NotImplementedError, ValueError, OSError):
            loop.add_reader(fd, readable.set)
    else:
        reader_removed = True

    async def _read_pty() -> None:
        try:
            while not stop.is_set() and not sess.closed.is_set() and not sess.fd_closed:
                try:
                    data = os.read(fd, 4096)
                    if not data:
                        break
                    text = decoder.decode(data, final=False)
                    if text and not stop.is_set() and not sess.closed.is_set():
                        await websocket.send_text(text)
                except BlockingIOError:
                    readable.clear()
                    if stop.is_set() or sess.closed.is_set() or sess.fd_closed:
                        break
                    with contextlib.suppress(TimeoutError):
                        await asyncio.wait_for(readable.wait(), timeout=0.25)
                except OSError:
                    break
            if not stop.is_set() and not sess.closed.is_set():
                tail = decoder.decode(b"", final=True)
                if tail:
                    with contextlib.suppress(Exception):
                        await websocket.send_text(tail)
        finally:
            _remove_fd_reader()

    reader = asyncio.create_task(_read_pty())

    async def _detach_from_manager() -> None:
        nonlocal ws_closed_by_server
        stop.set()
        readable.set()
        _remove_fd_reader()
        reader.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await reader
        if not ws_closed_by_server:
            ws_closed_by_server = True
            with contextlib.suppress(Exception):
                await websocket.close(code=4410, reason="Terminal session closed")

    mgr.register_ws_detach(session_id, _detach_from_manager)

    try:
        while not stop.is_set() and not sess.closed.is_set() and not sess.fd_closed:
            msg = await websocket.receive_text()
            if stop.is_set() or sess.closed.is_set() or sess.fd_closed:
                break
            if msg.startswith("\x1b]resize:"):
                parts = msg.removeprefix("\x1b]resize:").split(",")
                if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
                    mgr.resize(session_id, rows=int(parts[0]), cols=int(parts[1]))
            else:
                raw = msg.encode("utf-8")
                view = memoryview(raw)
                written = 0
                while written < len(view):
                    if stop.is_set() or sess.closed.is_set() or sess.fd_closed:
                        break
                    try:
                        n = os.write(fd, view[written:])
                        if n <= 0:
                            break
                        written += n
                    except BlockingIOError:
                        await asyncio.sleep(0.005)
                    except OSError:
                        break
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        stop.set()
        readable.set()
        _remove_fd_reader()
        reader.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await reader
        mgr.detach_ws(session_id)
        await mgr.reap_exited_sessions()
