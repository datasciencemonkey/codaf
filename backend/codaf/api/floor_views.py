"""Auto-registered read-only routes of the Floor and its approvals (#198), developer mode only.

* ``GET /api/floor`` → ``RunsView`` (``?repo=owner/name``, ``?shipped_cursor=``)
* ``GET /api/floor/runs/{run_id}`` → ``RunView``
* ``GET /api/floor/archive`` → ``ArchivedRunsView`` (the archived runs, #266; ``?cursor=``)
* ``GET /api/floor/stats`` → ``FloorStatsView`` (the status chart, #312; ``?utc_offset_minutes=``)
* ``GET /api/approvals`` → ``list[ApprovalView]`` (pending, plus the owner's recent decisions)
* ``GET /api/approvals/{approval_id}`` → ``ApprovalView`` (pending, or the owner's decision)

Split from ``codaf.api.floorplan`` in #373, so the validation app does not have these routes.
Untrusted run results are re-validated through the same helpers as ``/api/runs`` and
``/api/attention``. Values that do not exist yet are null, never invented: the Sandbox URL, the
Omni session and the trace link. Guarded like every route by ``TrustBoundaryMiddleware``.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, NamedTuple, get_args

from fastapi import APIRouter, HTTPException, Query, Request

from codaf.api.attention import (
    INJECTION_RUN_LIMIT,
    INJECTION_WINDOW,
    judge_flags_and_totals,
    proposal_issues,
)
from codaf.api.floorplan import _github_host, _iso, _owner
from codaf.api.run_archive import ARCHIVABLE_STATES
from codaf.api.run_chat import Messaging, chat_rows, chat_view, messaging_view, omni_sessions
from codaf.api.run_terminal import control_board, holds_other_runs, terminal_view
from codaf.api.runs import _run_results, _secure_code_signed_out
from codaf.api.views import (
    ApprovalCommand,
    ApprovalFlag,
    ApprovalProposal,
    ApprovalQuestion,
    ApprovalToolWrite,
    ApprovalView,
    ArchivedRunsView,
    DayDone,
    EvidencePackView,
    FloorStatsView,
    Guardrails,
    NeedsYou,
    OmniSessionLink,
    ProposedRun,
    PullRequestLink,
    RepoFloorStats,
    RepoSummary,
    RunHold,
    RunOutcome,
    RunsView,
    RunTerminalView,
    RunView,
    SandboxLink,
    UpdateSummary,
)
from codaf.auth.secure_code import secure_code_credential_provider, sign_in_for
from codaf.db.pool import request_db_connection
from codaf.db.repos import MAIN_AGENT_INTAKE_SOURCE, MAX_PENDING_PROPOSALS, FactoryConfig
from codaf.execution import approvals, omni
from codaf.execution.artifacts import safe_read_input_question
from codaf.gate.holds import GateHold, auth_runway_hold
from codaf.github.links import _trusted_repo_base, trusted_issue_url
from codaf.worker import messaging

MOUNTED_WHEN = "developer_mode"  # #373: these routes do not exist in the validation app
router = APIRouter(tags=["floorplan"])

SHIPPED_PAGE = 20
ARCHIVE_PAGE = 50
STATS_DAYS = 7  # the status chart's trend (#312)
STOPPED_LIMIT = 50
# /api/approvals also lists the owner's own decisions this recent (#220), the newest this many
DECIDED_WINDOW = "24 hours"
DECIDED_LIMIT = 50
_ACTIVE = frozenset(
    {"queued", "dispatched", "running", "publishing", "awaiting_input", "paused_auth"}
)
_SHIPPED = frozenset({"in_review", "done"})
_RETRYABLE = frozenset({"needs_human", "failed"})
_ATTEMPT_ENDED = frozenset({"hardening_failed", "failed", "lost", "timed_out", "cancelled"})
_STOPPED_NEEDS_YOU = frozenset({"needs_human", "failed"})
_NEEDS_SIGN_IN = frozenset({"dispatched", "running"})
_TRACKS = frozenset({"connected_isv", "mcpm", "built_on", "delta_sharing"})
_PR_NUMBER = re.compile(r"/pull/([0-9]{1,9})$")
_CURSOR = re.compile(r"^[0-9]{1,12}$")
# The bay number: the run's place in start order. One CTE, joined by every query that shows a
# seq (``JOIN seqs s ON s.run_id = r.run_id``), so the Floor and Approvals always agree. Deleted
# runs keep their places (#266), so no bay is renumbered by a delete.
_SEQS = (
    "seqs AS (SELECT run_id, ROW_NUMBER() OVER (ORDER BY started_at, run_id) AS seq "
    "FROM (SELECT run_id, started_at FROM codaf.runs "
    "UNION ALL SELECT run_id, started_at FROM codaf.run_deletions) placed)"
)


def _repo_url(repo: str | None, host: str) -> str | None:
    return _trusted_repo_base(repo, host)


# --- Runs ------------------------------------------------------------------------------------
# The base row of every run (runs + factory + ticket + newest Sandbox attempt), cheap enough to
# read for all of them: it picks the Floor's runs and counts the repo chips. The events-derived
# columns are read only for the runs shown.
_BASE_SQL = f"""
    WITH {_SEQS}
    SELECT r.run_id, r.state, r.target, r.harness, r.attempt, r.pr_url, r.pr_number, r.pr_state,
           r.summary, r.run_folder, r.started_at, r.ended_at, r.last_event_at,
           f.config ->> 'repo', COALESCE(r.intent, f.config ->> 'intent'), f.config ->> 'track',
           t.title, r.factory_id, r.issue_number, r.launched_by, r.archived_at,
           s.seq,
           NOT EXISTS (
               SELECT 1 FROM codaf.runs newer
               WHERE newer.factory_id = r.factory_id AND newer.issue_number = r.issue_number
                 AND newer.attempt > r.attempt
           ),
           a.sandbox_name, a.state, a.created_at, a.launched_at, a.result_at, a.ended_at,
           -- #290: a reusable Sandbox is deleted only by its owner (its record says when)
           CASE WHEN a.reusable THEN b.deleted_at ELSE a.deleted_at END,
           a.omni_host_id, a.omni_session_id, a.reusable,
           EXISTS (SELECT 1 FROM codaf.run_approval_requests q WHERE q.run_id = r.run_id),
           EXISTS (
               SELECT 1 FROM codaf.run_approval_requests q
               WHERE q.run_id = r.run_id AND q.status = 'pending'
           ),
           EXISTS (
               SELECT 1 FROM codaf.messages m
               WHERE m.run_id = r.run_id AND m.direction = 'owner_to_run'
           ),
           f.config ->> 'wall_clock_limit_minutes', r.parent_run_id, c.state
    FROM codaf.runs r
    JOIN seqs s ON s.run_id = r.run_id
    JOIN codaf.factories f ON f.factory_id = r.factory_id
    LEFT JOIN codaf.tickets t
      ON t.factory_id = r.factory_id AND t.issue_number = r.issue_number
    LEFT JOIN LATERAL (
        SELECT sandbox_id, sandbox_name, state, created_at, launched_at, result_at, ended_at,
               deleted_at, omni_host_id, omni_session_id, reusable
        FROM codaf.sandbox_attempts sa WHERE sa.run_id = r.run_id
        ORDER BY sa.created_at DESC LIMIT 1
    ) a ON TRUE
    LEFT JOIN codaf.reusable_sandboxes b ON b.sandbox_id = a.sandbox_id
    LEFT JOIN codaf.run_chats c ON c.run_id = r.run_id
"""  # noqa: S608 (the f-string only splices the constant _SEQS)
_BASE_KEYS = (
    "run_id", "state", "target", "harness", "attempt", "pr_url", "pr_number", "pr_state",
    "summary", "run_folder", "started_at", "ended_at", "last_event_at", "repo", "intent",
    "track", "title", "factory_id", "issue_number", "launched_by", "archived_at",
    "seq", "latest", "sandbox_name", "sandbox_state", "sandbox_created_at", "launched_at",
    "result_at", "sandbox_ended_at", "deleted_at", "omni_host_id", "omni_session_id",
    "reusable", "has_requests", "has_pending_requests", "answered", "wall_clock_limit_minutes",
    "parent_run_id", "chat_state",
)
# #313: the newest updates of each run shown (``RunView.updates``), newest first
UPDATES_SHOWN = 20
_UPDATES_SQL = """
    SELECT run_id, data FROM (
        SELECT e.run_id, e.data,
               ROW_NUMBER() OVER (PARTITION BY e.run_id ORDER BY e.event_id DESC) AS n
        FROM codaf.events e
        WHERE e.run_id = ANY(%s::text[]) AND e.type = 'pr_updated' AND e.source = 'worker'
    ) newest
    WHERE n <= %s
    ORDER BY run_id, n
"""
# #313: an open chat lives up to 24 h on the owner's sign-in; warn in its last hour
CHAT_SIGN_IN_WARNING_SECONDS = 3600
_LIVE_CHAT = frozenset({"open", "closing"})
_DETAIL_SQL = """
    SELECT r.run_id, ev.newest_at, COALESCE(ev.n, 0), rr.data, ep.data
    FROM codaf.runs r
    LEFT JOIN LATERAL (
        SELECT MAX(e.at) AS newest_at, COUNT(*) FILTER (WHERE e.type <> 'evidence_files') AS n
        FROM codaf.events e WHERE e.run_id = r.run_id
    ) ev ON TRUE
    LEFT JOIN LATERAL (
        SELECT e.data FROM codaf.events e
        WHERE e.run_id = r.run_id AND e.type = 'run_results' AND e.source = 'run_folder'
        ORDER BY e.event_id DESC LIMIT 1
    ) rr ON TRUE
    LEFT JOIN LATERAL (
        SELECT e.data FROM codaf.events e
        WHERE e.run_id = r.run_id AND e.type = 'evidence_pack' AND e.source = 'worker'
        ORDER BY e.event_id DESC LIMIT 1
    ) ep ON TRUE
    WHERE r.run_id = ANY(%s::text[])
"""
# #266: the attempt chain of each run shown (every run of its ticket), oldest attempt first
_CHAIN_SQL = """
    SELECT r.factory_id, r.issue_number, r.run_id, r.state, r.launched_by
    FROM codaf.runs r
    WHERE (r.factory_id, r.issue_number) IN (
        SELECT factory_id, issue_number FROM codaf.runs WHERE run_id = ANY(%s::text[])
    )
    ORDER BY r.attempt, r.run_id
"""


class _Missing(NamedTuple):
    """What the owner has not connected, read once per request."""

    sign_in: bool  # the secure-code sign-in (``_secure_code_signed_out``)
    github: bool  # #258: the worker starts no queued run until GitHub is connected
    # #278: what Gate #6 compares with a queued run's wall-clock limit; None when unreadable
    auth_ttl_seconds: int | None
    github_set_up: bool = True  # #302: a GitHub client id, so the owner can connect it


async def _missing(request: Request) -> _Missing:
    vault = getattr(request.app.state, "github_vault", None)
    status = vault.status() if vault is not None else {}
    return _Missing(
        sign_in=await _secure_code_signed_out(request),
        github=not status.get("authenticated"),
        auth_ttl_seconds=await _auth_ttl_seconds(request),
        github_set_up=bool(status.get("configured")),
    )


async def _auth_ttl_seconds(request: Request) -> int | None:
    """The sign-in's seconds left as the worker's Gate #6 reads them: the secure-code provider
    over the same broker object (``runtime`` gives the app and the worker one), so the Floor
    and the Gate agree. None without the secure-code sign-in, as ``_secure_code_signed_out``
    (there is nothing the owner could sign in to), or when it can't be read."""
    try:
        provider = secure_code_credential_provider(getattr(request.app.state, "broker", None))
        return None if provider is None else int(await provider.remaining_ttl_seconds())
    except Exception:  # no hold shown rather than a page that fails
        return None


_DEFAULT_WALL_CLOCK_MINUTES = int(FactoryConfig.model_fields["wall_clock_limit_minutes"].default)


def _wall_clock_limit_seconds(row: dict[str, Any]) -> int:
    """The run's ``FactoryConfig.wall_clock_limit_minutes`` (240 by default), in seconds."""
    try:  # a whole number, as the worker's (lax) FactoryConfig parse takes it: 120 or 120.0
        minutes = float(row["wall_clock_limit_minutes"])
        limit = int(minutes) if minutes.is_integer() else _DEFAULT_WALL_CLOCK_MINUTES
    except (TypeError, ValueError):  # unset: the config's default
        limit = _DEFAULT_WALL_CLOCK_MINUTES
    return limit * 60


def _short_runway(row: dict[str, Any], missing: _Missing) -> bool:
    """Gate #6 (auth runway) holds this queued run: the sign-in ends before the run's
    wall-clock limit would."""
    if missing.auth_ttl_seconds is None:
        return False
    return missing.auth_ttl_seconds < _wall_clock_limit_seconds(row)


def _sign_in_required(row: dict[str, Any], signed_out: bool) -> bool:
    # As /api/runs: a live Sandbox run cannot finish while the secure-code sign-in is gone
    return signed_out and row["target"] == "sandbox" and row["state"] in _NEEDS_SIGN_IN


def _needs_you_reason(row: dict[str, Any], missing: _Missing) -> str | None:
    if not row["latest"]:
        return None  # a newer attempt of the same ticket carries on
    if row["state"] == "queued":
        if missing.github:
            return "connect_github"
        # Gate #6 (auth runway) holds a queued run without a word: signed out (#272), or in the
        # sign-in's last hours, once less is left than the run's wall-clock limit (#278)
        return "sign_in" if missing.sign_in or _short_runway(row, missing) else None
    signed_out = missing.sign_in
    if row["state"] == "awaiting_input":
        if row["has_pending_requests"]:
            return "approval"  # a blocked command to decide
        if not row["has_requests"]:
            # The agent's question; once answered, the worker resumes it (no sign-in needed)
            return None if row["answered"] else "approval"
        # Every request is decided: the worker queues the next attempt, which needs the
        # secure-code sign-in (spec §6.4), so signed out the run waits on that
        return "sign_in" if signed_out else None
    if row["state"] == "paused_auth" or _sign_in_required(row, signed_out):
        return "sign_in"
    if row.get("chat_state") == "open" and (
        signed_out
        or (missing.auth_ttl_seconds is not None
            and missing.auth_ttl_seconds < CHAT_SIGN_IN_WARNING_SECONDS)
    ):
        return "sign_in"  # #313: sign in again to keep this chat open
    return "stopped" if row["state"] in _STOPPED_NEEDS_YOU else None


_HOLD_CHECKS = frozenset(get_args(RunHold.model_fields["check"].annotation))


class _WorkerHolds(NamedTuple):
    """What the worker last held queued runs on (``FactoryWorker.holds``), read once per
    request; empty without a worker (tests and rigs)."""

    holds: Mapping[str, GateHold]
    paused: bool


def _worker_holds(request: Request) -> _WorkerHolds:
    worker = getattr(request.app.state, "worker", None)
    holds = getattr(worker, "holds", None)
    return _WorkerHolds(
        holds=holds() if callable(holds) else {}, paused=getattr(worker, "paused", False) is True
    )


def _held_reason(row: dict[str, Any], missing: _Missing, worker: _WorkerHolds) -> RunHold | None:
    """#302: why the worker has not started this queued run. The install's holds come first
    and are read now, as ``needs_you`` is (so the two agree, and a hold clears the moment the
    owner connects or signs in); then the Gate's ticket checks from the worker's last pass. A
    run never waits for the owner's reusable Sandbox (#315: it gets one of its own)."""
    if row["state"] != "queued" or not row["latest"] or row["archived_at"] is not None:
        return None
    if missing.github:
        if not missing.github_set_up:
            return RunHold(
                check="connect_github",
                caption="GitHub isn't set up on this app, so this run can't start.",
            )
        return RunHold(
            check="connect_github",
            caption="Connect GitHub so this run can start: every run ends in a pull request.",
        )
    limit = _wall_clock_limit_seconds(row)
    if missing.sign_in or _short_runway(row, missing):
        hold = auth_runway_hold(0 if missing.sign_in else int(missing.auth_ttl_seconds or 0), limit)
        return RunHold(check="auth_runway", caption=hold.caption)
    if worker.paused:
        return RunHold(
            check="paused", caption="Runs are paused, so this one waits. Resume runs to start it."
        )
    held = worker.holds.get(str(row["run_id"]))
    if held is None or held.check not in _HOLD_CHECKS:  # a check this contract can't name
        return None
    if held.check == "auth_runway" and missing.auth_ttl_seconds is not None:
        return None  # the sign-in was read above, which is newer than the worker's last pass
    return RunHold.model_validate({"check": held.check, "caption": held.caption})


def _group(row: dict[str, Any], missing: _Missing) -> str:
    """The Floor section, first match wins (``RunView``'s docstring)."""
    if _needs_you_reason(row, missing) is not None:
        return "needs_you"
    if row["state"] in _ACTIVE:
        return "working"
    if row["state"] in _SHIPPED and _pr(row) is not None:
        return "shipped"
    return "stopped"


def _stage(row: dict[str, Any]) -> str:
    state = row["state"]
    if row["pr_url"]:
        return "shipped"
    if state == "publishing":
        return "publishing"
    if state in {"running", "awaiting_input"}:
        return "working"
    if state == "dispatched":
        return "sandbox"
    if state == "queued":
        return "queued"
    # A stopped run: the furthest its Sandbox attempt got
    if row["result_at"] is not None:
        return "publishing"
    if row["launched_at"] is not None:
        return "working"
    return "sandbox" if row["sandbox_name"] is not None else "queued"


def _sandbox(row: dict[str, Any]) -> SandboxLink | None:
    if row["sandbox_name"] is None:
        return None
    if row["deleted_at"] is not None:
        state = "deleted"
    elif row["sandbox_ended_at"] is not None or row["sandbox_state"] in _ATTEMPT_ENDED:
        state = "ended"
    elif row["sandbox_state"] in {"created", "prepared"}:
        state = "starting"  # created, then the root bootstrap; the agent is not launched yet
    else:
        state = "running"
    return SandboxLink(
        name=str(row["sandbox_name"]), state=state, url=None, deleted_at=_iso(row["deleted_at"]),
        reusable=bool(row["reusable"]),
    )


def _omni_session(
    row: dict[str, Any], workspace: tuple[str, str | None]
) -> OmniSessionLink | None:
    """The newest attempt's Omnigent session (#217): ids from the database, the link from the
    fixed template (``omni.session_web_url``). The session outlives its Sandbox, so an ended
    attempt keeps its link."""
    if row["omni_host_id"] is None:
        return None  # a headless attempt
    ended_at = row["sandbox_ended_at"] or row["deleted_at"]
    ended = ended_at is not None or row["sandbox_state"] in _ATTEMPT_ENDED | {"result_ready"}
    if row.get("chat_state") in _LIVE_CHAT:  # #313: the chat goes on in the same session
        ended, ended_at = False, None
    session_id = row["omni_session_id"]
    state = "ended" if ended else ("live" if session_id else "starting")
    url = omni.session_web_url(workspace[0], workspace[1], session_id)
    return OmniSessionLink(state=state, url=url, ended_at=_iso(ended_at))


def _workspace(request: Request) -> tuple[str, str | None]:
    """The run Sandboxes' workspace (the secure-code sign-in's) and its ``?o=`` id."""
    service = sign_in_for(request.app.state.broker)
    settings = getattr(request.app.state, "settings", None)
    return (service.workspace_host if service else "", getattr(settings, "workspace_id", None))


def _pr(row: dict[str, Any]) -> PullRequestLink | None:
    url = row["pr_url"]
    if not isinstance(url, str) or not url.startswith("https://"):
        return None
    number = row["pr_number"]
    if number is None:
        match = _PR_NUMBER.search(url)
        if match is None:
            return None
        number = int(match.group(1))
    # What GitHub last said (the worker asks while GitHub is connected, #220); null until then
    return PullRequestLink(url=url, number=int(number), state=row["pr_state"])


def _run_view(
    row: dict[str, Any],
    detail: tuple[Any, ...] | None,
    *,
    missing: _Missing,
    queue_position: int | None,
    approval_ids: list[str],
    github_host: str,
    owner: str,
    chain: list[tuple[str, str, str]],
    worker: _WorkerHolds,
    workspace: tuple[str, str | None] = ("", None),
    terminal: RunTerminalView | None = None,
    chat: dict[str, Any] | None = None,
    updates: list[UpdateSummary] | None = None,
    messages: Messaging | None = None,
) -> RunView:
    newest_at, event_count, results_data, evidence_data = detail or (None, 0, None, None)
    results = _run_results(
        state=str(row["state"]),
        target=str(row["target"]),
        worker_summary=row["summary"],
        pr_url=row["pr_url"],
        data=results_data,
        signed_out=missing.sign_in,
        run_id=str(row["run_id"]),
        evidence=evidence_data,
    )
    archived = row["archived_at"] is not None
    # An archived run needs nothing from the owner; it is restored, not retried (#266)
    reason = None if archived else _needs_you_reason(row, missing)
    last_event = max(
        (t for t in (row["last_event_at"], newest_at) if t is not None), default=None
    )
    return RunView(
        run_id=row["run_id"],
        seq=int(row["seq"]),
        repo=row["repo"],
        repo_url=_repo_url(row["repo"], github_host),
        intent=row["intent"] or "",
        title=row["title"],
        track=row["track"] if row["track"] in _TRACKS else None,
        agent=row["harness"],
        state=row["state"],
        stage=_stage(row),
        queue_position=queue_position,
        attempt=int(row["attempt"]),
        created_at=row["started_at"].isoformat(),
        started_at=_iso(row["sandbox_created_at"]),
        ended_at=_iso(row["ended_at"]),
        last_event_at=_iso(last_event),
        event_count=int(event_count),
        sandbox=_sandbox(row),
        omni_session=_omni_session(row, workspace),
        trace_url=None,
        pr=_pr(row),
        needs_you=(
            None
            if reason is None
            else NeedsYou(reason=reason, approval_ids=approval_ids if reason == "approval" else [])
        ),
        held_reason=_held_reason(row, missing, worker),
        outcome=RunOutcome(summary=results["summary"], reason=results["reason"]),
        guardrails=Guardrails(
            hook_denials_total=results["hook_denials_total"],
            judge_blocked_total=results["judge_blocked_total"],
            judge_flagged_total=results["judge_flags_total"] - results["judge_blocked_total"],
            hook_denials=results["hook_denials"],
            judge_flags=results["judge_flags"],
        ),
        evidence=(
            None if results["evidence"] is None else EvidencePackView(**results["evidence"])
        ),
        can_cancel=row["state"] in _ACTIVE,
        can_retry=(
            not archived and row["latest"] and row["state"] in _RETRYABLE
            and row.get("chat_state") not in _LIVE_CHAT  # #313: close the chat first
        ),
        archived_at=_iso(row["archived_at"]),
        # As the archive route: every attempt of the chain the owner's, and finished
        can_archive=not archived and all(
            state in ARCHIVABLE_STATES and launched_by == owner for _, state, launched_by in chain
        ),
        chain_run_ids=[run_id for run_id, _, _ in chain],
        parent_run_id=row["parent_run_id"],
        waiting_for_sandbox=None,  # #315: runs never wait for a shared Sandbox
        chat=chat_view(chat, messages),
        updates=updates or [],
        terminal=terminal,
    )


async def _run_approval_ids(conn: Any, run_ids: list[str]) -> dict[str, list[str]]:
    """The ``ApprovalView`` ids an awaiting run is waiting on: its pending blocked commands, or
    its question when it has none (the same split as ``/api/approvals``)."""
    cur = await conn.execute(
        """
        SELECT a.run_id, a.request_id, a.status
        FROM codaf.run_approval_requests a
        WHERE a.run_id = ANY(%s::text[])
        ORDER BY a.request_id
        """,
        (run_ids,),
    )
    ids: dict[str, list[str]] = {}
    for run_id, request_id, status in await cur.fetchall():
        pending = ids.setdefault(str(run_id), [])
        if status == "pending":
            pending.append(f"command:{int(request_id)}")
    # No request rows: the run is waiting on its question
    return {r: ids.get(r, [f"question:{r}"]) for r in run_ids}


async def _run_views(
    request: Request,
    conn: Any,
    rows: list[dict[str, Any]],
    queue: dict[str, int],
    missing: _Missing | None = None,
) -> list[RunView]:
    """``missing``: the caller's own read, so its sections and these bays agree (``floor``)."""
    ids = [str(r["run_id"]) for r in rows]
    cur = await conn.execute(_DETAIL_SQL, (ids,))
    details = {str(d[0]): tuple(d[1:]) for d in await cur.fetchall()}
    cur = await conn.execute(_CHAIN_SQL, (ids,))
    chains: dict[tuple[str, int], list[tuple[str, str, str]]] = {}
    for factory_id, issue_number, run_id, state, launched_by in await cur.fetchall():
        chains.setdefault((str(factory_id), int(issue_number)), []).append(
            (str(run_id), str(state), str(launched_by))
        )
    awaiting = [str(r["run_id"]) for r in rows if r["state"] == "awaiting_input"]
    approval_ids = await _run_approval_ids(conn, awaiting) if awaiting else {}
    if missing is None:
        missing = await _missing(request)
    host = _github_host(request)
    workspace = _workspace(request)
    worker = _worker_holds(request)
    chats = await chat_rows(conn, ids)
    updates = await _updates(conn, ids)
    # #314: Message the worker, composed as the route checks it
    targets = await messaging.load_targets(conn, ids)
    latest = await messaging.latest(conn, ids)
    # #348: Open terminal, composed as its route checks it (one sign-in read for the page)
    sessions = omni_sessions(request)
    terminal_on = bool(getattr(request.app.state.settings, "enable_run_terminal", False))
    signed_in = terminal_on and sessions is not None and await sessions.signed_in()
    shared = ({rid: await holds_other_runs(conn, t) for rid, t in targets.items()}
              if terminal_on else {})
    board = control_board(request.app)  # #350: a tab holds the run's writer lease
    return [
        _run_view(
            r,
            details.get(str(r["run_id"])),
            missing=missing,
            queue_position=queue.get(str(r["run_id"])),
            approval_ids=approval_ids.get(str(r["run_id"]), []),
            github_host=host,
            owner=_owner(request),
            chain=chains.get(
                (str(r["factory_id"]), int(r["issue_number"])),
                [(str(r["run_id"]), str(r["state"]), str(r["launched_by"]))],
            ),
            workspace=workspace,
            worker=worker,
            chat=chats.get(str(r["run_id"])),
            updates=updates.get(str(r["run_id"])),
            messages=(
                messaging_view(request, targets[str(r["run_id"])], latest.get(str(r["run_id"])),
                               signed_out=missing.sign_in)
                if str(r["run_id"]) in targets else None  # deleted since the rows were read
            ),
            terminal=(
                terminal_view(targets[str(r["run_id"])], enabled=terminal_on,
                              signed_in=signed_in,
                              holds_other_runs=shared.get(str(r["run_id"]), False),
                              controlled=board.writer(str(r["run_id"])) is not None)
                if str(r["run_id"]) in targets else None
            ),
        )
        for r in rows
    ]


async def _updates(conn: Any, run_ids: list[str]) -> dict[str, list[UpdateSummary]]:
    """#313: each run's ``pr_updated`` summaries, newest first; a malformed one is skipped."""
    cur = await conn.execute(_UPDATES_SQL, (run_ids, UPDATES_SHOWN))
    out: dict[str, list[UpdateSummary]] = {}
    for run_id, data in await cur.fetchall():
        try:
            summary = UpdateSummary.model_validate((data or {}).get("update"))
        except ValueError:
            continue
        out.setdefault(str(run_id), []).append(summary)
    return out


def _queue_positions(rows: Iterable[dict[str, Any]]) -> dict[str, int]:
    queued = sorted((r for r in rows if r["state"] == "queued"), key=lambda r: r["seq"])
    return {str(r["run_id"]): i for i, r in enumerate(queued, start=1)}


def _repo_summaries(
    rows: list[dict[str, Any]], missing: _Missing, host: str
) -> list[RepoSummary]:
    by_repo: dict[str, dict[str, Any]] = {}
    for r in rows:
        s = by_repo.setdefault(
            r["repo"], {"needs_you": 0, "working": 0, "shipped": 0, "last_event_at": None}
        )
        group = _group(r, missing)
        if group != "stopped":
            s[group] += 1
        if s["last_event_at"] is None or r["last_event_at"] > s["last_event_at"]:
            s["last_event_at"] = r["last_event_at"]
    # Chip order (spec §2.3): needs-you count, then working count, then latest activity
    ordered = sorted(
        by_repo.items(),
        key=lambda kv: (
            -kv[1]["needs_you"], -kv[1]["working"], -kv[1]["last_event_at"].timestamp()
        ),
    )
    return [
        RepoSummary(
            repo=repo,
            repo_url=_repo_url(repo, host),
            needs_you=s["needs_you"],
            working=s["working"],
            shipped=s["shipped"],
            last_event_at=_iso(s["last_event_at"]),
        )
        for repo, s in ordered
    ]


@router.get("/api/floor", response_model=RunsView)
async def floor(
    request: Request,
    repo: str | None = Query(default=None, max_length=200),
    shipped_cursor: str | None = Query(default=None, max_length=12),
) -> RunsView:
    if shipped_cursor is not None and not _CURSOR.fullmatch(shipped_cursor):
        raise HTTPException(status_code=422, detail="Invalid shipped_cursor")
    async with request_db_connection(request) as conn:
        assert conn is not None
        cur = await conn.execute(_BASE_SQL + " ORDER BY r.started_at DESC, r.run_id DESC")
        every = [dict(zip(_BASE_KEYS, row, strict=True)) for row in await cur.fetchall()]
        missing = await _missing(request)
        # #266: archived runs are on the Archive page only, out of every count here
        live = [r for r in every if r["archived_at"] is None]
        rows = [r for r in live if repo is None or r["repo"] == repo]
        groups = {str(r["run_id"]): _group(r, missing) for r in rows}
        shipped = [r for r in rows if groups[str(r["run_id"])] == "shipped"]
        if shipped_cursor is not None:
            shipped = [r for r in shipped if int(r["seq"]) < int(shipped_cursor)]
        page = shipped[:SHIPPED_PAGE]
        if shipped_cursor is None:
            stopped = [r for r in rows if groups[str(r["run_id"])] == "stopped"][:STOPPED_LIMIT]
            unfinished = [r for r in rows if groups[str(r["run_id"])] in {"needs_you", "working"}]
            picked = {str(r["run_id"]) for r in (*unfinished, *stopped, *page)}
            shown = [r for r in rows if str(r["run_id"]) in picked]
        else:
            shown = page
        views = await _run_views(request, conn, shown, _queue_positions(every), missing)
    host = _github_host(request)
    return RunsView(
        runs=views,
        repos=_repo_summaries(live, missing, host),
        shipped_total=sum(1 for g in groups.values() if g == "shipped"),
        shipped_cursor=str(page[-1]["seq"]) if len(shipped) > SHIPPED_PAGE else None,
        archived_total=len(every) - len(live),
    )


@router.get("/api/floor/archive", response_model=ArchivedRunsView)
async def archived_runs(
    request: Request, cursor: str | None = Query(default=None, max_length=12)
) -> ArchivedRunsView:
    """The Archive page (#266): archived runs by bay number, newest first."""
    if cursor is not None and not _CURSOR.fullmatch(cursor):
        raise HTTPException(status_code=422, detail="Invalid cursor")
    async with request_db_connection(request) as conn:
        assert conn is not None
        cur = await conn.execute(
            _BASE_SQL + " WHERE r.archived_at IS NOT NULL ORDER BY s.seq DESC"
        )
        every = [dict(zip(_BASE_KEYS, row, strict=True)) for row in await cur.fetchall()]
        after = [r for r in every if cursor is None or int(r["seq"]) < int(cursor)]
        page = after[:ARCHIVE_PAGE]
        views = await _run_views(request, conn, page, {})
    return ArchivedRunsView(
        runs=views,
        total=len(every),
        cursor=str(page[-1]["seq"]) if len(after) > ARCHIVE_PAGE else None,
    )


def _floor_counts(
    rows: list[dict[str, Any]], missing: _Missing, clock: timezone, days: list[date]
) -> dict[str, Any]:
    """The status chart's numbers over ``rows``: the Floor's sections now (archived runs are in
    none), and the runs that shipped on each of ``days``, archived or not, on ``clock``."""
    sections = Counter(_group(r, missing) for r in rows if r["archived_at"] is None)
    done = Counter(
        r["ended_at"].astimezone(clock).date()
        for r in rows
        # As the Shipped section. ended_at is when the PR opened (the worker's in_review step);
        # closing a chat (#312) must leave it, or the run moves to the day it closed
        if r["state"] in _SHIPPED and r["ended_at"] is not None and _pr(r) is not None
    )
    per_day = [DayDone(day=d.isoformat(), done=done[d]) for d in days]
    return {
        "in_work": sections["working"],
        "needs_you": sections["needs_you"],
        "done_today": per_day[-1].done,
        "done_per_day": per_day,
    }


@router.get("/api/floor/stats", response_model=FloorStatsView)
async def floor_stats(
    request: Request,
    utc_offset_minutes: int = Query(
        default=0,
        ge=-840,
        le=840,
        description="Minutes east of UTC: a browser's -new Date().getTimezoneOffset()",
    ),
) -> FloorStatsView:
    """The status chart (#312), from the same rows and grouping as ``GET /api/floor``."""
    async with request_db_connection(request) as conn:
        assert conn is not None
        cur = await conn.execute(_BASE_SQL)
        every = [dict(zip(_BASE_KEYS, row, strict=True)) for row in await cur.fetchall()]
        missing = await _missing(request)
    clock = timezone(timedelta(minutes=utc_offset_minutes))
    now = datetime.now(UTC)
    today = now.astimezone(clock).date()
    days = [today - timedelta(days=n) for n in range(STATS_DAYS - 1, -1, -1)]
    by_repo: dict[str, list[dict[str, Any]]] = {}
    for r in every:
        by_repo.setdefault(str(r["repo"]), []).append(r)
    repos = []
    for repo in sorted(by_repo):
        counts = _floor_counts(by_repo[repo], missing, clock, days)
        on_floor = any(r["archived_at"] is None for r in by_repo[repo])
        if on_floor or any(d.done for d in counts["done_per_day"]):
            repos.append(RepoFloorStats(repo=repo, **counts))
    return FloorStatsView(
        as_of=now.isoformat(),
        utc_offset_minutes=utc_offset_minutes,
        repos=repos,
        **_floor_counts(every, missing, clock, days),
    )


@router.get("/api/floor/runs/{run_id}", response_model=RunView)
async def floor_run(run_id: str, request: Request) -> RunView:
    async with request_db_connection(request) as conn:
        assert conn is not None
        cur = await conn.execute(_BASE_SQL + " WHERE r.run_id = %s", (run_id,))
        row = await cur.fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Run not found")
        base = dict(zip(_BASE_KEYS, row, strict=True))
        queue: dict[str, int] = {}
        if base["state"] == "queued":
            ahead = await conn.execute(
                """
                SELECT COUNT(*) FROM codaf.runs r
                WHERE r.state = 'queued' AND (r.started_at, r.run_id) <= (%s, %s)
                """,
                (base["started_at"], run_id),
            )
            position = await ahead.fetchone()
            queue = {run_id: int(position[0]) if position else 1}
        [view] = await _run_views(request, conn, [base], queue)
    return view


# --- Approvals -------------------------------------------------------------------------------
# Each kind reads its pending approvals and the owner's own decisions in one query. A decision
# is shown only to the user who made it (#220): another user's decision is not pending any
# more, and it is not listed or looked up either.


@dataclass(frozen=True, slots=True)
class _Scope:
    """Whose decisions to read besides the pending approvals, and how recent.

    ``window`` is a Postgres interval (None: any time); ``only`` narrows to one approval, the
    part of its id after the ``kind:`` prefix.
    """

    owner: str
    window: str | None
    only: str | None = None


class _Decision(NamedTuple):
    status: str
    at: Any
    # App-written: the verb alone, never agent or owner text. The browser adds the time.
    receipt: str


def _decision(stored: str, at: Any, approved: str = "Allowed") -> _Decision | None:
    """A stored approve/reject state as the view's decision; None while still pending."""
    if stored in {"pending", "queued"}:
        return None
    if stored == "rejected":
        return _Decision("denied", at, "Denied")
    return _Decision("approved", at, approved)  # approved, or (tool writes) executed


def _approval(
    approval_id: str,
    kind: str,
    created_at: Any,
    actions: list[str],
    *,
    decision: _Decision | None = None,
    run_id: str | None = None,
    seq: int | None = None,
    repo: str | None = None,
    requires_hold: bool = False,
    agent_text: str | None = None,
    **payload: Any,
) -> ApprovalView:
    fields = {"proposal": None, "command": None, "tool_write": None, "question": None,
              "flag": None, **payload}
    return ApprovalView(
        approval_id=approval_id,
        kind=kind,
        status=decision.status if decision else "pending",
        created_at=created_at.isoformat(),
        decided_at=decision.at.isoformat() if decision else None,
        run_id=run_id,
        seq=seq,
        repo=repo,
        # Nothing is left to decide once decided
        actions=[] if decision else actions,
        requires_hold=requires_hold and decision is None,
        agent_text=agent_text,
        receipt=decision.receipt if decision else None,
        **fields,
    )


def _proposed_run(config: dict[str, Any], ticket: tuple[Any, ...], host: str) -> ProposedRun:
    _factory_id, number, title, body_hash, paths, depends_on, est_usd, intent = ticket
    return ProposedRun(
        repo=str(config.get("repo") or ""),
        # A chat ticket's own ask (#221), else the factory's
        intent=str(intent or config.get("intent") or ""),
        agent=config.get("harness") or "claude",
        title=title,
        issue_number=int(number),
        body_hash=str(body_hash),
        paths=list(paths or []),
        depends_on=[int(x) for x in (depends_on or [])],
        est_usd=float(est_usd),
        # Built only from the owner-registered factory repo, never from ticket text
        issue_url=trusted_issue_url(config.get("repo"), int(number), host=host),
    )


def _newest_decided(rows: list[Any], at: int) -> list[Any]:
    """Every pending row, and only this kind's newest ``DECIDED_LIMIT`` decided ones
    (``row[at]`` is the decision time, null while pending), before any per-row work."""
    decided = sorted((r for r in rows if r[at] is not None), key=lambda r: r[at], reverse=True)
    return [*(r for r in rows if r[at] is None), *decided[:DECIDED_LIMIT]]


def _params(scope: _Scope, **extra: Any) -> dict[str, Any]:
    return {"owner": scope.owner, "window": scope.window, "only": scope.only, **extra}


# A decision row is the owner's and recent enough: `{col}` is its decision time
_RECENT = "(%(window)s::interval IS NULL OR {col} > NOW() - %(window)s::interval)"


async def _proposal_approvals(request: Request, conn: Any, scope: _Scope) -> list[ApprovalView]:
    decided_recently = _RECENT.format(col="i.resolved_at")
    cur = await conn.execute(
        f"""
        SELECT i.intake_id, i.factory_id, i.body, i.created_at, f.config, i.state, i.resolved_at,
               i.via, i.mcp_client
        FROM codaf.intake i
        LEFT JOIN codaf.factories f ON f.factory_id = i.factory_id
        WHERE i.source = %(source)s
          AND (%(only)s::bigint IS NULL OR i.intake_id = %(only)s::bigint)
          AND (i.state = 'queued'
               OR (i.state IN ('approved', 'rejected') AND i.launched_by = %(owner)s
                   AND {decided_recently}))
        ORDER BY i.state <> 'queued', i.intake_id DESC
        """,  # noqa: S608 (splices only the constant _RECENT)
        _params(scope, source=MAIN_AGENT_INTAKE_SOURCE),
    )
    fetched = _newest_decided(await cur.fetchall(), at=6)
    # dispatch_run never files more than MAX_PENDING_PROPOSALS pending ones
    pending = [r for r in fetched if r[5] == "queued"][:MAX_PENDING_PROPOSALS]
    rows = [
        (int(r[0]), str(r[1]), issues, r[3], r[4] if isinstance(r[4], dict) else {}, r[5], r[6],
         r[7], r[8])
        for r in [*pending, *(r for r in fetched if r[5] != "queued")]
        if (issues := proposal_issues(str(r[2]))) is not None
    ]
    if not rows:
        return []
    cur = await conn.execute(
        """
        SELECT factory_id, issue_number, title, body_hash, paths, depends_on, est_usd, intent
        FROM codaf.tickets
        WHERE factory_id = ANY(%s::text[]) AND issue_number = ANY(%s::int[])
        """,
        (sorted({r[1] for r in rows}), sorted({n for r in rows for n in r[2]})),
    )
    tickets = {(str(t[0]), int(t[1])): t for t in await cur.fetchall()}
    host = _github_host(request)
    out = []
    for intake_id, factory_id, issues, created_at, config, state, resolved_at, via, client in rows:
        known = [n for n in issues if (factory_id, n) in tickets]
        out.append(
            _approval(
                f"proposal:{intake_id}",
                "run_proposal",
                created_at,
                # The approve route needs every named ticket: a gone one leaves only Deny
                ["approve", "deny"] if len(known) == len(issues) else ["deny"],
                decision=_decision(state, resolved_at, approved="Approved"),
                repo=config.get("repo"),
                proposal=ApprovalProposal(
                    runs=[_proposed_run(config, tickets[(factory_id, n)], host) for n in known],
                    unknown_issues=[n for n in issues if n not in known],
                    via=via,
                    mcp_client=client,
                ),
            )
        )
    return out


async def _command_approvals(_request: Request, conn: Any, scope: _Scope) -> list[ApprovalView]:
    decided_recently = _RECENT.format(col="a.decided_at")
    cur = await conn.execute(
        f"""
        WITH {_SEQS}
        SELECT a.request_id, a.run_id, a.tool, a.command, a.reason, a.approvable,
               a.not_approvable_reason, a.created_at, s.seq, f.config ->> 'repo', a.status,
               a.decided_at
        FROM codaf.run_approval_requests a
        JOIN codaf.runs r ON r.run_id = a.run_id
        JOIN seqs s ON s.run_id = r.run_id
        LEFT JOIN codaf.factories f ON f.factory_id = r.factory_id
        WHERE (%(only)s::bigint IS NULL OR a.request_id = %(only)s::bigint)
          AND ((a.status = 'pending' AND r.state = 'awaiting_input')
               OR (a.status <> 'pending' AND a.decided_by = %(owner)s AND {decided_recently}))
        ORDER BY a.request_id
        """,  # noqa: S608
        _params(scope),
    )
    return [
        _approval(
            f"command:{int(row[0])}",
            "command",
            row[7],
            ["approve", "deny"] if row[5] else ["deny"],
            decision=_decision(row[10], row[11]),
            run_id=str(row[1]),
            seq=int(row[8]),
            repo=row[9],
            requires_hold=bool(row[5]),
            agent_text=row[4],
            command=ApprovalCommand(
                tool=str(row[2]),
                command=str(row[3]),
                # The app's own hash of the text, never one the agent supplied
                command_sha256=approvals.command_sha256(str(row[3])),
                approvable=bool(row[5]),
                not_approvable_reason=row[6],
            ),
        )
        for row in _newest_decided(await cur.fetchall(), at=11)
    ]


async def _question_approvals(request: Request, conn: Any, scope: _Scope) -> list[ApprovalView]:
    # The run stays awaiting_input after the answer, until the worker resumes it (#220)
    answered_recently = _RECENT.format(col="m.answered_at")
    cur = await conn.execute(
        f"""
        WITH {_SEQS}
        SELECT r.run_id, r.summary, r.run_folder, LEAST(r.last_event_at, m.answered_at), s.seq,
               f.config ->> 'repo', m.answered_at
        FROM codaf.runs r
        JOIN seqs s ON s.run_id = r.run_id
        LEFT JOIN codaf.factories f ON f.factory_id = r.factory_id
        LEFT JOIN LATERAL (
            SELECT COALESCE(x.answered_at, x.at) AS answered_at, x.launched_by
            FROM codaf.messages x
            WHERE x.run_id = r.run_id AND x.direction = 'owner_to_run'
        ) m ON TRUE
        WHERE (%(only)s::text IS NULL OR r.run_id = %(only)s::text)
          AND NOT EXISTS (SELECT 1 FROM codaf.run_approval_requests a WHERE a.run_id = r.run_id)
          AND ((m.answered_at IS NULL AND r.state = 'awaiting_input')
               OR (m.launched_by = %(owner)s AND {answered_recently}))
        ORDER BY r.last_event_at DESC
        """,  # noqa: S608
        _params(scope),
    )
    allowed_root = getattr(request.app.state, "runs_root", None)
    out = []
    rows = _newest_decided(await cur.fetchall(), at=6)
    for run_id, summary, run_folder, created_at, seq, repo, answered_at in rows:
        question = (
            safe_read_input_question(Path(run_folder), allowed_root=allowed_root)
            if run_folder
            else None
        )
        out.append(
            _approval(
                f"question:{run_id}",
                "question",
                created_at,
                ["answer"],
                decision=None if answered_at is None else _Decision(
                    "answered", answered_at, "Answered"
                ),
                run_id=str(run_id),
                seq=int(seq),
                repo=repo,
                question=ApprovalQuestion(text=question or summary or ""),
            )
        )
    return out


async def _tool_write_approvals(
    _request: Request, conn: Any, scope: _Scope
) -> list[ApprovalView]:
    decided_recently = _RECENT.format(col="m.approved_at")
    cur = await conn.execute(
        f"""
        SELECT m.approval_id, m.tool_name, m.args_json, m.args_sha256, m.mcp_service,
               m.created_at, f.config ->> 'repo', m.status, m.approved_at
        FROM codaf.mcp_write_approvals m
        LEFT JOIN codaf.factories f ON f.factory_id = m.factory_id
        WHERE (%(only)s::text IS NULL OR m.approval_id = %(only)s::text)
          AND (m.status = 'pending'
               OR (m.status <> 'pending' AND m.approved_by = %(owner)s AND {decided_recently}))
        ORDER BY m.created_at DESC
        """,  # noqa: S608
        _params(scope),
    )
    return [
        _approval(
            f"tool_write:{row[0]}",
            "tool_write",
            row[5],
            ["approve", "deny"] if row[4] else ["deny"],
            # `approved` is claimed and executing, `executed` done: both were allowed
            decision=_decision(row[7], row[8]),
            repo=row[6],
            tool_write=ApprovalToolWrite(
                tool_name=str(row[1]),
                arguments_preview=json.dumps(row[2] or {}, indent=2, sort_keys=True),
                arguments_sha256=str(row[3]),
                mcp_service=row[4],
            ),
        )
        for row in _newest_decided(await cur.fetchall(), at=8)
    ]


async def _flag_approvals(_request: Request, conn: Any, scope: _Scope) -> list[ApprovalView]:
    # As the Attention Queue's `injection` cards (#157/#175): one per run, from the newest
    # worker-recorded results event only, until the owner dismisses that event's flags (#220).
    # A dismissed card is listed for `window` after its dismissal, so its results may be up to
    # INJECTION_WINDOW + window old.
    dismissed_recently = _RECENT.format(col="d.dismissed_at")
    cur = await conn.execute(
        f"""
        WITH {_SEQS}
        SELECT latest.run_id, latest.at, latest.data, s.seq, f.config ->> 'repo',
               d.dismissed_at, latest.event_id
        FROM (
            SELECT DISTINCT ON (e.run_id) e.run_id, e.event_id, e.at, e.data
            FROM codaf.events e
            WHERE e.type = 'run_results' AND e.source = 'run_folder'
              AND (%(only)s::text IS NULL OR e.run_id = %(only)s::text)
              AND (%(window)s::interval IS NULL
                   OR e.at > NOW() - %(flag_window)s::interval - %(window)s::interval)
            ORDER BY e.run_id, e.event_id DESC
        ) latest
        JOIN codaf.runs r ON r.run_id = latest.run_id
        JOIN seqs s ON s.run_id = r.run_id
        LEFT JOIN codaf.factories f ON f.factory_id = r.factory_id
        LEFT JOIN codaf.judge_flag_dismissals d ON d.results_event_id = latest.event_id
        WHERE jsonb_typeof(latest.data -> 'judge_flags') = 'array'
          AND latest.data -> 'judge_flags' <> '[]'::jsonb
          AND ((d.results_event_id IS NULL AND latest.at > NOW() - %(flag_window)s::interval)
               OR (d.launched_by = %(owner)s AND {dismissed_recently}))
        ORDER BY d.results_event_id IS NOT NULL, latest.at DESC
        LIMIT %(limit)s
        """,  # noqa: S608
        _params(scope, flag_window=INJECTION_WINDOW, limit=INJECTION_RUN_LIMIT + DECIDED_LIMIT),
    )
    out = []
    pending = 0
    for run_id, at, data, seq, repo, dismissed_at, event_id in await cur.fetchall():
        flags, _total, _blocked = judge_flags_and_totals(data)
        if not flags:
            continue
        if dismissed_at is None:
            if pending == INJECTION_RUN_LIMIT:
                continue  # the pending cards' cap, as before #220
            pending += 1
        top = min(flags, key=lambda f: (not f["blocked"], -(f["probability"] or -1)))
        out.append(
            _approval(
                f"flag:{run_id}",
                "flagged_content",
                at,
                ["dismiss"],
                decision=None if dismissed_at is None else _Decision(
                    "dismissed", dismissed_at, "Dismissed"
                ),
                run_id=str(run_id),
                seq=int(seq),
                repo=repo,
                flag=ApprovalFlag(
                    source=top["tool"],
                    probability=top["probability"],
                    blocked=top["blocked"],
                    results_event_id=int(event_id),
                ),
            )
        )
    return out


_KINDS = {
    "proposal": _proposal_approvals,
    "command": _command_approvals,
    "question": _question_approvals,
    "tool_write": _tool_write_approvals,
    "flag": _flag_approvals,
}
# proposal:<intake_id>, command:<request_id>, tool_write:<approval_id>, question|flag:<run_id>
_APPROVAL_ID = re.compile(
    r"^(?:(proposal|command):([0-9]{1,18})|(tool_write|question|flag):([A-Za-z0-9_.:-]{1,128}))$"
)


@router.get("/api/approvals", response_model=list[ApprovalView])
async def list_approvals(request: Request) -> list[ApprovalView]:
    """Every pending decision, plus the owner's own decisions of the last ``DECIDED_WINDOW``
    (newest ``DECIDED_LIMIT``, with their receipts), newest first."""
    scope = _Scope(owner=_owner(request), window=DECIDED_WINDOW)
    async with request_db_connection(request) as conn:
        assert conn is not None
        items = [a for read in _KINDS.values() for a in await read(request, conn, scope)]
    decided = sorted(
        (a for a in items if a.status != "pending"), key=lambda a: str(a.decided_at), reverse=True
    )
    shown = [*(a for a in items if a.status == "pending"), *decided[:DECIDED_LIMIT]]
    return sorted(shown, key=lambda a: a.created_at, reverse=True)


@router.get("/api/approvals/{approval_id}", response_model=ApprovalView)
async def get_approval(approval_id: str, request: Request) -> ApprovalView:
    """One approval by id: pending, or decided by the owner at any time (its receipt)."""
    match = _APPROVAL_ID.fullmatch(approval_id)
    if match is None:
        raise HTTPException(status_code=404, detail="Approval not found")
    kind, key = (match.group(1), match.group(2)) if match.group(1) else match.group(3, 4)
    async with request_db_connection(request) as conn:
        assert conn is not None
        found = await _KINDS[kind](request, conn, _Scope(_owner(request), None, key))
    if not found:
        raise HTTPException(status_code=404, detail="Approval not found")
    return found[0]
