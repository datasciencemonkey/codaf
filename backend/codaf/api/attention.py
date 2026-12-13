"""Auto-registered Attention Queue, Ticket Approval (TOCTOU-bound), Run Control & Worker API."""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from codaf.db.pool import request_db_connection
from codaf.genie.client import GenieAuthRequiredError, GenieOneClient

router = APIRouter(tags=["attention"])


class ApproveTicketRequest(BaseModel):
    expected_body_hash: str = Field(min_length=1)
    expected_paths: list[str] | None = None
    expected_depends_on: list[int] | None = None


class ApproveMcpWriteRequest(BaseModel):
    expected_args_sha256: str = Field(min_length=1)
    mcp_service: str = "system.ai.genie_one_mcp"


@router.get("/api/attention")
async def attention_queue(request: Request) -> dict[str, Any]:
    """Cross-project Attention Queue: needs_human, awaiting_input, pending approvals, auth/hb."""
    items: list[dict[str, Any]] = []
    async with request_db_connection(request) as conn:
        assert conn is not None
        cur_runs = await conn.execute(
            """
            SELECT run_id, factory_id, issue_number, state, summary, pr_url, run_folder
            FROM codaf.runs
            WHERE state IN ('needs_human', 'awaiting_input', 'in_review', 'paused_auth')
            ORDER BY last_event_at DESC
            """
        )
        run_rows = await cur_runs.fetchall()

        cur_tickets = await conn.execute(
            """
            SELECT factory_id, issue_number, title, est_usd, body_hash, paths, depends_on
            FROM codaf.tickets
            WHERE approved_by IS NULL OR approved_body_hash IS DISTINCT FROM body_hash
            ORDER BY updated_at DESC
            """
        )
        ticket_rows = await cur_tickets.fetchall()

        cur_mcp = await conn.execute(
            """
            SELECT approval_id, factory_id, tool_name, args_json, args_sha256
            FROM codaf.mcp_write_approvals
            WHERE status = 'pending'
            ORDER BY created_at DESC
            """
        )
        mcp_rows = await cur_mcp.fetchall()

    for (
        run_id,
        factory_id,
        issue_num,
        state,
        summary,
        pr_url,
        run_folder,
    ) in run_rows:
        question: str | None = None
        if state == "awaiting_input":
            if run_folder:
                req_path = Path(run_folder) / "input_request.json"
                if req_path.exists():
                    try:
                        question = str(
                            json.loads(req_path.read_text(encoding="utf-8")).get("question") or ""
                        )
                    except Exception:  # noqa: S110
                        question = None
            if not question:
                question = summary or ""
        items.append(
            {
                "id": run_id,
                "kind": state,
                "run_id": run_id,
                "factory_id": factory_id,
                "issue_number": int(issue_num),
                "summary": summary or "",
                "question": question,
                "pr_url": pr_url,
            }
        )

    for (
        factory_id,
        issue_num,
        title,
        est_usd,
        body_hash,
        paths,
        depends_on,
    ) in ticket_rows:
        items.append(
            {
                "id": f"{factory_id}#{int(issue_num)}",
                "kind": "ticket_approval",
                "factory_id": factory_id,
                "issue_number": int(issue_num),
                "title": title,
                "est_usd": float(est_usd),
                "body_hash": body_hash,
                "paths": list(paths or []),
                "depends_on": [int(x) for x in (depends_on or [])],
            }
        )

    for approval_id, factory_id, tool_name, args_json, args_sha256 in mcp_rows:
        items.append(
            {
                "id": approval_id,
                "kind": "mcp_write_approval",
                "approval_id": approval_id,
                "factory_id": factory_id,
                "tool_name": tool_name,
                "args_json": dict(args_json or {}),
                "args_sha256": args_sha256,
            }
        )

    auth_state = await request.app.state.broker.auth_state()
    if auth_state in {"EXPIRING_SOON", "PAUSED_AUTH", "UNAUTHENTICATED"}:
        items.append({"id": f"auth:{auth_state}", "kind": "auth_warning", "auth_state": auth_state})

    worker = getattr(request.app.state, "worker", None)
    return {"items": items, "worker_paused": bool(getattr(worker, "paused", False))}


@router.post("/api/tickets/{factory_id}/{issue_number}/approve")
async def approve_ticket(
    factory_id: str,
    issue_number: int,
    payload: ApproveTicketRequest,
    request: Request,
) -> dict[str, Any]:
    """WebAuthn-guarded TOCTOU-bound human ticket approval (binds body_hash, paths, depends_on)."""
    owner = str(request.scope["state"]["owner_user"])
    async with request_db_connection(request) as conn:
        assert conn is not None
        cur = await conn.execute(
            """
            UPDATE codaf.tickets
            SET approved_by = %s,
                approved_at = NOW(),
                approved_body_hash = body_hash,
                approved_paths = paths,
                approved_depends_on = depends_on,
                gate_state = 'approved',
                updated_at = NOW()
            WHERE factory_id = %s
              AND issue_number = %s
              AND body_hash = %s
              AND (%s::text[] IS NULL OR paths = %s::text[])
              AND (%s::int[] IS NULL OR depends_on = %s::int[])
            RETURNING factory_id, issue_number, approved_by, approved_body_hash,
                      approved_paths, approved_depends_on
            """,
            (
                owner,
                factory_id,
                issue_number,
                payload.expected_body_hash,
                payload.expected_paths,
                payload.expected_paths,
                payload.expected_depends_on,
                payload.expected_depends_on,
            ),
        )
        row = await cur.fetchone()
        if row is None:
            exists_cur = await conn.execute(
                "SELECT body_hash FROM codaf.tickets WHERE factory_id = %s AND issue_number = %s",
                (factory_id, issue_number),
            )
            if await exists_cur.fetchone() is None:
                raise HTTPException(status_code=404, detail="Ticket not found")
            raise HTTPException(
                status_code=409,
                detail=(
                    "Ticket changed since review (expected_body_hash/paths/depends_on mismatch); "
                    "re-review before approving"
                ),
            )
    worker = getattr(request.app.state, "worker", None)
    if worker is not None and hasattr(worker, "wake"):
        worker.wake()
    return {
        "factory_id": row[0],
        "issue_number": int(row[1]),
        "approved_by": row[2],
        "approved_body_hash": row[3],
        "approved_paths": list(row[4] or []),
        "approved_depends_on": [int(x) for x in (row[5] or [])],
    }


@router.post("/api/mcp-approvals/{approval_id}/approve")
async def approve_mcp_write(
    approval_id: str,
    payload: ApproveMcpWriteRequest,
    request: Request,
) -> dict[str, Any]:
    """WebAuthn-guarded hash-bound execution of a queued MCP write strictly with fresh OBO."""
    genie: GenieOneClient | None = getattr(request.app.state, "genie_client", None)
    if genie is None:
        raise HTTPException(status_code=503, detail="Genie One client not configured")
    owner = str(request.scope["state"]["owner_user"])
    fresh_obo = (request.headers.get("X-Forwarded-Access-Token") or "").strip()
    if not fresh_obo:
        raise HTTPException(
            status_code=401,
            detail="Fresh X-Forwarded-Access-Token OBO header is required to execute MCP writes",
        )
    try:
        return await genie.approve_and_execute_write(
            approval_id=approval_id,
            expected_args_sha256=payload.expected_args_sha256,
            approver=owner,
            fresh_obo_token=fresh_obo,
            mcp_service=payload.mcp_service,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except GenieAuthRequiredError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/api/mcp-approvals/{approval_id}/reject")
async def reject_mcp_write(approval_id: str, request: Request) -> dict[str, Any]:
    """WebAuthn-guarded rejection/dismissal of a pending MCP write approval."""
    owner = str(request.scope["state"]["owner_user"])
    async with request_db_connection(request) as conn:
        assert conn is not None
        cur = await conn.execute(
            """
            UPDATE codaf.mcp_write_approvals
            SET status = 'rejected', approved_by = %s, approved_at = NOW()
            WHERE approval_id = %s AND status = 'pending'
            RETURNING approval_id, status
            """,
            (owner, approval_id),
        )
        row = await cur.fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Pending MCP write approval not found")
    return {"approval_id": row[0], "status": row[1]}


@router.post("/api/runs/{run_id}/cancel")
async def cancel_run(run_id: str, request: Request) -> dict[str, Any]:
    """WebAuthn-guarded cancellation of any non-terminal run."""
    async with request_db_connection(request) as conn:
        assert conn is not None
        cur = await conn.execute(
            """
            UPDATE codaf.runs
            SET state = 'cancelled', ended_at = NOW(), last_event_at = NOW()
            WHERE run_id = %s AND state NOT IN ('done', 'closed_unmerged', 'cancelled')
            RETURNING run_id, state
            """,
            (run_id,),
        )
        row = await cur.fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Active run not found")
    return {"run_id": row[0], "state": row[1]}


@router.post("/api/runs/{run_id}/retry")
async def retry_run(run_id: str, request: Request) -> dict[str, Any]:
    """WebAuthn-guarded retry creating attempt+1 queued run linked via parent_run_id."""
    owner = str(request.scope["state"]["owner_user"])
    async with request_db_connection(request) as conn:
        assert conn is not None
        cur = await conn.execute(
            """
            SELECT team_id, factory_id, issue_number, attempt, target, base_sha, harness
            FROM codaf.runs
            WHERE run_id = %s AND state IN ('needs_human', 'failed')
            """,
            (run_id,),
        )
        old = await cur.fetchone()
        if old is None:
            raise HTTPException(status_code=404, detail="Retryable run not found")
        new_run_id = f"run_{uuid.uuid4().hex[:12]}"
        await conn.execute(
            """
            INSERT INTO codaf.runs
              (run_id, team_id, launched_by, factory_id, issue_number, attempt,
               parent_run_id, target, base_sha, harness, state)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'queued')
            """,
            (
                new_run_id,
                old[0],
                owner,
                old[1],
                int(old[2]),
                int(old[3]) + 1,
                run_id,
                old[4],
                old[5],
                old[6],
            ),
        )
    return {"run_id": new_run_id, "parent_run_id": run_id, "attempt": int(old[3]) + 1}


@router.get("/api/worker/status")
async def worker_status(request: Request) -> dict[str, Any]:
    worker = getattr(request.app.state, "worker", None)
    return {
        "paused": bool(getattr(worker, "paused", False)),
        "is_leader": bool(getattr(worker, "is_leader", False)),
        "epoch": getattr(worker, "epoch", None),
    }


@router.post("/api/worker/pause")
async def pause_worker(request: Request) -> dict[str, bool]:
    worker = getattr(request.app.state, "worker", None)
    if worker is not None:
        worker.paused = True
    return {"paused": True}


@router.post("/api/worker/resume")
async def resume_worker(request: Request) -> dict[str, bool]:
    worker = getattr(request.app.state, "worker", None)
    if worker is not None:
        worker.paused = False
    return {"paused": False}
