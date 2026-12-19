"""Auto-registered /api/runs endpoints: run status, SSE live transcript & owner input reply."""

from __future__ import annotations

import asyncio
import base64
import binascii
import hashlib
import io
import json
import re
import time
import zipfile
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, Field

from codaf.auth.secure_code import secure_code_credential_provider
from codaf.db.pool import request_db_connection
from codaf.evidence.templates import MEDIA_TYPES, EvidenceKind
from codaf.execution.artifacts import ArtifactSecurityError, safe_iter_event_lines
from codaf.execution.worker_bootstrap.files import INJECTION_BLOCK_THRESHOLD

router = APIRouter(prefix="/api/runs", tags=["runs"])

TERMINAL_STREAM_STATES = frozenset(
    {"done", "failed", "cancelled", "closed_unmerged", "needs_human", "in_review", "awaiting_input"}
)


class RunInputRequest(BaseModel):
    answer: str = Field(min_length=1, max_length=8000)


def _iso(value: Any) -> str | None:
    return value.isoformat() if value is not None else None


# --- Run results (#145) --------------------------------------------------------------------
# The newest `run_results` event (source run_folder, joined as `rr`) holds what the worker read
# from the run folder: untrusted, so every field is re-checked here, and the view labels it
# convenience.
# Runs whose progress needs the secure-code credential: the dispatcher polls the run folder
# with it, so while signed out a live run cannot finish (it would wait until its budget ends).
_NEEDS_SIGN_IN_STATES = frozenset({"dispatched", "running"})
_IN_PROGRESS_STATES = frozenset({"dispatched", "running", "publishing", "paused_auth"})
_HARDENING_MARKERS = ("hardening_failed", "hardening_unavailable")
_MAX_LISTED = 20
# Claude / Codex / MCP tool names. Anything else (markup, bidi overrides, "· score 0.12") is
# agent text posing as a tool name and is dropped.
_TOOL_NAME = re.compile(r"[A-Za-z0-9_.:\-]{1,64}")


async def _secure_code_signed_out(request: Request) -> bool:
    """True only when the secure-code provider exists and reports signed out."""
    try:
        provider = secure_code_credential_provider(getattr(request.app.state, "broker", None))
        return provider is not None and not await provider.is_available()
    except Exception:
        return False


def _str(value: object, limit: int) -> str | None:
    return value[:limit] if isinstance(value, str) and value.strip() else None


def _count(value: object, fallback: int) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else fallback


def _listed(value: object, keys: tuple[str, ...]) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    out: list[dict[str, Any]] = []
    for item in value[:_MAX_LISTED]:
        if not isinstance(item, dict):
            continue
        row: dict[str, Any] = {}
        for key in keys:
            v = item.get(key)
            if key == "probability":
                ok = isinstance(v, int | float) and not isinstance(v, bool) and 0 <= v <= 1
                row[key] = float(v) if ok else None
            elif key == "blocked":
                row[key] = v is True
            else:
                row[key] = _str(v, 300)
        out.append(row)
    return out


def listed_judge_flags(data: Any) -> list[dict[str, Any]]:
    """The listed pf-judge flags of a stored ``run_results`` event, re-validated.

    Shared with the Attention Queue's ``injection`` cards (#157) via ``judge_flags_and_totals``.
    """
    rr = data if isinstance(data, dict) else {}
    flags = _listed(rr.get("judge_flags"), ("tool", "probability", "blocked"))
    for flag in flags:
        if flag["tool"] is not None and not _TOOL_NAME.fullmatch(flag["tool"]):
            flag["tool"] = None
        # The agent can rewrite its hook log, but not the fixed block band: a score at or above
        # it is never presented as "flagged, not blocked".
        p = flag["probability"]
        if p is not None and p >= INJECTION_BLOCK_THRESHOLD:
            flag["blocked"] = True
    return flags


def judge_flags_and_totals(data: Any) -> tuple[list[dict[str, Any]], int, int]:
    """``(listed flags, flags total, blocked total)`` of a stored ``run_results`` event.

    The totals are bounded by what is listed: at least the listed blocks, at most the total
    minus the listed flags that did not block. Events recorded before ``judge_blocked_total``
    (before the 2026-12-19 bands, when every judge flag was a block) take the upper bound.
    Shared by the run card and the Attention Queue's per-run ``injection`` card (#175).
    """
    rr = data if isinstance(data, dict) else {}
    flags = listed_judge_flags(rr)
    flags_total = max(_count(rr.get("judge_flags_total"), 0), len(flags))
    listed_blocked = sum(1 for f in flags if f["blocked"])
    blocked_max = flags_total - (len(flags) - listed_blocked)
    blocked_total = min(
        max(_count(rr.get("judge_blocked_total"), blocked_max), listed_blocked), blocked_max
    )
    return flags, flags_total, blocked_total


# --- Evidence pack (#181) ------------------------------------------------------------------
# The newest `evidence_pack` event (source worker, app-built after the bundle check) is joined
# as `ep` without its `contents`. Downloads read the contents and re-check each sha256.
_PWAF_OVERALL = frozenset({"PASS", "WARN", "FAIL"})
_PWAF_COUNTS = ("PASS", "FAIL", "WARN", "SKIP")
_EVIDENCE_NAME = re.compile(r"[^/\\\x00-\x1f\x7f]{1,200}")


def _evidence_files(data: dict[str, Any]) -> list[tuple[int, dict[str, Any]]]:
    """``(index, file)`` for each well-formed listed file; the index addresses ``contents``."""
    files = data.get("files")
    out: list[tuple[int, dict[str, Any]]] = []
    for i, f in enumerate(files if isinstance(files, list) else []):
        if not isinstance(f, dict) or not isinstance(f.get("name"), str):
            continue
        if not _EVIDENCE_NAME.fullmatch(f["name"]) or f["name"] in {".", ".."}:
            continue
        if f.get("kind") not in {k.value for k in EvidenceKind}:
            continue
        sha = f.get("sha256")
        if not (isinstance(sha, str) and re.fullmatch(r"[0-9a-f]{64}", sha)):
            continue
        out.append((i, f))
    return out


def _evidence(run_id: str, data: Any) -> dict[str, Any] | None:
    if not isinstance(data, dict):
        return None
    pwaf = data.get("pwaf") if isinstance(data.get("pwaf"), dict) else {}
    counts = pwaf.get("summary") if isinstance(pwaf.get("summary"), dict) else {}
    ua = data.get("user_agent") if isinstance(data.get("user_agent"), dict) else {}
    pr_url = _str(data.get("pr_url"), 300)
    base = f"/api/runs/{quote(run_id, safe='')}/evidence"
    return {
        "title": _str(data.get("title"), 120),
        "track": _str(data.get("track"), 32),
        "programme": _str(data.get("programme"), 16),
        "pr_url": pr_url if pr_url and pr_url.startswith("https://github.com/") else None,
        "pwaf": {
            "overall": pwaf.get("overall") if pwaf.get("overall") in _PWAF_OVERALL else None,
            "summary": {k: _count(counts.get(k), 0) for k in _PWAF_COUNTS},
        },
        "user_agent": {
            "found": ua.get("found") is True,
            "hits_total": _count(ua.get("hits_total"), 0),
        },
        "build_report": "found" if data.get("build_report") == "found" else "missing",
        "files": [
            {
                "name": f["name"],
                "kind": f["kind"],
                "size": _count(f.get("size"), 0),
                "url": f"{base}/{i}",
            }
            for i, f in _evidence_files(data)
        ],
        "zip_url": f"{base}.zip",
        "stored_in": _str(data.get("stored_in"), 400),
    }


def _run_results(
    *,
    state: str,
    target: str,
    worker_summary: str | None,
    pr_url: str | None,
    data: Any,
    signed_out: bool,
    run_id: str = "",
    evidence: Any = None,
) -> dict[str, Any]:
    """``worker_summary`` is ``runs.summary`` only (worker-written): agent report text never
    picks the outcome or shows as the reason."""
    summary = worker_summary if isinstance(worker_summary, str) and worker_summary else None
    rr = data if isinstance(data, dict) else {}
    denials = _listed(rr.get("hook_denials"), ("tool", "layer", "reason", "command"))
    flags, flags_total, blocked_total = judge_flags_and_totals(rr)
    stopped = state in {"failed", "needs_human"}
    failure_reason = _str(rr.get("failure_reason"), 200)
    hardening = stopped and any(
        m in (summary or "") or m == failure_reason for m in _HARDENING_MARKERS
    )
    sign_in = signed_out and target == "sandbox" and state in _NEEDS_SIGN_IN_STATES
    if sign_in:
        outcome = "sign_in_required"
    elif state in {"in_review", "done"} and pr_url:
        outcome = "pr_opened"
    elif state == "needs_human" and (summary or "").startswith("No changes:"):
        outcome = "no_changes"
    elif hardening:
        outcome = "hardening_failed"
    elif state == "queued":
        outcome = "queued"
    elif state in _IN_PROGRESS_STATES:
        outcome = "in_progress"
    else:
        outcome = state
    return {
        "outcome": outcome,
        "recorded": bool(rr),
        "result_status": _str(rr.get("result_status"), 64),
        "summary": _str(rr.get("summary"), 2000),
        "reason": summary if stopped else None,
        "failure_reason": failure_reason,
        "hook_denials": denials,
        "hook_denials_total": max(_count(rr.get("hook_denials_total"), 0), len(denials)),
        "judge_flags": flags,
        "judge_flags_total": flags_total,
        "judge_blocked_total": blocked_total,
        "sign_in_required": sign_in,
        "convenience_only": True,
        "evidence": _evidence(run_id, evidence),
    }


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
                   GREATEST(r.last_event_at, ev.newest_at),
                   rr.data,
                   r.summary,
                   ep.data
            FROM recent r
            LEFT JOIN codaf.tickets t
              ON t.factory_id = r.factory_id AND t.issue_number = r.issue_number
            LEFT JOIN LATERAL (
                SELECT MAX(e.at) AS newest_at FROM codaf.events e WHERE e.run_id = r.run_id
            ) ev ON TRUE
            LEFT JOIN LATERAL (
                SELECT e.data FROM codaf.events e
                WHERE e.run_id = r.run_id AND e.type = 'run_results' AND e.source = 'run_folder'
                ORDER BY e.event_id DESC LIMIT 1
            ) rr ON TRUE
            LEFT JOIN LATERAL (
                SELECT e.data - 'contents' AS data FROM codaf.events e
                WHERE e.run_id = r.run_id AND e.type = 'evidence_pack' AND e.source = 'worker'
                ORDER BY e.event_id DESC LIMIT 1
            ) ep ON TRUE
            ORDER BY r.started_at DESC
            """
        )
        rows = await cur.fetchall()
    signed_out = await _secure_code_signed_out(request)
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
                "results": _run_results(
                    state=str(r[6]),
                    target=str(r[4]),
                    worker_summary=r[13],
                    pr_url=r[7],
                    data=r[12],
                    signed_out=signed_out,
                    run_id=str(r[0]),
                    evidence=r[14],
                ),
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
                   GREATEST(r.last_event_at, ev.newest_at),
                   rr.data,
                   r.summary,
                   ep.data
            FROM codaf.runs r
            LEFT JOIN codaf.tickets t
              ON t.factory_id = r.factory_id AND t.issue_number = r.issue_number
            LEFT JOIN LATERAL (
                SELECT MAX(e.at) AS newest_at FROM codaf.events e WHERE e.run_id = r.run_id
            ) ev ON TRUE
            LEFT JOIN LATERAL (
                SELECT e.data FROM codaf.events e
                WHERE e.run_id = r.run_id AND e.type = 'run_results' AND e.source = 'run_folder'
                ORDER BY e.event_id DESC LIMIT 1
            ) rr ON TRUE
            LEFT JOIN LATERAL (
                SELECT e.data - 'contents' AS data FROM codaf.events e
                WHERE e.run_id = r.run_id AND e.type = 'evidence_pack' AND e.source = 'worker'
                ORDER BY e.event_id DESC LIMIT 1
            ) ep ON TRUE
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
        "results": _run_results(
            state=str(r[7]),
            target=str(r[4]),
            worker_summary=r[17],
            pr_url=r[9],
            data=r[16],
            signed_out=await _secure_code_signed_out(request),
            run_id=str(r[0]),
            evidence=r[18],
        ),
    }


async def _evidence_contents(request: Request, run_id: str) -> dict[int, tuple[str, str, bytes]]:
    """``{index: (name, media type, bytes)}`` of every verified file of the run's newest pack.

    404 when there is no worker-recorded pack or any listed file fails its sha256 check (a pack
    is served whole or not at all).
    """
    async with request_db_connection(request) as conn:
        assert conn is not None
        cur = await conn.execute(
            """
            SELECT e.data FROM codaf.events e
            WHERE e.run_id = %s AND e.type = 'evidence_pack' AND e.source = 'worker'
            ORDER BY e.event_id DESC LIMIT 1
            """,
            (run_id,),
        )
        row = await cur.fetchone()
    data = row[0] if row is not None else None
    contents = data.get("contents") if isinstance(data, dict) else None
    if not isinstance(contents, list):
        raise HTTPException(status_code=404, detail="No evidence pack for this run")
    out: dict[int, tuple[str, str, bytes]] = {}
    for i, f in _evidence_files(data):
        raw = contents[i] if i < len(contents) else None
        try:
            blob = base64.b64decode(raw, validate=True) if isinstance(raw, str) else None
        except (binascii.Error, ValueError):
            blob = None
        if blob is None or hashlib.sha256(blob).hexdigest() != f["sha256"]:
            raise HTTPException(status_code=404, detail="The evidence pack failed its check")
        out[i] = (f["name"], MEDIA_TYPES[EvidenceKind(f["kind"])], blob)
    if not out:
        raise HTTPException(status_code=404, detail="No evidence pack for this run")
    return out


def _attachment(name: str, media_type: str, body: bytes) -> Response:
    ascii_name = re.sub(r"[^A-Za-z0-9._-]+", "_", name).strip("_") or "evidence"
    return Response(
        content=body,
        media_type=media_type,
        headers={
            "Content-Disposition": (
                f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(name, safe='')}"
            ),
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "no-store",
        },
    )


@router.get("/{run_id}/evidence.zip")
async def download_evidence_pack(run_id: str, request: Request) -> Response:
    files = await _evidence_contents(request, run_id)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, _media, blob in files.values():
            zf.writestr(zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0)), blob)
    return _attachment(f"evidence-{run_id}.zip", "application/zip", buf.getvalue())


@router.get("/{run_id}/evidence/{index}")
async def download_evidence_file(run_id: str, index: int, request: Request) -> Response:
    files = await _evidence_contents(request, run_id)
    if index not in files:
        raise HTTPException(status_code=404, detail="No such evidence file")
    return _attachment(*files[index])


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
