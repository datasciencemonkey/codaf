"""Auto-registered Attention Queue, Ticket Approval (TOCTOU-bound), Run Control & Worker API."""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import psycopg
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from codaf.api.runs import judge_flags_and_totals
from codaf.api.views import ProposalApprovedReply, RetryReply
from codaf.db.idempotency import (
    extract_idempotency_key,
    finalize_idempotency,
    lookup_idempotency,
    request_body_sha256,
    reserve_or_replay_idempotency,
    store_idempotency,
)
from codaf.db.pool import request_db_connection
from codaf.db.repos import (
    CHAT_ISSUE_BASE,
    MAIN_AGENT_INTAKE_SOURCE,
    MAX_PENDING_PROPOSALS,
    MAX_PROPOSAL_ISSUES,
)
from codaf.execution import approvals
from codaf.execution.artifacts import safe_read_input_question
from codaf.genie.client import GenieAuthRequiredError, GenieOneClient
from codaf.github.links import trusted_issue_url
from codaf.github.vault import DEFAULT_GITHUB_HOST
from codaf.interfaces.credentials import BrokerCredentialProvider
from codaf.worker.launch import enqueue_approved_ticket_run, wake_worker

MOUNTED_WHEN = "developer_mode"  # #373: these routes do not exist in the validation app
router = APIRouter(tags=["attention"])

# The one "worker offline" threshold: /api/attention's stale_heartbeat item and
# /api/worker/status's `online` both read it through `latest_worker_heartbeat()`
STALE_HEARTBEAT_SECONDS = 180
# Failed runs older than this, or past the cap, are history (Factories & Runs), not attention
FAILED_RUN_WINDOW = "7 days"
FAILED_RUN_LIMIT = 50
# pf-judge blocks and flags (#157): read from the worker-recorded `run_results` event only.
# One card per run (#175), so a run's forged flags take one slot of the cap, not twenty.
INJECTION_WINDOW = FAILED_RUN_WINDOW
INJECTION_RUN_LIMIT = 50
INJECTION_TOP = 3
# A card counts in the (N) title and nav badge only this long after the results were recorded
INJECTION_RECENT_WINDOW = "24 hours"
# Pending `dispatch_run` proposals listed at once (#184); dispatch_run never files more
PROPOSAL_LIMIT = MAX_PENDING_PROPOSALS
GETTING_STARTED_SUMMARY = (
    "No factories yet. Ask Genie about your data, plan a coding task, "
    "or register a factory to start shipping PRs."
)


def _humanize_age(seconds: int) -> str:
    if seconds < 2 * 3600:
        return f"{seconds // 60} min"
    if seconds < 2 * 86400:
        return f"{seconds // 3600} h"
    return f"{seconds // 86400} days"


@dataclass(frozen=True)
class WorkerHeartbeat:
    """The newest worker heartbeat, aged in whole seconds by the database clock."""

    worker_id: str
    fencing_epoch: int
    last_seen: datetime
    age_seconds: int

    @property
    def online(self) -> bool:
        return self.age_seconds <= STALE_HEARTBEAT_SECONDS


async def latest_worker_heartbeat(conn: psycopg.AsyncConnection) -> WorkerHeartbeat | None:
    """Newest `codaf.heartbeat` row, or None while no worker has ever written one."""
    cur = await conn.execute(
        """
        SELECT worker_id, fencing_epoch, at,
               EXTRACT(EPOCH FROM (NOW() - at)) AS age_seconds
        FROM codaf.heartbeat
        ORDER BY at DESC
        LIMIT 1
        """
    )
    row = await cur.fetchone()
    if row is None:
        return None
    return WorkerHeartbeat(
        worker_id=str(row[0]),
        fencing_epoch=int(row[1]),
        last_seen=row[2],
        # A row stamped ahead of the database clock reads as just seen, never a negative age
        age_seconds=max(0, int(float(row[3]))),
    )


def proposal_issues(body: str) -> list[int] | None:
    """The sorted issue numbers of a `dispatch_run` intake body, or None when it is malformed."""
    try:
        data = json.loads(body)
    except (TypeError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("action") != "launch":
        return None
    issues = data.get("issues")
    if (
        not isinstance(issues, list)
        or not 1 <= len(issues) <= MAX_PROPOSAL_ISSUES
        or any(type(i) is not int or i <= 0 for i in issues)
        or issues != sorted(set(issues))
    ):
        return None
    return list(issues)


def _github_signed_in(vault: Any) -> bool:
    status = getattr(vault, "status", None)
    if not callable(status):
        return False
    return bool(status().get("authenticated", False))


class ApproveTicketRequest(BaseModel):
    expected_body_hash: str = Field(min_length=1)
    expected_paths: list[str] | None = None
    expected_depends_on: list[int] | None = None


class ProposalTicketApproval(BaseModel):
    issue_number: int
    expected_body_hash: str = Field(min_length=1)
    expected_paths: list[str]
    expected_depends_on: list[int]


class ApproveProposalRequest(BaseModel):
    """The reviewed hash, paths and dependencies of every ticket in the proposal."""

    tickets: list[ProposalTicketApproval] = Field(min_length=1, max_length=MAX_PROPOSAL_ISSUES)


class ApproveCommandRequest(BaseModel):
    """The sha256 the browser computed over the command text it displayed (#191)."""

    expected_command_sha256: str = Field(min_length=64, max_length=64)


class RejectCommandRequest(BaseModel):
    note: str = Field(default="", max_length=approvals.MAX_NOTE_CHARS)


class DismissFlagsRequest(BaseModel):
    """The results event whose flags the card showed (``ApprovalFlag.results_event_id``)."""

    results_event_id: int


class ApproveMcpWriteRequest(BaseModel):
    expected_args_sha256: str = Field(min_length=1)
    # The service shown on the card (#184). Required: there is no default service
    expected_mcp_service: str = Field(min_length=1)


@router.get("/api/attention")
async def attention_queue(request: Request) -> dict[str, Any]:
    """Cross-project Attention Queue: runs needing the owner, approvals, failures, auth/hb.

    Also emits a single `getting_started` item while no factory exists, so a brand-new
    workstation never shows a dead-end "All clear".
    """
    items: list[dict[str, Any]] = []
    async with request_db_connection(request) as conn:
        assert conn is not None
        cur_runs = await conn.execute(
            """
            SELECT run_id, factory_id, issue_number, state, summary, pr_url, run_folder
            FROM codaf.runs
            WHERE state IN ('needs_human', 'awaiting_input', 'in_review', 'paused_auth')
              AND archived_at IS NULL  -- #266: the owner put these away
            ORDER BY last_event_at DESC
            """
        )
        run_rows = await cur_runs.fetchall()

        cur_tickets = await conn.execute(
            """
            SELECT t.factory_id, t.issue_number, t.title, t.est_usd, t.body_hash, t.paths,
                   t.depends_on, f.config->>'repo'
            FROM codaf.tickets t
            LEFT JOIN codaf.factories f ON f.factory_id = t.factory_id
            WHERE (t.approved_by IS NULL OR t.approved_body_hash IS DISTINCT FROM t.body_hash)
              -- #221: a chat ticket is approved only through its dispatch_run proposal
              AND t.issue_number <= %s
            ORDER BY t.updated_at DESC
            """,
            (CHAT_ISSUE_BASE,),
        )
        ticket_rows = await cur_tickets.fetchall()

        cur_mcp = await conn.execute(
            """
            SELECT approval_id, factory_id, tool_name, args_json, args_sha256, mcp_service
            FROM codaf.mcp_write_approvals
            WHERE status = 'pending'
            ORDER BY created_at DESC
            """
        )
        mcp_rows = await cur_mcp.fetchall()

        # `dispatch_run` proposals (#184): pending until the owner approves or dismisses them
        cur_prop = await conn.execute(
            """
            SELECT intake_id, factory_id, body, created_at
            FROM codaf.intake
            WHERE source = %s AND state = 'queued'
            ORDER BY intake_id DESC
            LIMIT %s
            """,
            (MAIN_AGENT_INTAKE_SOURCE, PROPOSAL_LIMIT),
        )
        proposals = [
            (int(r[0]), str(r[1]), issues, r[3])
            for r in await cur_prop.fetchall()
            if (issues := proposal_issues(str(r[2]))) is not None
        ]
        proposal_tickets: dict[tuple[str, int], tuple[Any, ...]] = {}
        if proposals:
            cur_pt = await conn.execute(
                """
                SELECT t.factory_id, t.issue_number, t.title, t.est_usd, t.body_hash, t.paths,
                       t.depends_on,
                       t.approved_by IS NOT NULL AND t.approved_body_hash = t.body_hash,
                       f.config->>'repo', t.intent
                FROM codaf.tickets t
                LEFT JOIN codaf.factories f ON f.factory_id = t.factory_id
                WHERE t.factory_id = ANY(%s::text[]) AND t.issue_number = ANY(%s::int[])
                """,
                (
                    sorted({p[1] for p in proposals}),
                    sorted({n for p in proposals for n in p[2]}),
                ),
            )
            proposal_tickets = {(str(r[0]), int(r[1])): r for r in await cur_pt.fetchall()}

        # #191: pf-guard denials waiting for the owner, per awaiting_input run
        awaiting = [str(r[0]) for r in run_rows if r[3] == "awaiting_input"]
        approval_rows: dict[str, list[dict[str, Any]]] = {}
        if awaiting:
            cur_appr = await conn.execute(
                """
                SELECT request_id, run_id, tool, command, reason, approvable,
                       not_approvable_reason, status, decision_note
                FROM codaf.run_approval_requests
                WHERE run_id = ANY(%s::text[])
                ORDER BY request_id
                """,
                (awaiting,),
            )
            for row in await cur_appr.fetchall():
                approval_rows.setdefault(str(row[1]), []).append(
                    {
                        "request_id": int(row[0]),
                        "tool": row[2],
                        # Agent-written text, shown verbatim as plain text
                        "command": row[3],
                        # The app's own hash of that text, never one the agent supplied
                        "command_sha256": approvals.command_sha256(str(row[3])),
                        "reason": row[4],
                        "approvable": bool(row[5]),
                        "not_approvable_reason": row[6],
                        "status": row[7],
                        "decision_note": row[8],
                    }
                )

        heartbeat = await latest_worker_heartbeat(conn)

        # The latest attempt per ticket only: a newer attempt in any state supersedes a failure
        cur_failed = await conn.execute(
            """
            SELECT r.run_id, r.factory_id, r.issue_number, r.attempt, r.summary
            FROM codaf.runs r
            WHERE r.state = 'failed'
              AND r.last_event_at > NOW() - %s::interval
              AND NOT EXISTS (
                  SELECT 1 FROM codaf.runs newer
                  WHERE newer.factory_id = r.factory_id
                    AND newer.issue_number = r.issue_number
                    AND newer.attempt > r.attempt
              )
            ORDER BY r.last_event_at DESC
            LIMIT %s
            """,
            (FAILED_RUN_WINDOW, FAILED_RUN_LIMIT),
        )
        failed_rows = await cur_failed.fetchall()

        # The newest worker-written (`run_folder`) results event of each run, newest run first.
        # Never the run folder itself: it is agent-writable (#157).
        cur_judge = await conn.execute(
            """
            SELECT latest.run_id, r.factory_id, r.issue_number, latest.data,
                   latest.at > NOW() - %s::interval AS recent
            FROM (
                SELECT DISTINCT ON (e.run_id) e.run_id, e.at, e.data
                FROM codaf.events e
                WHERE e.type = 'run_results'
                  AND e.source = 'run_folder'
                  AND e.at > NOW() - %s::interval
                ORDER BY e.run_id, e.event_id DESC
            ) latest
            JOIN codaf.runs r ON r.run_id = latest.run_id
            WHERE jsonb_typeof(latest.data -> 'judge_flags') = 'array'
              AND latest.data -> 'judge_flags' <> '[]'::jsonb
            ORDER BY latest.at DESC
            LIMIT %s
            """,
            (INJECTION_RECENT_WINDOW, INJECTION_WINDOW, INJECTION_RUN_LIMIT),
        )
        judge_rows = await cur_judge.fetchall()

        cur_fac = await conn.execute("SELECT EXISTS (SELECT 1 FROM codaf.factories)")
        fac_row = await cur_fac.fetchone()
        has_factories = bool(fac_row and fac_row[0])

    # A new attempt after the owner's decisions needs the secure-code sign-in (spec §6.4)
    signed_in = (
        await BrokerCredentialProvider(request.app.state.broker).is_available()
        if approval_rows
        else True
    )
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
                allowed_root = getattr(request.app.state, "runs_root", None)
                question = safe_read_input_question(
                    Path(run_folder),
                    allowed_root=allowed_root,
                )
            if not question:
                question = summary or ""
        item: dict[str, Any] = {
            "id": run_id,
            "kind": state,
            "run_id": run_id,
            "factory_id": factory_id,
            "issue_number": int(issue_num),
            "summary": summary or "",
            "question": question,
            "pr_url": pr_url,
        }
        if run_id in approval_rows:
            item["approvals"] = approval_rows[run_id]
            item["sign_in_required"] = not signed_in
        items.append(item)

    vault = getattr(request.app.state, "github_vault", None)
    github_host = str(getattr(vault, "host", None) or DEFAULT_GITHUB_HOST)
    for (
        factory_id,
        issue_num,
        title,
        est_usd,
        body_hash,
        paths,
        depends_on,
        factory_repo,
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
                # Built only from the owner-registered factory repo, never from ticket text
                "issue_url": trusted_issue_url(factory_repo, int(issue_num), host=github_host),
            }
        )

    for intake_id, factory_id, issues, created_at in proposals:
        tickets: list[dict[str, Any]] = []
        for n in issues:
            t = proposal_tickets.get((factory_id, n))
            if t is None:
                continue
            tickets.append(
                {
                    "issue_number": n,
                    # Agent-drafted text: the card shows it as untrusted plain text
                    "title": t[2],
                    "est_usd": float(t[3]),
                    "body_hash": t[4],
                    "paths": list(t[5] or []),
                    "depends_on": [int(x) for x in (t[6] or [])],
                    "approved": bool(t[7]),
                    "issue_url": trusted_issue_url(t[8], n, host=github_host),
                    # #221: what a chat run will do, and where (untrusted: agent-written text)
                    "repo": t[8],
                    "intent": t[9],
                }
            )
        items.append(
            {
                "id": f"proposal:{intake_id}",
                "kind": "proposed_run",
                "intake_id": intake_id,
                "factory_id": factory_id,
                "tickets": tickets,
                # A proposal naming a ticket that no longer exists can only be dismissed
                "unknown_issues": [n for n in issues if (factory_id, n) not in proposal_tickets],
                "created_at": created_at.isoformat(),
            }
        )

    for approval_id, factory_id, tool_name, args_json, args_sha256, mcp_service in mcp_rows:
        items.append(
            {
                "id": approval_id,
                "kind": "mcp_write_approval",
                "approval_id": approval_id,
                "factory_id": factory_id,
                "tool_name": tool_name,
                "args_json": dict(args_json or {}),
                "args_sha256": args_sha256,
                # None for a row queued before #184: it can only be rejected
                "mcp_service": mcp_service,
            }
        )

    for run_id, factory_id, issue_num, attempt, summary in failed_rows:
        items.append(
            {
                "id": run_id,
                "kind": "failed",
                "run_id": run_id,
                "factory_id": factory_id,
                "issue_number": int(issue_num),
                "attempt": int(attempt),
                "summary": summary or "",
            }
        )

    for run_id, factory_id, issue_num, data, recent in judge_rows:
        flags, flags_total, blocked_total = judge_flags_and_totals(data)
        if flags_total == 0:
            continue
        # Blocks first, then the higher score; within each, a fail-closed judge failure (no
        # score) comes after the scored entries
        top = sorted(
            flags,
            key=lambda f: (
                not f["blocked"],
                -(f["probability"] if f["probability"] is not None else -1),
            ),
        )[:INJECTION_TOP]
        items.append(
            {
                "id": f"injection:{run_id}",
                "kind": "injection",
                "run_id": run_id,
                "factory_id": factory_id,
                "issue_number": int(issue_num),
                "blocked_total": blocked_total,
                "flagged_total": flags_total - blocked_total,
                "top": top,
                "recent": bool(recent),
            }
        )

    if heartbeat is not None and not heartbeat.online:
        # An offline worker blocks every queued run, so it leads the queue instead of
        # sitting below the fold under the items it is silently stalling
        items.insert(
            0,
            {
                "id": f"heartbeat:{heartbeat.worker_id}",
                "kind": "stale_heartbeat",
                "worker_id": heartbeat.worker_id,
                "fencing_epoch": heartbeat.fencing_epoch,
                "age_seconds": heartbeat.age_seconds,
                "last_seen": heartbeat.last_seen.isoformat(),
                "summary": (
                    f"Factory worker heartbeat is {_humanize_age(heartbeat.age_seconds)} old"
                    " — queued runs will not start"
                ),
            },
        )

    auth_state = await request.app.state.broker.auth_state()
    if auth_state in {"EXPIRING_SOON", "PAUSED_AUTH", "UNAUTHENTICATED"}:
        items.append({"id": f"auth:{auth_state}", "kind": "auth_warning", "auth_state": auth_state})

    if not has_factories:
        items.append(
            {
                "id": "getting_started",
                "kind": "getting_started",
                "github_signed_in": _github_signed_in(vault),
                "summary": GETTING_STARTED_SUMMARY,
            }
        )

    worker = getattr(request.app.state, "worker", None)
    return {"items": items, "worker_paused": bool(getattr(worker, "paused", False))}


async def approve_and_launch_ticket(
    conn: psycopg.AsyncConnection,
    *,
    owner: str,
    factory_id: str,
    issue_number: int,
    expected_body_hash: str,
    expected_paths: list[str] | None,
    expected_depends_on: list[int] | None,
) -> dict[str, Any]:
    """Approve one ticket at the reviewed hash and queue its run for the Gate, in the caller's tx.

    The one approval path: Approve & Launch and an approved `dispatch_run` proposal both use it.
    Raises 404/409 (rolling the caller's transaction back) when the ticket is gone or changed.
    """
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
                  approved_paths, approved_depends_on, team_id
        """,
        (
            owner,
            factory_id,
            issue_number,
            expected_body_hash,
            expected_paths,
            expected_paths,
            expected_depends_on,
            expected_depends_on,
        ),
    )
    row = await cur.fetchone()
    if row is None:
        exists_cur = await conn.execute(
            "SELECT body_hash FROM codaf.tickets "
            "WHERE factory_id = %s AND issue_number = %s",
            (factory_id, issue_number),
        )
        if await exists_cur.fetchone() is None:
            raise HTTPException(status_code=404, detail="Ticket not found")
        raise HTTPException(
            status_code=409,
            detail=(
                "Ticket changed since review "
                "(expected_body_hash/paths/depends_on mismatch); "
                "re-review before approving"
            ),
        )
    await conn.execute(
        """
        INSERT INTO codaf.events (team_id, launched_by, factory_id, source, type, data)
        VALUES (%s, %s, %s, 'human', 'ticket_approved', %s::jsonb)
        """,
        (
            str(row[6]),
            owner,
            factory_id,
            json.dumps({"issue_number": int(row[1]), "body_hash": row[3]}),
        ),
    )
    # Approve & Launch: enqueue (or return the active) run in the SAME transaction, so a
    # failed launch rolls the approval back and a 409 above launches nothing.
    launch = await enqueue_approved_ticket_run(
        conn,
        factory_id=factory_id,
        issue_number=issue_number,
        launched_by=owner,
    )
    if launch.queued:
        await conn.execute(
            """
            INSERT INTO codaf.events
              (team_id, launched_by, factory_id, run_id, source, type, data)
            VALUES (%s, %s, %s, %s, 'human', 'run_launched', %s::jsonb)
            """,
            (
                str(row[6]),
                owner,
                factory_id,
                launch.run_id,
                json.dumps({"issue_number": int(row[1]), "body_hash": row[3]}),
            ),
        )
    return {
        "factory_id": row[0],
        "issue_number": int(row[1]),
        "approved_by": row[2],
        "approved_body_hash": row[3],
        "approved_paths": list(row[4] or []),
        "approved_depends_on": [int(x) for x in (row[5] or [])],
        "launch_status": launch.status,
        "run_id": launch.run_id,
        "run_state": launch.run_state,
        "already_active": launch.already_active,
    }


@router.post("/api/tickets/{factory_id}/{issue_number}/approve")
async def approve_ticket(
    factory_id: str,
    issue_number: int,
    payload: ApproveTicketRequest,
    request: Request,
) -> dict[str, Any]:
    """Owner-guarded TOCTOU-bound human ticket approval (binds body_hash, paths, depends_on)."""
    owner = str(request.scope["state"]["owner_user"])
    idem_key = extract_idempotency_key(request)
    body_sha = request_body_sha256(request)
    async with request_db_connection(request) as conn:
        assert conn is not None
        async with conn.transaction():
            if idem_key:
                reserved, cached = await reserve_or_replay_idempotency(
                    conn,
                    key=idem_key,
                    owner_user=owner,
                    method="POST",
                    path=request.url.path,
                    body_sha256=body_sha,
                )
                if not reserved and cached is not None:
                    return cached
            result = await approve_and_launch_ticket(
                conn,
                owner=owner,
                factory_id=factory_id,
                issue_number=issue_number,
                expected_body_hash=payload.expected_body_hash,
                expected_paths=payload.expected_paths,
                expected_depends_on=payload.expected_depends_on,
            )
            if idem_key:
                await finalize_idempotency(
                    conn,
                    key=idem_key,
                    status_code=200,
                    response_json=result,
                )
    wake_worker(getattr(request.app.state, "worker", None))
    return result


@router.post("/api/proposals/{intake_id}/approve", response_model=ProposalApprovedReply)
async def approve_proposal(
    intake_id: int,
    payload: ApproveProposalRequest,
    request: Request,
) -> dict[str, Any]:
    """Approve a `dispatch_run` proposal: every ticket through Approve & Launch, all or none.

    Each ticket is approved at the hash the owner reviewed and its run is only queued: the
    worker's 6-check Gate still decides whether it starts. A changed ticket, a missing one, or
    a ticket list that is not exactly the proposal's rolls everything back (409/404).
    """
    owner = str(request.scope["state"]["owner_user"])
    idem_key = extract_idempotency_key(request)
    body_sha = request_body_sha256(request)
    async with request_db_connection(request) as conn:
        assert conn is not None
        async with conn.transaction():
            if idem_key:
                reserved, cached = await reserve_or_replay_idempotency(
                    conn,
                    key=idem_key,
                    owner_user=owner,
                    method="POST",
                    path=request.url.path,
                    body_sha256=body_sha,
                )
                if not reserved and cached is not None:
                    return cached
            cur = await conn.execute(
                """
                SELECT team_id, factory_id, body, via, mcp_client FROM codaf.intake
                WHERE intake_id = %s AND source = %s AND state = 'queued'
                FOR UPDATE
                """,
                (intake_id, MAIN_AGENT_INTAKE_SOURCE),
            )
            row = await cur.fetchone()
            if row is None:
                raise HTTPException(status_code=404, detail="Pending proposal not found")
            team_id, factory_id = str(row[0]), str(row[1])
            issues = proposal_issues(str(row[2]))
            came_in = {"via": row[3], "mcp_client": row[4]}  # #346: PartyFact or its /mcp
            requested = sorted(t.issue_number for t in payload.tickets)
            if issues is None or requested != issues:
                raise HTTPException(
                    status_code=409,
                    detail="Proposal changed since review: approve exactly its tickets",
                )
            launched: list[dict[str, Any]] = []
            for t in sorted(payload.tickets, key=lambda t: t.issue_number):
                res = await approve_and_launch_ticket(
                    conn,
                    owner=owner,
                    factory_id=factory_id,
                    issue_number=t.issue_number,
                    expected_body_hash=t.expected_body_hash,
                    expected_paths=t.expected_paths,
                    expected_depends_on=t.expected_depends_on,
                )
                launched.append(
                    {
                        "issue_number": res["issue_number"],
                        "launch_status": res["launch_status"],
                        "run_id": res["run_id"],
                        "run_state": res["run_state"],
                        "already_active": res["already_active"],
                    }
                )
            # #220: the runs it queued, for the run chips under the turn that proposed it
            await conn.execute(
                """
                UPDATE codaf.intake SET state = 'approved', resolved_at = NOW(), run_ids = %s
                WHERE intake_id = %s
                """,
                ([t["run_id"] for t in launched if t["run_id"]], intake_id),
            )
            await conn.execute(
                """
                INSERT INTO codaf.events (team_id, launched_by, factory_id, source, type, data)
                VALUES (%s, %s, %s, 'human', 'run_proposal_approved', %s::jsonb)
                """,
                (
                    team_id,
                    owner,
                    factory_id,
                    json.dumps({"intake_id": intake_id, "issues": issues, **came_in}),
                ),
            )
            result = {
                "intake_id": intake_id,
                "state": "approved",
                "factory_id": factory_id,
                "tickets": launched,
            }
            if idem_key:
                await finalize_idempotency(
                    conn,
                    key=idem_key,
                    status_code=200,
                    response_json=result,
                )
    wake_worker(getattr(request.app.state, "worker", None))
    return result


@router.post("/api/proposals/{intake_id}/dismiss")
async def dismiss_proposal(intake_id: int, request: Request) -> dict[str, Any]:
    """Mark a pending `dispatch_run` proposal rejected. Tickets and runs are left untouched."""
    owner = str(request.scope["state"]["owner_user"])
    async with request_db_connection(request) as conn:
        assert conn is not None
        async with conn.transaction():
            cur = await conn.execute(
                """
                UPDATE codaf.intake SET state = 'rejected', resolved_at = NOW()
                WHERE intake_id = %s AND source = %s AND state = 'queued'
                RETURNING team_id, factory_id, via, mcp_client
                """,
                (intake_id, MAIN_AGENT_INTAKE_SOURCE),
            )
            row = await cur.fetchone()
            if row is None:
                raise HTTPException(status_code=404, detail="Pending proposal not found")
            await conn.execute(
                """
                INSERT INTO codaf.events (team_id, launched_by, factory_id, source, type, data)
                VALUES (%s, %s, %s, 'human', 'run_proposal_dismissed', %s::jsonb)
                """,
                (str(row[0]), owner, str(row[1]), json.dumps(
                    {"intake_id": intake_id, "via": row[2], "mcp_client": row[3]})),
            )
    return {"intake_id": intake_id, "state": "rejected"}


def _approval_rules(request: Request) -> dict[str, list[str]]:
    """The guard rules the Sandbox gets (the ``prepare_worker`` slot's settings)."""
    worker = getattr(request.app.state, "worker", None)
    resolver = getattr(worker, "_target_resolver", None)
    return approvals.rules_for(
        getattr(request.app.state, "prepare_worker", None),
        str(getattr(resolver, "owner_workspace_user", "") or ""),
    )


async def _locked_request(
    conn: psycopg.AsyncConnection, run_id: str, request_id: int
) -> tuple[Any, ...]:
    """The run (awaiting input) and its pending request, both locked for this decision."""
    cur = await conn.execute(
        """
        SELECT team_id, factory_id FROM codaf.runs
        WHERE run_id = %s AND state = 'awaiting_input'
        FOR UPDATE
        """,
        (run_id,),
    )
    run = await cur.fetchone()
    if run is None:
        raise HTTPException(status_code=404, detail="Run not awaiting a decision")
    cur = await conn.execute(
        """
        SELECT tool, command, command_sha256, approvable, status
        FROM codaf.run_approval_requests
        WHERE run_id = %s AND request_id = %s
        FOR UPDATE
        """,
        (run_id, request_id),
    )
    row = await cur.fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Approval request not found")
    if row[4] != "pending":
        raise HTTPException(status_code=409, detail=f"Already decided ({row[4]})")
    return (*run, *row)


@router.post("/api/runs/{run_id}/approvals/{request_id}/approve")
async def approve_blocked_command(
    run_id: str, request_id: int, payload: ApproveCommandRequest, request: Request
) -> dict[str, Any]:
    """Approve one blocked call for the run's next attempt only (spec §9.5 step 3).

    The stored hash is the app's sha256 of the stored command text. It must equal the hash the
    browser computed over the text it displayed, and the text must still pass ``assess`` with
    the install's guard rules: the self-protection set is never approvable.
    """
    owner = str(request.scope["state"]["owner_user"])
    async with request_db_connection(request) as conn:
        assert conn is not None
        async with conn.transaction():
            team_id, factory_id, tool, command, stored_sha, approvable, _ = await _locked_request(
                conn, run_id, request_id
            )
            sha = approvals.command_sha256(str(command))
            if sha != stored_sha or payload.expected_command_sha256 != sha:
                raise HTTPException(
                    status_code=409,
                    detail="The command changed since you reviewed it: refresh and re-inspect",
                )
            ok, why = approvals.assess(str(tool), str(command), _approval_rules(request))
            if not (ok and approvable):
                raise HTTPException(status_code=409, detail=why or "This call is not approvable")
            await conn.execute(
                """
                UPDATE codaf.run_approval_requests
                SET status = 'approved', decided_by = %s, decided_at = NOW()
                WHERE request_id = %s AND status = 'pending'
                """,
                (owner, request_id),
            )
            await conn.execute(
                """
                INSERT INTO codaf.events
                  (team_id, launched_by, factory_id, run_id, source, type, data)
                VALUES (%s, %s, %s, %s, 'human', 'blocked_call_approved', %s::jsonb)
                """,
                (team_id, owner, factory_id, run_id,
                 json.dumps({"request_id": request_id, "command_sha256": sha, "tool": tool})),
            )
    wake_worker(getattr(request.app.state, "worker", None))
    return {"run_id": run_id, "request_id": request_id, "status": "approved",
            "command_sha256": sha}


@router.post("/api/runs/{run_id}/approvals/{request_id}/reject")
async def reject_blocked_command(
    run_id: str, request_id: int, payload: RejectCommandRequest, request: Request
) -> dict[str, Any]:
    """Reject one blocked call; the note goes to the next attempt's prompt (spec §9.5)."""
    owner = str(request.scope["state"]["owner_user"])
    note = payload.note.strip() or None
    async with request_db_connection(request) as conn:
        assert conn is not None
        async with conn.transaction():
            team_id, factory_id, tool, _command, sha, _approvable, _ = await _locked_request(
                conn, run_id, request_id
            )
            await conn.execute(
                """
                UPDATE codaf.run_approval_requests
                SET status = 'rejected', decision_note = %s, decided_by = %s, decided_at = NOW()
                WHERE request_id = %s AND status = 'pending'
                """,
                (note, owner, request_id),
            )
            await conn.execute(
                """
                INSERT INTO codaf.events
                  (team_id, launched_by, factory_id, run_id, source, type, data)
                VALUES (%s, %s, %s, %s, 'human', 'blocked_call_rejected', %s::jsonb)
                """,
                (team_id, owner, factory_id, run_id,
                 json.dumps({"request_id": request_id, "command_sha256": sha, "tool": tool})),
            )
    wake_worker(getattr(request.app.state, "worker", None))
    return {"run_id": run_id, "request_id": request_id, "status": "rejected"}


@router.post("/api/mcp-approvals/{approval_id}/approve")
async def approve_mcp_write(
    approval_id: str,
    payload: ApproveMcpWriteRequest,
    request: Request,
) -> dict[str, Any]:
    """Execute a queued MCP write, bound to its args hash and MCP service, with fresh OBO."""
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
    idem_key = extract_idempotency_key(request)
    body_sha = request_body_sha256(request)
    if idem_key:
        async with request_db_connection(request) as conn:
            assert conn is not None
            cached = await lookup_idempotency(
                conn,
                key=idem_key,
                owner_user=owner,
                method="POST",
                path=request.url.path,
                body_sha256=body_sha,
            )
            if cached is not None:
                return cached
    try:
        res = await genie.approve_and_execute_write(
            approval_id=approval_id,
            expected_args_sha256=payload.expected_args_sha256,
            expected_mcp_service=payload.expected_mcp_service,
            approver=owner,
            fresh_obo_token=fresh_obo,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except GenieAuthRequiredError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if idem_key:
        async with request_db_connection(request) as conn:
            assert conn is not None
            await store_idempotency(
                conn,
                key=idem_key,
                owner_user=owner,
                method="POST",
                path=request.url.path,
                body_sha256=body_sha,
                status_code=200,
                response_json=res,
            )
    return res


@router.post("/api/mcp-approvals/{approval_id}/reject")
async def reject_mcp_write(approval_id: str, request: Request) -> dict[str, Any]:
    """Owner-guarded atomic rejection of a pending MCP write approval with audit event."""
    owner = str(request.scope["state"]["owner_user"])
    async with request_db_connection(request) as conn:
        assert conn is not None
        async with conn.transaction():
            cur = await conn.execute(
                """
                UPDATE codaf.mcp_write_approvals
                SET status = 'rejected', approved_by = %s, approved_at = NOW()
                WHERE approval_id = %s AND status = 'pending'
                RETURNING approval_id, status, team_id, factory_id, tool_name
                """,
                (owner, approval_id),
            )
            row = await cur.fetchone()
            if row is None:
                raise HTTPException(status_code=404, detail="Pending MCP write approval not found")
            await conn.execute(
                """
                INSERT INTO codaf.events
                  (team_id, launched_by, factory_id, source, type, data)
                VALUES (%s, %s, %s, 'human', 'mcp_write_rejected', %s::jsonb)
                """,
                (
                    str(row[2]),
                    owner,
                    str(row[3] or "global"),
                    json.dumps({"approval_id": str(row[0]), "tool_name": str(row[4])}),
                ),
            )
    return {"approval_id": row[0], "status": row[1]}


@router.post("/api/runs/{run_id}/flags/dismiss")
async def dismiss_judge_flags(
    run_id: str, payload: DismissFlagsRequest, request: Request
) -> dict[str, Any]:
    """Dismiss a run's flagged-content card (#220), so it stops waiting in Needs you.

    Bound to the results event the card showed, which must still be the run's newest
    worker-recorded one: a newer one is a 409, so flags the owner never saw are never
    dismissed. The flags stay in the run's results.
    """
    owner = str(request.scope["state"]["owner_user"])
    async with request_db_connection(request) as conn:
        assert conn is not None
        async with conn.transaction():
            cur = await conn.execute(
                """
                SELECT e.event_id, e.team_id, e.factory_id, e.data FROM codaf.events e
                WHERE e.run_id = %s AND e.type = 'run_results' AND e.source = 'run_folder'
                  AND e.at > NOW() - %s::interval
                ORDER BY e.event_id DESC
                LIMIT 1
                """,
                (run_id, INJECTION_WINDOW),
            )
            row = await cur.fetchone()
            if row is None or not judge_flags_and_totals(row[3])[0]:
                raise HTTPException(status_code=404, detail="No flagged content to dismiss")
            event_id, team_id, factory_id = int(row[0]), str(row[1]), str(row[2])
            if event_id != payload.results_event_id:
                raise HTTPException(
                    status_code=409,
                    detail="The flags changed since you reviewed them: refresh and look again",
                )
            cur = await conn.execute(
                """
                INSERT INTO codaf.judge_flag_dismissals
                  (results_event_id, run_id, team_id, launched_by, factory_id)
                VALUES (%s, %s, %s, %s, %s)
                ON CONFLICT DO NOTHING
                RETURNING results_event_id
                """,
                (event_id, run_id, team_id, owner, factory_id),
            )
            if await cur.fetchone() is None:
                raise HTTPException(status_code=409, detail="Already dismissed")
            await conn.execute(
                """
                INSERT INTO codaf.events
                  (team_id, launched_by, factory_id, run_id, source, type, data)
                VALUES (%s, %s, %s, %s, 'human', 'judge_flags_dismissed', %s::jsonb)
                """,
                (team_id, owner, factory_id, run_id,
                 json.dumps({"results_event_id": event_id})),
            )
    return {"run_id": run_id, "status": "dismissed"}


@router.post("/api/runs/{run_id}/cancel")
async def cancel_run(run_id: str, request: Request) -> dict[str, Any]:
    """Owner-guarded atomic CAS cancellation of active/non-terminal runs + target cancel."""
    owner = str(request.scope["state"]["owner_user"])
    idem_key = extract_idempotency_key(request)
    body_sha = request_body_sha256(request)
    async with request_db_connection(request) as conn:
        assert conn is not None
        async with conn.transaction():
            if idem_key:
                reserved, cached = await reserve_or_replay_idempotency(
                    conn,
                    key=idem_key,
                    owner_user=owner,
                    method="POST",
                    path=request.url.path,
                    body_sha256=body_sha,
                )
                if not reserved and cached is not None:
                    return cached
            cur = await conn.execute(
                """
                UPDATE codaf.runs
                SET state = 'cancelled', ended_at = NOW(), last_event_at = NOW()
                WHERE run_id = %s
                  AND state IN (
                      'queued', 'dispatched', 'running', 'publishing',
                      'awaiting_input', 'paused_auth'
                  )
                RETURNING run_id, state, team_id, factory_id
                """,
                (run_id,),
            )
            row = await cur.fetchone()
            if row is None:
                raise HTTPException(status_code=404, detail="Active cancellable run not found")
            await conn.execute(
                """
                INSERT INTO codaf.events
                  (team_id, launched_by, factory_id, run_id, source, type, data)
                VALUES (%s, %s, %s, %s, 'human', 'run_cancelled', '{}'::jsonb)
                """,
                (str(row[2]), owner, str(row[3]), run_id),
            )
            result = {"run_id": row[0], "state": row[1]}
            if idem_key:
                await finalize_idempotency(
                    conn,
                    key=idem_key,
                    status_code=200,
                    response_json=result,
                )
    worker = getattr(request.app.state, "worker", None)
    if worker is not None and hasattr(worker, "cancel_active_run"):
        await worker.cancel_active_run(run_id)
    return result


@router.post("/api/runs/{run_id}/retry", response_model=RetryReply)
async def retry_run(run_id: str, request: Request) -> dict[str, Any]:
    """Owner-guarded atomic single-statement CAS retry creating at most ONE attempt+1 child."""
    owner = str(request.scope["state"]["owner_user"])
    idem_key = extract_idempotency_key(request)
    body_sha = request_body_sha256(request)
    new_run_id = f"run_{uuid.uuid4().hex[:12]}"
    async with request_db_connection(request) as conn:
        assert conn is not None
        async with conn.transaction():
            if idem_key:
                reserved, cached = await reserve_or_replay_idempotency(
                    conn,
                    key=idem_key,
                    owner_user=owner,
                    method="POST",
                    path=request.url.path,
                    body_sha256=body_sha,
                )
                if not reserved and cached is not None:
                    return cached
            cur = await conn.execute(
                """
                INSERT INTO codaf.runs
                  (run_id, team_id, launched_by, factory_id, issue_number, attempt,
                   parent_run_id, target, base_sha, harness, intent, state)
                SELECT %s, team_id, %s, factory_id, issue_number, attempt + 1,
                       run_id, target, base_sha, harness, intent, 'queued'
                FROM codaf.runs
                WHERE run_id = %s AND state IN ('needs_human', 'failed') AND archived_at IS NULL
                  -- #313: not while the run's worker chat is still open on its branch
                  AND NOT EXISTS (
                      SELECT 1 FROM codaf.run_chats c
                      WHERE c.run_id = codaf.runs.run_id AND c.state IN ('open', 'closing')
                  )
                -- #266: wait for an archive in progress (it locks the chain), then re-check
                FOR UPDATE
                ON CONFLICT DO NOTHING
                RETURNING run_id, parent_run_id, attempt, team_id, factory_id
                """,
                (new_run_id, owner, run_id),
            )
            inserted = await cur.fetchone()
            if inserted is None:
                check_cur = await conn.execute(
                    """
                    SELECT r.state, r.archived_at, c.state IN ('open', 'closing')
                    FROM codaf.runs r LEFT JOIN codaf.run_chats c ON c.run_id = r.run_id
                    WHERE r.run_id = %s
                    """,
                    (run_id,),
                )
                ex = await check_cur.fetchone()
                if ex is None or str(ex[0]) not in {"needs_human", "failed"}:
                    raise HTTPException(status_code=404, detail="Retryable run not found")
                if ex[1] is not None:
                    # #266: a retry would leave its new attempt on the Floor, its chain archived
                    raise HTTPException(status_code=409, detail="Restore the run first.")
                if ex[2] is True:
                    raise HTTPException(status_code=409, detail="Close the run's chat first.")
                raise HTTPException(
                    status_code=409,
                    detail="Run already retried or an active run exists for this ticket",
                )
            await conn.execute(
                """
                INSERT INTO codaf.events
                  (team_id, launched_by, factory_id, run_id, source, type, data)
                VALUES (%s, %s, %s, %s, 'human', 'run_retried', %s::jsonb)
                """,
                (
                    str(inserted[3]),
                    owner,
                    str(inserted[4]),
                    str(inserted[0]),
                    json.dumps({"parent_run_id": run_id, "attempt": int(inserted[2])}),
                ),
            )
            result = {
                "run_id": str(inserted[0]),
                "parent_run_id": str(inserted[1]),
                "attempt": int(inserted[2]),
            }
            if idem_key:
                await finalize_idempotency(
                    conn,
                    key=idem_key,
                    status_code=200,
                    response_json=result,
                )
    worker = getattr(request.app.state, "worker", None)
    if worker is not None and hasattr(worker, "wake"):
        worker.wake()
    return result


@router.get("/api/worker/status")
async def worker_status(request: Request) -> dict[str, Any]:
    """Pause state plus heartbeat liveness, judged exactly like the stale_heartbeat item.

    `online` is None (unknown, not offline) while no worker has ever written a heartbeat, so a
    fresh install never raises a false "offline" alarm.
    """
    worker = getattr(request.app.state, "worker", None)
    heartbeat: WorkerHeartbeat | None = None
    async with request_db_connection(request, required=False) as conn:
        if conn is not None:
            heartbeat = await latest_worker_heartbeat(conn)
    return {
        "paused": bool(getattr(worker, "paused", False)),
        "is_leader": bool(getattr(worker, "is_leader", False)),
        "epoch": getattr(worker, "epoch", None),
        "heartbeat_age_seconds": heartbeat.age_seconds if heartbeat else None,
        "online": heartbeat.online if heartbeat else None,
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
    wake_worker(worker)  # #302: the queued runs the pause held start now
    return {"paused": False}
