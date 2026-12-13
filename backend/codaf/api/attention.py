"""Auto-registered Attention Queue, Ticket Approval (TOCTOU-bound), Run Control & Worker API."""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request

router = APIRouter(tags=["attention"])


def _get_conn(request: Request):
    conn = getattr(request.app.state, "db_conn", None)
    if conn is None:
        raise HTTPException(status_code=503, detail="Database connection not configured")
    return conn


@router.get("/api/attention")
async def attention_queue(request: Request) -> dict[str, Any]:
    """Cross-project Attention Queue: needs_human, awaiting_input, pending approvals, auth/hb."""
    conn = _get_conn(request)
    items: list[dict[str, Any]] = []

    cur_runs = await conn.execute(
        """
        SELECT run_id, factory_id, issue_number, state, summary, pr_url, run_folder
        FROM codaf.runs
        WHERE state IN ('needs_human', 'awaiting_input', 'in_review', 'paused_auth')
        ORDER BY last_event_at DESC
        """
    )
    for (
        run_id,
        factory_id,
        issue_num,
        state,
        summary,
        pr_url,
        run_folder,
    ) in await cur_runs.fetchall():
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

    cur_tickets = await conn.execute(
        """
        SELECT factory_id, issue_number, title, est_usd
        FROM codaf.tickets
        WHERE approved_by IS NULL OR approved_body_hash IS DISTINCT FROM body_hash
        ORDER BY updated_at DESC
        """
    )
    for factory_id, issue_num, title, est_usd in await cur_tickets.fetchall():
        items.append(
            {
                "id": f"{factory_id}#{int(issue_num)}",
                "kind": "ticket_approval",
                "factory_id": factory_id,
                "issue_number": int(issue_num),
                "title": title,
                "est_usd": float(est_usd),
            }
        )

    cur_mcp = await conn.execute(
        """
        SELECT approval_id, factory_id, tool_name, args_sha256
        FROM codaf.mcp_write_approvals
        WHERE status = 'pending'
        ORDER BY created_at DESC
        """
    )
    for approval_id, factory_id, tool_name, args_sha256 in await cur_mcp.fetchall():
        items.append(
            {
                "id": approval_id,
                "kind": "mcp_write_approval",
                "approval_id": approval_id,
                "factory_id": factory_id,
                "tool_name": tool_name,
                "args_sha256": args_sha256,
            }
        )

    auth_state = await request.app.state.broker.auth_state()
    if auth_state in {"EXPIRING_SOON", "PAUSED_AUTH", "UNAUTHENTICATED"}:
        items.append({"id": f"auth:{auth_state}", "kind": "auth_warning", "auth_state": auth_state})

    return {"items": items}


@router.post("/api/tickets/{factory_id}/{issue_number}/approve")
async def approve_ticket(
    factory_id: str,
    issue_number: int,
    request: Request,
) -> dict[str, Any]:
    """WebAuthn-guarded TOCTOU-bound human ticket approval (binds body_hash, paths, depends_on)."""
    conn = _get_conn(request)
    owner = str(request.scope["state"]["owner_user"])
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
        WHERE factory_id = %s AND issue_number = %s
        RETURNING factory_id, issue_number, approved_by, approved_body_hash
        """,
        (owner, factory_id, issue_number),
    )
    row = await cur.fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Ticket not found")
    return {
        "factory_id": row[0],
        "issue_number": int(row[1]),
        "approved_by": row[2],
        "approved_body_hash": row[3],
    }


@router.post("/api/runs/{run_id}/cancel")
async def cancel_run(run_id: str, request: Request) -> dict[str, Any]:
    """WebAuthn-guarded cancellation of any non-terminal run."""
    conn = _get_conn(request)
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
    conn = _get_conn(request)
    owner = str(request.scope["state"]["owner_user"])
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
