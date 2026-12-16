"""Auto-registered /api/runs endpoints: run status, SSE live transcript & owner input reply."""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from codaf.db.pool import request_db_connection
from codaf.execution.artifacts import ArtifactSecurityError, safe_iter_event_lines

router = APIRouter(prefix="/api/runs", tags=["runs"])

TERMINAL_STREAM_STATES = frozenset(
    {"done", "failed", "cancelled", "closed_unmerged", "needs_human", "in_review", "awaiting_input"}
)


class RunInputRequest(BaseModel):
    answer: str = Field(min_length=1, max_length=8000)


def _iso(value: Any) -> str | None:
    return value.isoformat() if value is not None else None


# Both run getters add the self-explaining triage columns (#101) as plain SQL literals:
# - summary: the worker-observed summary wins; the untrusted agent report summary is only a
#   fallback (`->>` yields NULL for non-object reports).
# - title: the ticket for this exact (factory_id, issue_number); NULL when none was synced.
# - last_event_at: owner answers log events without bumping runs.last_event_at, so take the
#   newest of both.
@router.get("")
async def list_runs(request: Request) -> dict[str, Any]:
    async with request_db_connection(request) as conn:
        assert conn is not None
        cur = await conn.execute(
            """
            WITH recent AS (
                SELECT * FROM codaf.runs ORDER BY started_at DESC LIMIT 50
            )
            SELECT r.run_id, r.factory_id, r.issue_number, r.attempt, r.target, r.sandbox_name,
                   r.state, r.pr_url, r.report_json,
                   COALESCE(NULLIF(r.summary, ''), NULLIF(r.report_json ->> 'summary', '')),
                   t.title,
                   GREATEST(r.last_event_at, ev.newest_at)
            FROM recent r
            LEFT JOIN codaf.tickets t
              ON t.factory_id = r.factory_id AND t.issue_number = r.issue_number
            LEFT JOIN LATERAL (
                SELECT MAX(e.at) AS newest_at FROM codaf.events e WHERE e.run_id = r.run_id
            ) ev ON TRUE
            ORDER BY r.started_at DESC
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
                "report_json": r[8],
                "ssh_command": f"databricks sandbox ssh {r[5]}" if r[5] else None,
                "summary": r[9],
                "title": r[10],
                "last_event_at": _iso(r[11]),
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
            SELECT r.run_id, r.factory_id, r.issue_number, r.attempt, r.target, r.sandbox_id,
                   r.sandbox_name, r.state, r.exit_code, r.pr_url, r.usd_spent, r.run_folder,
                   r.report_json,
                   COALESCE(NULLIF(r.summary, ''), NULLIF(r.report_json ->> 'summary', '')),
                   t.title,
                   GREATEST(r.last_event_at, ev.newest_at)
            FROM codaf.runs r
            LEFT JOIN codaf.tickets t
              ON t.factory_id = r.factory_id AND t.issue_number = r.issue_number
            LEFT JOIN LATERAL (
                SELECT MAX(e.at) AS newest_at FROM codaf.events e WHERE e.run_id = r.run_id
            ) ev ON TRUE
            WHERE r.run_id = %s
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
        "summary": r[13],
        "report_json": r[12],
        "ssh_command": f"databricks sandbox ssh {r[6]}" if r[6] else None,
        "title": r[14],
        "last_event_at": _iso(r[15]),
    }


@router.get("/{run_id}/stream")
async def stream_run_events(run_id: str, request: Request) -> StreamingResponse:
    """Live durable SSE stream tailing codaf.events with <= 15s keepalives & event: end (#60)."""
    async with request_db_connection(request) as conn:
        assert conn is not None
        cur = await conn.execute(
            "SELECT state, run_folder FROM codaf.runs WHERE run_id = %s",
            (run_id,),
        )
        row = await cur.fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Run not found")

    raw_last_id = request.headers.get("last-event-id", "").strip()
    db_cursor = 0
    file_cursor = 0
    replay_file_from_start = True
    if raw_last_id.startswith("f:"):
        try:
            file_cursor = int(raw_last_id[2:])
        except ValueError:
            file_cursor = 0
    elif raw_last_id:
        try:
            db_cursor = int(raw_last_id)
            replay_file_from_start = db_cursor == 0
        except ValueError:
            db_cursor = 0

    allowed_root = getattr(request.app.state, "runs_root", None)
    poll_interval = max(0.01, float(getattr(request.app.state, "sse_poll_interval", 0.25)))
    heartbeat_interval = min(
        15.0, max(0.02, float(getattr(request.app.state, "sse_heartbeat_interval", 15.0)))
    )

    async def _gen() -> AsyncIterator[str]:
        nonlocal db_cursor, file_cursor
        last_hb = time.monotonic()
        yield ": keepalive\n\n"

        while True:
            if await request.is_disconnected():
                return

            run_missing = False
            run_state = "queued"
            run_folder: Path | None = None
            db_rows: list[Any] = []
            async with request_db_connection(request) as db:
                assert db is not None
                r_cur = await db.execute(
                    "SELECT state, run_folder FROM codaf.runs WHERE run_id = %s",
                    (run_id,),
                )
                r_row = await r_cur.fetchone()
                if r_row is None:
                    run_missing = True
                else:
                    run_state = str(r_row[0])
                    run_folder = Path(r_row[1]) if r_row[1] else None
                    ev_cur = await db.execute(
                        """
                        SELECT event_id, at, source, type, data
                        FROM codaf.events
                        WHERE run_id = %s AND event_id > %s
                        ORDER BY event_id ASC
                        LIMIT 101
                        """,
                        (run_id, db_cursor),
                    )
                    db_rows = list(await ev_cur.fetchall())

            # DB connection is released BEFORE any yield (B8)
            if run_missing:
                missing = json.dumps({"run_id": run_id, "state": "missing"})
                yield f"event: end\ndata: {missing}\n\n"
                return

            has_more_db = len(db_rows) > 100
            page_rows = db_rows[:100]

            # Always drain new local events.jsonl lines cleanly with distinct `f:<seq>` IDs (B8)
            if run_folder is not None and (replay_file_from_start or raw_last_id.startswith("f:")):

                def _read_file_lines(
                    folder: Path = run_folder,
                    after: int = file_cursor,
                ) -> list[tuple[int, str]]:
                    try:
                        return list(
                            safe_iter_event_lines(
                                folder,
                                start_after=after,
                                allowed_root=allowed_root,
                            )
                        )
                    except ArtifactSecurityError:
                        return []

                file_lines = await asyncio.to_thread(_read_file_lines)
                for seq, safe_line in file_lines:
                    file_cursor = seq
                    yield f"id: f:{seq}\nevent: run_event\ndata: {safe_line}\n\n"

            for eid, at, src, ev_type, data in page_rows:
                db_cursor = int(eid)
                payload = json.dumps(
                    {
                        "event_id": int(eid),
                        "at": at.isoformat() if at else None,
                        "source": str(src),
                        "type": str(ev_type),
                        "data": dict(data or {}),
                    },
                    separators=(",", ":"),
                    ensure_ascii=True,
                )
                yield f"id: {db_cursor}\nevent: run_event\ndata: {payload}\n\n"

            # Drain ALL remaining pages before terminating SSE stream on terminal state (B8)
            if has_more_db:
                continue

            if run_state in TERMINAL_STREAM_STATES:
                end_data = json.dumps({"run_id": run_id, "state": run_state}, ensure_ascii=True)
                yield f"event: end\ndata: {end_data}\n\n"
                return

            now = time.monotonic()
            if now - last_hb >= heartbeat_interval:
                last_hb = now
                yield ": keepalive\n\n"

            await asyncio.sleep(poll_interval)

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
