"""Auto-registered owner routes for the Sandbox setting and reusable Sandboxes (#290).

* ``PUT /api/sandboxes/setting`` ``{"mode": "new_each_run"}`` or ``{"mode": "reuse",
  "sandbox_name": "pf-box-…"}``: where runs go. A new Sandbox for each run is the default (and
  "stop using it"). Reuse takes only a reusable Sandbox the owner has (404 otherwise) that is
  ready or being created (409 for a failed one). Idempotent.
* ``POST /api/sandboxes``: create a reusable Sandbox. The record (with the id the Sandbox is
  created under) is written now; the worker creates it with persistence on and runs the same
  root bootstrap and hardening as a run Sandbox, once. Asking again while one is being created
  returns that one. 409 when signed out, without the hardening, or at the cap of 3.
* ``POST /api/sandboxes/{name}/stop``: stop it. Its files are kept, and the next run in it
  starts it again and hardens it again. ``DELETE /api/sandboxes/{name}``: delete it, the only
  path that ever does (with an audit record; the setting falls back). Both 404 for anything
  that is not the owner's reusable Sandbox, and 409 while a run is using it or it is being
  created. Idempotent. An open worker chat in it (#313) does not refuse either: both close it
  first, with the reason on its run (the UI warns how many first: ``active_runs``).

Every reply is the ``SandboxSettingsView`` (also ``AgentView.sandboxes``). Guarded like every
mutating route by ``TrustBoundaryMiddleware`` (owner + JWKS + Origin + CSRF); the Path A socket
never mounts registry routers. The Sandbox calls go through the app's Sandbox client on the
owner's secure-code credential.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from codaf.api.runs import _secure_code_signed_out
from codaf.api.views import ReusableSandboxView, SandboxSettingsView
from codaf.db.pool import request_db_connection
from codaf.execution import reusable
from codaf.interfaces.credentials import CredentialUnavailableError
from codaf.interfaces.sandbox import SandboxClientError, SandboxState
from codaf.observability import emit_security_audit
from codaf.worker.chats import (
    SANDBOX_DELETED,
    SANDBOX_STOPPED_BY_OWNER,
    open_chat_runs_in,
    request_close,
)

logger = logging.getLogger(__name__)

MOUNTED_WHEN = "developer_mode"  # #373: these routes do not exist in the validation app
router = APIRouter(prefix="/api/sandboxes", tags=["floorplan"])

_TEAM = "default"
STATE_TIMEOUT_SECONDS = 4.0
SIGN_IN = "Sign in with secure code first: PartyFact makes and changes Sandboxes as you"
NOT_FOUND = "No reusable Sandbox of yours has that name"
IN_USE = "Run {run} is using it. Wait for the run to end, or cancel it"
CREATING = "It is still being created and hardened. Wait a minute"
NO_CLIENT = "Sandboxes are not set up in this app"
NO_HARDENING = "This install cannot harden a reusable Sandbox"
AT_CAP = (
    f"You have {reusable.MAX_REUSABLE_SANDBOXES} reusable Sandboxes. Delete one to create another"
)
_STATES: dict[SandboxState, str] = {
    SandboxState.RUNNING: "running",
    SandboxState.STOPPING: "stopping",
    SandboxState.STOPPED: "stopped",
    SandboxState.PROVISIONING: "starting",
}


class SettingBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: Literal["new_each_run", "reuse"]
    sandbox_name: str | None = Field(default=None, max_length=64)


def _owner(request: Request) -> str:
    return str(request.scope["state"]["owner_user"])


def _client(request: Request) -> Any:
    return getattr(request.app.state, "sandbox_client", None)


async def _states(request: Request, boxes: list[reusable.ReusableBox]) -> dict[str, str | None]:
    """What the Sandboxes API says about each box now; null when it was not asked."""
    client = _client(request)
    if client is None or not boxes or await _secure_code_signed_out(request):
        return {}

    async def one(box: reusable.ReusableBox) -> str | None:
        info = await client.get(box.sandbox_id)
        return "gone" if info is None else _STATES.get(info.state)

    try:
        found = await asyncio.wait_for(
            asyncio.gather(*(one(b) for b in boxes), return_exceptions=True),
            STATE_TIMEOUT_SECONDS,
        )
    except TimeoutError:
        return {}
    return {b.sandbox_id: (v if isinstance(v, str) else None) for b, v in zip(boxes, found,
                                                                              strict=True)}


async def settings_view(request: Request, conn: Any, owner: str) -> SandboxSettingsView:
    """The owner's Sandbox setting and reusable Sandboxes (``AgentView.sandboxes``)."""
    mode, selected = await reusable.get_setting(conn, owner)
    boxes = await reusable.list_boxes(conn, owner)
    users = {b.sandbox_id: await reusable.in_use_by(conn, b.sandbox_id) for b in boxes}
    # #313/#315: runs and open chats share it; Stop and Delete close the chats (the UI warns)
    active = {b.sandbox_id: await reusable.active_run_ids(conn, b.sandbox_id) for b in boxes}
    states = await _states(request, boxes)
    views = []
    for b in boxes:
        free = users[b.sandbox_id] is None and b.status != reusable.STATUS_CREATING
        views.append(
            ReusableSandboxView(
                name=b.name,
                status=b.status,  # type: ignore[arg-type]  # deleted ones are not listed
                status_reason=b.status_reason,
                state=states.get(b.sandbox_id),  # type: ignore[arg-type]
                created_at=b.created_at.isoformat(),
                in_use_by_run_id=users[b.sandbox_id],
                selected=mode == reusable.MODE_REUSE and selected == b.sandbox_id,
                can_select=b.status in {reusable.STATUS_READY, reusable.STATUS_CREATING},
                can_stop=free and states.get(b.sandbox_id) in {"running", "starting"},
                can_delete=free,
                active_runs=len(active[b.sandbox_id]),
                capacity=reusable.SHARED_SANDBOX_CAPACITY,
            )
        )
    blocked = await _create_blocked(request, boxes)
    return SandboxSettingsView(
        mode=mode,
        sandbox_name=selected if mode == reusable.MODE_REUSE else None,
        sandboxes=views,
        can_create=blocked is None,
        create_blocked_reason=blocked,
    )


async def _create_blocked(request: Request, boxes: list[reusable.ReusableBox]) -> str | None:
    prepare = getattr(request.app.state, "prepare_worker", None)
    if _client(request) is None:
        return NO_CLIENT
    if not callable(getattr(prepare, "harden", None)):
        return NO_HARDENING
    if await _secure_code_signed_out(request):
        return SIGN_IN
    creating = any(b.status == reusable.STATUS_CREATING for b in boxes)
    if not creating and len(boxes) >= reusable.MAX_REUSABLE_SANDBOXES:
        return AT_CAP
    return None


def _wake(request: Request) -> None:
    worker = getattr(request.app.state, "worker", None)
    wake = getattr(worker, "wake", None)
    if callable(wake):
        wake()


async def _free_box(conn: Any, owner: str, name: str) -> reusable.ReusableBox:
    """The owner's box, locked, with no run using it; 404 / 409 otherwise."""
    box = await reusable.get_box(conn, owner, name, for_update=True)
    if box is None:
        raise HTTPException(status_code=404, detail=NOT_FOUND)
    if box.status == reusable.STATUS_CREATING:
        raise HTTPException(status_code=409, detail=CREATING)
    run = await reusable.in_use_by(conn, box.sandbox_id)
    if run is not None:
        raise HTTPException(status_code=409, detail=IN_USE.format(run=run))
    return box


async def _sandbox_call(request: Request, call: Any) -> Any:
    try:
        return await call
    except CredentialUnavailableError:
        raise HTTPException(status_code=409, detail=SIGN_IN) from None
    except SandboxClientError as exc:
        logger.warning("Sandbox call failed: %s", type(exc).__name__)
        raise HTTPException(
            status_code=502, detail=f"The Sandboxes API did not do it ({type(exc).__name__})"
        ) from None


@router.put("/setting", response_model=SandboxSettingsView)
async def set_setting(body: SettingBody, request: Request) -> SandboxSettingsView:
    owner = _owner(request)
    async with request_db_connection(request) as conn:
        assert conn is not None
        sandbox_id: str | None = None
        if body.mode == reusable.MODE_REUSE:
            box = await reusable.get_box(conn, owner, body.sandbox_name or "")
            if box is None or box.status == reusable.STATUS_DELETED:
                raise HTTPException(status_code=404, detail=NOT_FOUND)
            if box.status in {reusable.STATUS_FAILED, reusable.STATUS_RETIRED}:
                raise HTTPException(
                    status_code=409,
                    detail=box.status_reason or "PartyFact no longer runs in it. Create another",
                )
            sandbox_id = box.sandbox_id
        await reusable.set_setting(
            conn, owner=owner, team_id=_TEAM, mode=body.mode, sandbox_id=sandbox_id
        )
        view = await settings_view(request, conn, owner)
    emit_security_audit(
        "sandbox_setting_set", actor=owner, details={"mode": body.mode, "sandbox": sandbox_id}
    )
    _wake(request)  # queued runs may go now
    return view


@router.post("", response_model=SandboxSettingsView)
async def create_reusable(request: Request) -> SandboxSettingsView:
    owner = _owner(request)
    async with request_db_connection(request) as conn:
        assert conn is not None
        async with conn.transaction():
            # One owner at a time: two clicks never make two
            await conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (f"pf-box:{owner}",))
            blocked = await _create_blocked(request, await reusable.list_boxes(conn, owner))
            if blocked is not None:
                raise HTTPException(status_code=409, detail=blocked)
            box = await reusable.create_box(conn, owner=owner, team_id=_TEAM)
            if box is None:
                raise HTTPException(status_code=409, detail=AT_CAP)
        view = await settings_view(request, conn, owner)
    emit_security_audit("reusable_sandbox_requested", actor=owner, details={"sandbox": box.name})
    _wake(request)  # the worker creates and hardens it
    return view


@router.post("/{name}/stop", response_model=SandboxSettingsView)
async def stop_reusable(name: str, request: Request) -> SandboxSettingsView:
    owner = _owner(request)
    client = _client(request)
    async with request_db_connection(request) as conn:
        assert conn is not None
        async with conn.transaction():
            box = await _free_box(conn, owner, name)
            if box.status == reusable.STATUS_DELETED:
                raise HTTPException(status_code=404, detail=NOT_FOUND)
            if client is None:
                raise HTTPException(status_code=409, detail=NO_CLIENT)
            # #313: its open chats close (the final push reads the run folder, not the Sandbox)
            await request_close(conn, await open_chat_runs_in(conn, box.sandbox_id),
                                SANDBOX_STOPPED_BY_OWNER)
            info = await _sandbox_call(request, client.get(box.sandbox_id))
            if info is not None and info.state is SandboxState.RUNNING:
                # End every process in it and clear Python's user site first: at the next start
                # the image runs unisolated python from the home, with sudo, before PartyFact
                await _sandbox_call(
                    request,
                    client.exec(box.sandbox_id, reusable.reused_reset_argv("end"),
                                timeout_seconds=30),
                )
            if info is not None and info.state is not SandboxState.STOPPED:
                await _sandbox_call(request, client.stop(box.sandbox_id))
        view = await settings_view(request, conn, owner)
    emit_security_audit("reusable_sandbox_stopped", actor=owner, details={"sandbox": box.name})
    _wake(request)  # #313: the worker closes its chats
    return view


@router.delete("/{name}", response_model=SandboxSettingsView)
async def delete_reusable(name: str, request: Request) -> SandboxSettingsView:
    """The only path that ever deletes a reusable Sandbox: the owner's own request."""
    owner = _owner(request)
    client = _client(request)
    async with request_db_connection(request) as conn:
        assert conn is not None
        async with conn.transaction():
            box = await _free_box(conn, owner, name)
            if box.status != reusable.STATUS_DELETED:
                if client is None:
                    raise HTTPException(status_code=409, detail=NO_CLIENT)
                # #313: its open chats close (the final push reads the run folder)
                await request_close(conn, await open_chat_runs_in(conn, box.sandbox_id),
                                    SANDBOX_DELETED)
                await _sandbox_call(request, client.delete_reusable(box.sandbox_id))
                await reusable.mark_deleted(conn, sandbox_id=box.sandbox_id, deleted_by=owner)
                emit_security_audit(
                    "reusable_sandbox_deleted", actor=owner, details={"sandbox": box.name}
                )
        view = await settings_view(request, conn, owner)
    _wake(request)
    return view
