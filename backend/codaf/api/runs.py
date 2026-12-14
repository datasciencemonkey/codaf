"""Auto-registered /api/runs endpoints: run status, SSE live transcript & owner input reply."""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from codaf.db.pool import request_db_connection
from codaf.execution.artifacts import ArtifactSecurityError, safe_iter_event_lines

router = APIRouter(prefix="/api/runs", tags=["runs"])


class RunInputRequest(BaseModel):
    answer: str = Field(min_length=1, max_length=8000)


@router.get("")
async def list_runs(request: Request) -> dict[str, Any]:
    async with request_db_connection(request) as conn:
        assert conn is not None
        cur = await conn.execute(
            """
            SELECT run_id, factory_id, issue_number, attempt, target, sandbox_name, state, pr_url
            FROM codaf.runs
            ORDER BY started_at DESC
            LIMIT 50
            """
        )
        rows = await cur.fetchall()
    return {
        "runs": [
            {
                "run_id": r[0],
                "factory_id": r[1],
                "issue_number": int(r[2]),
                "attempt": int(r[3]),
                "target": r[4],
                "sandbox_name": r[5],
                "state": r[6],
                "pr_url": r[7],
                "ssh_command": f"databricks sandbox ssh {r[5]}" if r[5] else None,
            }
            for r in rows
        ]
    }


@router.get("/{run_id}")
async def get_run(run_id: str, request: Request) -> dict[str, Any]:
    async with request_db_connection(request) as conn:
        assert conn is not None
        cur = await conn.execute(
            """
            SELECT run_id, factory_id, issue_number, attempt, target, sandbox_id,
                   sandbox_name, state, exit_code, pr_url, usd_spent, summary, run_folder
            FROM codaf.runs
            WHERE run_id = %s
            """,
            (run_id,),
        )
        r = await cur.fetchone()
    if r is None:
        raise HTTPException(status_code=404, detail="Run not found")
    return {
        "run_id": r[0],
        "factory_id": r[1],
        "issue_number": int(r[2]),
        "attempt": int(r[3]),
        "target": r[4],
        "sandbox_id": r[5],
        "sandbox_name": r[6],
        "state": r[7],
        "exit_code": r[8],
        "pr_url": r[9],
        "usd_spent": float(r[10] or 0.0),
        "summary": r[11],
        "ssh_command": f"databricks sandbox ssh {r[6]}" if r[6] else None,
    }


@router.get("/{run_id}/stream")
async def stream_run_events(run_id: str, request: Request) -> StreamingResponse:
    """SSE stream replaying events.jsonl with Last-Event-ID resume & proxy-safe headers."""
    async with request_db_connection(request) as conn:
        assert conn is not None
        cur = await conn.execute(
            "SELECT run_folder FROM codaf.runs WHERE run_id = %s",
            (run_id,),
        )
        row = await cur.fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Run not found")
    run_folder = Path(row[0]) if row[0] else None

    raw_last_id = request.headers.get("last-event-id", "0").strip()
    try:
        start_after = int(raw_last_id)
    except ValueError:
        start_after = 0

    allowed_root = getattr(request.app.state, "runs_root", None)

    async def _gen() -> AsyncIterator[str]:
        yield ": keepalive\n\n"
        if run_folder is not None:
            try:
                for seq, safe_line in safe_iter_event_lines(
                    run_folder,
                    start_after=start_after,
                    allowed_root=allowed_root,
                ):
                    yield f"id: {seq}\nevent: run_event\ndata: {safe_line}\n\n"
            except ArtifactSecurityError:
                return

    return StreamingResponse(
        _gen(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/{run_id}/input")
async def answer_run_input(
    run_id: str,
    payload: RunInputRequest,
    request: Request,
) -> dict[str, Any]:
    """WebAuthn-guarded owner_browser-only atomic answer to awaiting_input (no duplicates)."""
    owner = str(request.scope["state"]["owner_user"])
    async with request_db_connection(request) as conn:
        assert conn is not None
        async with conn.transaction():
            cur = await conn.execute(
                """
                SELECT team_id, factory_id
                FROM codaf.runs
                WHERE run_id = %s AND state = 'awaiting_input'
                FOR UPDATE
                """,
                (run_id,),
            )
            row = await cur.fetchone()
            if row is None:
                raise HTTPException(status_code=404, detail="Run not awaiting input")

            msg_cur = await conn.execute(
                """
                INSERT INTO codaf.messages
                  (team_id, launched_by, factory_id, run_id, direction, body, answered_at)
                VALUES (%s, %s, %s, %s, 'owner_to_run', %s, NOW())
                ON CONFLICT DO NOTHING
                RETURNING msg_id
                """,
                (row[0], owner, row[1], run_id, payload.answer),
            )
            if await msg_cur.fetchone() is None:
                raise HTTPException(
                    status_code=409,
                    detail="Run input has already been answered",
                )
            await conn.execute(
                """
                INSERT INTO codaf.events
                  (team_id, launched_by, factory_id, run_id, source, type, data)
                VALUES (%s, %s, %s, %s, 'human', 'owner_input_answered', '{}'::jsonb)
                """,
                (row[0], owner, row[1], run_id),
            )
    worker = getattr(request.app.state, "worker", None)
    if worker is not None and hasattr(worker, "wake"):
        worker.wake()
    return {"run_id": run_id, "recorded": True}
