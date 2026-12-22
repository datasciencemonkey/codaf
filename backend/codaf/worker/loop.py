"""Single-writer fenced FactoryWorker joined on singleton codaf.leader.epoch (#55, #65, #139).

#139 (PartyFact issue 5): the ``target_resolver`` slot is the SDK ``SandboxDispatcher``. The
worker records every Sandbox it creates in ``codaf.sandbox_attempts`` (fenced), fails a launch
cleanly when the secure-code sign-in or the ``prepare_worker`` slot is missing, fails an attempt
whose hardening failed, treats everything read back from the run folder as hostile, and every
``REAPER_INTERVAL_SECONDS`` asks the dispatcher to reap Sandboxes that it recorded and no live
run uses. Every ``PR_CHECK_INTERVAL_SECONDS`` it asks GitHub, through the publisher (the
vault's in-memory token), whether the PRs its runs opened were merged or closed (#220).

#290: when the owner's setting reuses a Sandbox, the worker creates and hardens it
(``prepare_reusable_sandboxes``), sends the owner's runs to it (a stopped one is started and
hardened again by the next run), and never deletes it: the reaper leaves out every reusable
Sandbox, and every other path only ends the attempt (``SandboxTarget.cleanup``).

#315, "Prefer same Sandbox when available": runs share it, each as its own worker, while it is
available (``codaf.worker.boxes``), and otherwise get a Sandbox of their own; a run never waits.

#313: an omni run whose first task ended cleanly keeps its worker's chat open after the first
publish (``codaf.worker.chats.ChatKeeper``): its Sandbox is not deleted, the reaper and restart
recovery leave it, each later reply's changes are pushed to the same PR, and it closes on the
owner's Close, an archive, its 24 h cap, a stopped Sandbox or a worker that died. Open chats count
toward Gate #5's daily spend but not toward concurrency, and a new run whose paths overlap one
starts with a warning rather than waiting. Open chats in a shared Sandbox count toward its
active runs (#315).
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import logging
import re
import shutil
import tempfile
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from codaf.db.leader import WORKER_ADVISORY_LOCK_KEY, fenced_tx
from codaf.db.pool import DbTarget, acquire_connection
from codaf.db.repos import FactoryConfig, FactoryRepo, IntakeRepo, is_chat_issue
from codaf.evidence.runner import EvidenceSpec, build_evidence_in_subprocess
from codaf.evidence.templates import TEMPLATES
from codaf.evidence.tree import EvidenceTreeError
from codaf.execution import approvals, reusable
from codaf.execution.artifacts import safe_read_run_report
from codaf.execution.base import ExecutionTarget, TargetHandle
from codaf.execution.compiler import RunBundleCompiler
from codaf.execution.run_results import summarize_run_folder
from codaf.execution.sandbox import (
    REAPER_INTERVAL_SECONDS,
    SANDBOX_MAX_AGE_SECONDS,
    AttemptState,
    SandboxAttemptRecord,
)
from codaf.gate.evaluator import GateContext, GateEvaluator, TicketGateInput, paths_overlap
from codaf.gate.holds import GateHold, base_commit_hold, gate_hold
from codaf.github.errors import GitHubAPIError, GitHubRateLimitError
from codaf.interfaces.sandbox import SandboxState
from codaf.interfaces.worker import HardeningFailedError, WorkerHardeningUnavailableError
from codaf.memory.preferences import PreferenceStore
from codaf.protocols import CredentialBroker, LeaderLease
from codaf.publisher.github_publisher import GitHubPublisher
from codaf.skills.partner import Track
from codaf.worker import chats
from codaf.worker.boxes import LOCK_WAIT_SECONDS, SharedBoxes
from codaf.worker.chats import ChatKeeper, blocked_total, update_view, worker_summary
from codaf.worker.messaging import MessageWatcher

NO_CHANGES_SUMMARY = (
    "No changes: the run finished without committing anything, so there is nothing to publish."
)
# #267: a run a previous worker left in flight (a redeploy, a crash, a lost lease)
INTERRUPTED_SUMMARY = (
    "The worker restarted (an app restart or a lost lease) while this run was in flight, so "
    "its Sandbox attempt was stopped. If it was opening a pull request, check GitHub first; "
    "otherwise try again to start a new attempt."
)
# The states only an in-memory execution moves on; every other state needs no poller
_IN_FLIGHT_STATES = ("dispatched", "running", "publishing")

DEFAULT_STALL_WINDOW_SECONDS = 3600
DEFAULT_RUN_RETENTION_DAYS = 14
# #220: how often open PRs are checked, and how many per pass (oldest checked first)
PR_CHECK_INTERVAL_SECONDS = 300.0
PR_CHECK_BATCH = 20
PR_CHECK_TIMEOUT_SECONDS = 10.0  # one slow GitHub answer ends the pass, not the worker tick
# An evidence pack's background task is named after its run (busy_run_ids reads it back)
EVIDENCE_TASK_PREFIX = "codaf-evidence-"
_REPO_SLUG = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")

TargetResolver = Callable[[str, dict[str, Any]], ExecutionTarget | None]
OriginRepoResolver = Callable[[str, dict[str, Any]], Path | None]

logger = logging.getLogger(__name__)
# #205: the summary a queued run naming the removed in_app target fails with.
IN_APP_REMOVED_SUMMARY = (
    "Not launched: this run names the in_app target, which was removed. Every run goes to a "
    "Sandbox now. Re-save the factory with execution_target 'sandbox', then relaunch the ticket."
)
_COMMIT_SHA_RE = re.compile(r"^[0-9a-f]{40}$")

# #181: the pack summary and its contents in one fenced statement. `evidence_files` points at
# its pack and is never read by lists or the event tails.
_INSERT_EVIDENCE_SQL = """
WITH pack AS (
  INSERT INTO codaf.events (team_id, launched_by, factory_id, run_id, source, type, data)
  SELECT %s, %s, %s, %s, 'worker', 'evidence_pack', %s::jsonb
  FROM codaf.leader l
  WHERE l.id = 1 AND l.epoch = %s
  RETURNING event_id, team_id, launched_by, factory_id, run_id
)
INSERT INTO codaf.events (team_id, launched_by, factory_id, run_id, source, type, data)
SELECT team_id, launched_by, factory_id, run_id, 'worker', 'evidence_files',
       jsonb_build_object('pack_event_id', event_id::text, 'contents', %s::jsonb)
FROM pack
"""
_INSERT_EVIDENCE_FAILED_SQL = """
INSERT INTO codaf.events (team_id, launched_by, factory_id, run_id, source, type, data)
SELECT %s, %s, %s, %s, 'worker', 'evidence_pack', %s::jsonb
FROM codaf.leader l
WHERE l.id = 1 AND l.epoch = %s
"""

# One row per attempt (#290: a reusable Sandbox hosts many; a run Sandbox still hosts one)
_UPSERT_ATTEMPT_SQL = """
INSERT INTO codaf.sandbox_attempts
  (sandbox_id, sandbox_name, run_id, attempt_id, team_id, launched_by, factory_id,
   created_with, state, failure_reason, created_at, prepared_at, launched_at, result_at,
   ended_at, deleted_at, omni_host_id, omni_session_id, reusable, updated_at)
SELECT %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, NOW()
FROM codaf.leader l
WHERE l.id = 1 AND l.epoch = %s
ON CONFLICT (sandbox_id, attempt_id) DO UPDATE
SET state = EXCLUDED.state,
    -- #217: an attempt's Omnigent ids are set once; the first value stands
    omni_host_id = COALESCE(codaf.sandbox_attempts.omni_host_id, EXCLUDED.omni_host_id),
    omni_session_id = COALESCE(codaf.sandbox_attempts.omni_session_id, EXCLUDED.omni_session_id),
    failure_reason = COALESCE(EXCLUDED.failure_reason, codaf.sandbox_attempts.failure_reason),
    prepared_at = COALESCE(EXCLUDED.prepared_at, codaf.sandbox_attempts.prepared_at),
    launched_at = COALESCE(EXCLUDED.launched_at, codaf.sandbox_attempts.launched_at),
    result_at = COALESCE(EXCLUDED.result_at, codaf.sandbox_attempts.result_at),
    ended_at = COALESCE(EXCLUDED.ended_at, codaf.sandbox_attempts.ended_at),
    deleted_at = COALESCE(EXCLUDED.deleted_at, codaf.sandbox_attempts.deleted_at),
    updated_at = NOW()
"""


_INSERT_APPROVAL_REQUEST_SQL = """
INSERT INTO codaf.run_approval_requests
  (run_id, team_id, launched_by, factory_id, tool, command, command_sha256, reason, approvable,
   not_approvable_reason)
SELECT %s, %s, %s, %s, %s, %s, %s, %s, %s, %s
FROM codaf.leader l
WHERE l.id = 1 AND l.epoch = %s
ON CONFLICT (run_id, command_sha256) DO NOTHING
"""


class _ResumeConflictError(RuntimeError):
    """The child attempt's number is taken; the resume transaction rolls back."""


@dataclass(slots=True)
class _ActiveExecution:
    run_id: str
    team_id: str
    launched_by: str
    factory_id: str
    issue_number: int
    branch: str
    base_sha: str
    repo: str
    base_branch: str
    title: str
    ticket_paths: list[str]
    factory_allowed_paths: list[str]
    run_folder: Path
    target: ExecutionTarget
    handle: TargetHandle
    task: asyncio.Task[Any]
    # Evidence pack (#181): the factory's track and the PIRR name parts.
    track: Track | None = None
    partner_name: str | None = None
    tps_ticket: str | None = None


class FactoryWorker:
    """Deterministic always-on worker fenced by codaf.leader and LeaderLease.

    Drives the complete fenced delivery pipeline:
      claim intake -> Gate (6 checks) -> compile bundle -> target create/start ->
      poll & download_artifacts -> BundleChecker + GitHubPublisher -> in_review / needs_human.
    """

    def __init__(
        self,
        *,
        conn: DbTarget,
        lease: LeaderLease,
        broker: CredentialBroker,
        worker_id: str = "codaf-worker-1",
        stall_window_seconds: int = DEFAULT_STALL_WINDOW_SECONDS,
        runs_root: Path | None = None,
        gate: GateEvaluator | None = None,
        compiler: RunBundleCompiler | None = None,
        target_resolver: TargetResolver | None = None,
        publisher: GitHubPublisher | None = None,
        origin_repo_resolver: OriginRepoResolver | None = None,
        reap_interval_seconds: float = REAPER_INTERVAL_SECONDS,
        monotonic: Callable[[], float] = time.monotonic,
        pr_check_interval_seconds: float = PR_CHECK_INTERVAL_SECONDS,
    ) -> None:
        self._conn = conn
        self._lease = lease
        self.broker = broker
        self.worker_id = worker_id
        self.stall_window_seconds = stall_window_seconds
        self.runs_root = runs_root
        self._gate = gate or GateEvaluator()
        self._compiler = compiler or RunBundleCompiler()
        self._target_resolver = target_resolver
        self._publisher = publisher
        self._origin_repo_resolver = origin_repo_resolver
        self.paused = False
        self._epoch = 0
        self.degraded_reason: str | None = None
        self.wake_event = asyncio.Event()
        self._active: dict[str, _ActiveExecution] = {}
        self._reap_interval = reap_interval_seconds
        self._monotonic = monotonic
        self._last_reap: float | None = None
        self._pr_check_interval = pr_check_interval_seconds
        self._last_pr_check: float | None = None
        # Evidence packs build in the background (#181) so a slow repo never holds up reconcile.
        self._evidence_tasks: set[asyncio.Task[None]] = set()
        # #267: start_leader's recovery of the runs a previous worker left has not succeeded yet
        self._interrupted_pending = False
        # The queued run dispatch_queued_runs is moving to a Sandbox, until it is in _active
        self._dispatching: str | None = None
        # Runs cancel_active_run took out of _active and is still tearing down
        self._cancelling: set[str] = set()
        # #290: reusable Sandboxes being created and hardened, by id; and the reusable Sandbox
        # of each run cancel_active_run is still ending (its reset must not hit the next run)
        self._box_tasks: dict[str, asyncio.Task[None]] = {}
        self._cancelling_boxes: dict[str, str] = {}
        # #302: why the last dispatch pass left each queued run queued (RunView.held_reason)
        self._holds: dict[str, GateHold] = {}
        # #313: the open worker chats (their state is in codaf.run_chats)
        self._chats = ChatKeeper(self)
        # #314: Message the worker (Omni's reach, delivered, the latest reply)
        self._messages = MessageWatcher(self)
        # #315: who is in each shared Sandbox, and the lock for joining and resetting it
        self._boxes = SharedBoxes(self)

    def wake(self) -> None:
        """Immediately wake the worker loop after intake, approval, or input events."""
        self.wake_event.set()

    async def cancel_active_run(self, run_id: str) -> bool:
        """Cancel an in-flight execution target and task if active on this worker (#61)."""
        active = self._active.pop(run_id, None)
        if active is None:
            return False
        self._cancelling.add(run_id)  # still busy (#266) until the attempt's last write
        sandbox_id = getattr(active.handle, "sandbox_id", None)
        if sandbox_id and getattr(active.target, "reusable_box", None) is not None:
            self._cancelling_boxes[run_id] = sandbox_id
        try:
            active.task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await active.task
            with contextlib.suppress(Exception):
                await active.target.cancel(active.handle)
            await self._record_attempt(active.target, active=active)
        finally:
            self._cancelling.discard(run_id)
            self._cancelling_boxes.pop(run_id, None)
        return True

    def holds(self) -> dict[str, GateHold]:
        """#302: why the last dispatch pass left each queued run queued, by run id (the Floor's
        ``RunView.held_reason``). A run it started, or did not reach, has none, and a worker
        that is not the leader holds nothing."""
        return dict(self._holds) if self.is_leader else {}

    def busy_run_ids(self) -> frozenset[str]:
        """Runs this worker may still write to (#266): being dispatched, executing, being
        cancelled, or building an evidence pack. Deleting a run waits until it is none of these."""
        building = {
            t.get_name().removeprefix(EVIDENCE_TASK_PREFIX)
            for t in self._evidence_tasks
            if not t.done()
        }
        dispatching = {self._dispatching} if self._dispatching else set()
        closing = self._chats.busy_run_ids()  # #313: a chat being closed
        messages = self._messages.busy_run_ids()  # #314: a run's messages being read
        return frozenset(
            {*self._active, *self._cancelling, *building, *dispatching, *closing, *messages}
        )

    @property
    def fencing_epoch(self) -> int:
        return self._epoch

    @property
    def epoch(self) -> int:
        return self._epoch

    @property
    def is_leader(self) -> bool:
        return self._epoch > 0

    async def start_leader(self, lock_key: int = WORKER_ADVISORY_LOCK_KEY) -> int:
        self._epoch = await self._lease.acquire(lock_key, holder=self.worker_id)
        self._interrupted_pending = True
        try:
            failed = await self._fail_interrupted_runs()
        except Exception:  # tick() tries again before it dispatches anything
            logger.exception("Could not fail the runs a restart interrupted; retrying next tick")
        else:
            await self._end_interrupted_in_reused(failed)
        return self._epoch

    async def _end_interrupted_in_reused(self, run_ids: list[str]) -> None:
        """#290: a crash left these runs' processes running in a reusable Sandbox (the reaper
        never deletes one): end them now, best effort, rather than at the next run in it. #315:
        open chats outlive a restart, so where one is still in it only these runs end."""
        client = getattr(self._target_resolver, "client", None)
        if not run_ids or client is None:
            return
        try:
            async with acquire_connection(self._conn) as db:
                cur = await db.execute(
                    "SELECT DISTINCT sandbox_id, run_id, omni_host_id FROM codaf.sandbox_attempts "
                    "WHERE reusable AND run_id = ANY(%s::text[])",
                    (run_ids,),
                )
                rows = [(str(r[0]), str(r[1]), r[2]) for r in await cur.fetchall()]
            for sandbox_id in dict.fromkeys(sid for sid, _, _ in rows):
                info = await client.get(sandbox_id)
                if info is None or info.state is not SandboxState.RUNNING:  # never start one
                    continue
                cut_off = [(run, host) for sid, run, host in rows if sid == sandbox_id]
                async with self._boxes.lock(sandbox_id):
                    others = await self._boxes.active(
                        sandbox_id, exclude=frozenset(run for run, _ in cut_off)
                    )
                    argvs = (
                        [reusable.run_end_argv(run, host) for run, host in cut_off] if others
                        else [reusable.reused_reset_argv("end")]
                    )
                    for argv in argvs:
                        await client.exec(sandbox_id, argv, timeout_seconds=30)
        except Exception as exc:  # noqa: BLE001 - the next run's prepare ends them too
            logger.warning("Could not end interrupted runs in reusable Sandboxes (%s)",
                           type(exc).__name__)

    async def _fail_interrupted_runs(self) -> list[str]:
        """#267: fail (fenced) every run a previous worker left in flight, and its attempts.

        A new leader has nothing in memory (``stop()`` clears ``_active``), and only an in-memory
        execution polls, reconciles or publishes a run, so a run still ``dispatched``,
        ``running`` or ``publishing`` here has no process left to finish it. The old
        worker's ``stop()`` deleted its Sandbox (a redeploy); after a crash the reaper collects
        it once the run is terminal. Without this the run read Working until the stall window.
        """
        async with acquire_connection(self._conn) as db, fenced_tx(
            db, expected_epoch=self._epoch
        ) as tx:
            cur = await tx.execute(
                """
                UPDATE codaf.runs r
                SET state = 'failed',
                    fencing_epoch = %s,
                    summary = %s,
                    ended_at = NOW(),
                    last_event_at = NOW()
                WHERE r.state = ANY(%s::text[])
                RETURNING r.run_id
                """,
                (self._epoch, INTERRUPTED_SUMMARY, list(_IN_FLIGHT_STATES)),
            )
            failed = [str(row[0]) for row in await cur.fetchall()]
            if failed:
                await tx.execute(
                    """
                    UPDATE codaf.sandbox_attempts a
                    SET state = 'lost',
                        failure_reason = 'app_restarted',
                        ended_at = COALESCE(a.ended_at, NOW()),
                        updated_at = NOW()
                    WHERE a.run_id = ANY(%s::text[])
                      AND a.state IN ('created', 'prepared', 'launched')
                    """,
                    (failed,),
                )
                logger.warning("Failed %d run(s) a restart interrupted: %s", len(failed), failed)
        self._interrupted_pending = False
        return failed

    async def stop(self) -> None:
        await self._chats.stop()  # #313: open chats keep running; the next leader re-attaches
        await self._messages.stop()
        for task in [*self._evidence_tasks, *self._box_tasks.values()]:
            task.cancel()
        if self._box_tasks:
            await asyncio.gather(*self._box_tasks.values(), return_exceptions=True)
        if self._evidence_tasks:
            await asyncio.gather(*self._evidence_tasks, return_exceptions=True)
        for active in list(self._active.values()):
            active.task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await active.task
            with contextlib.suppress(Exception):
                await active.target.cleanup(active.handle)
            await self._record_attempt(active.target, active=active)
        self._active.clear()
        self._epoch = 0
        await self._lease.release()

    async def _require_live_lease(self) -> bool:
        if self._epoch <= 0:
            return False
        return await self._lease.is_alive()

    async def write_heartbeat(self) -> None:
        if not await self._require_live_lease():
            return
        auth_state = await self.broker.auth_state()
        ttl = await self.broker.remaining_ttl_seconds()
        expires_at = datetime.now(UTC) + timedelta(seconds=ttl) if ttl > 0 else None
        async with acquire_connection(self._conn) as db:
            await db.execute(
                """
                INSERT INTO codaf.heartbeat
                  (worker_id, fencing_epoch, at, signin_expires_at, auth_state)
                VALUES (%s, %s, NOW(), %s, %s)
                ON CONFLICT (worker_id) DO UPDATE
                SET fencing_epoch = EXCLUDED.fencing_epoch,
                    at = NOW(),
                    signin_expires_at = EXCLUDED.signin_expires_at,
                    auth_state = EXCLUDED.auth_state
                """,
                (self.worker_id, self._epoch, expires_at, auth_state),
            )

    async def claim_intake_items(self, limit: int = 5) -> list[int]:
        """Claim queued codaf.intake rows under fenced_tx so intake never stalls."""
        if not await self._require_live_lease():
            return []
        claimed_ids: list[int] = []
        for _ in range(limit):
            async with acquire_connection(self._conn) as db:
                async with fenced_tx(db, expected_epoch=self._epoch) as tx:
                    item = await IntakeRepo(tx).claim_next()
                    if item is None:
                        break
                    await tx.execute(
                        "UPDATE codaf.intake SET state = 'triaged' WHERE intake_id = %s",
                        (item["intake_id"],),
                    )
                    claimed_ids.append(int(item["intake_id"]))
        return claimed_ids

    async def resume_answered_runs(self) -> list[str]:
        """Queue attempt+1 for awaiting_input runs that received an owner_to_run reply."""
        if not await self._require_live_lease():
            return []
        resumed: list[str] = []
        async with acquire_connection(self._conn) as db:
            cur = await db.execute(
                """
                SELECT r.run_id, r.team_id, r.launched_by, r.factory_id, r.issue_number,
                       r.attempt, r.target, r.base_sha, r.harness
                FROM codaf.runs r
                WHERE r.state = 'awaiting_input'
                  AND EXISTS (
                      SELECT 1 FROM codaf.messages m
                      WHERE m.run_id = r.run_id
                        AND m.direction = 'owner_to_run'
                  )
                  AND NOT EXISTS (
                      SELECT 1 FROM codaf.runs child
                      WHERE child.parent_run_id = r.run_id
                  )
                  AND NOT EXISTS (
                      SELECT 1 FROM codaf.run_approval_requests a WHERE a.run_id = r.run_id
                  )
                """
            )
            rows = await cur.fetchall()
            for r in rows:
                new_id = f"run_{uuid.uuid4().hex[:12]}"
                async with fenced_tx(db, expected_epoch=self._epoch) as tx:
                    upd = await tx.execute(
                        """
                        UPDATE codaf.runs
                        SET state = 'done', ended_at = NOW(), last_event_at = NOW()
                        WHERE run_id = %s AND state = 'awaiting_input'
                        RETURNING run_id
                        """,
                        (r[0],),
                    )
                    if await upd.fetchone() is None:
                        continue
                    await tx.execute(
                        """
                        INSERT INTO codaf.runs
                          (run_id, team_id, launched_by, factory_id, issue_number, attempt,
                           parent_run_id, target, base_sha, harness, state, fencing_epoch,
                           intent)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'queued', %s,
                                (SELECT intent FROM codaf.runs WHERE run_id = %s))
                        ON CONFLICT (factory_id, issue_number, attempt) DO NOTHING
                        """,
                        (
                            new_id,
                            r[1],
                            r[2],
                            r[3],
                            int(r[4]),
                            int(r[5]) + 1,
                            r[0],
                            r[6],
                            r[7],
                            r[8],
                            self._epoch,
                            r[0],
                        ),
                    )
                resumed.append(new_id)
        return resumed

    async def _new_attempts_allowed(self) -> bool:
        """Spec §6.4: a new attempt needs the secure-code credential, now. Signed out (an
        OBO-started run, or the 24 h session ended) the run waits in awaiting_input."""
        creds = getattr(self._target_resolver, "credentials", None)
        policy = getattr(creds, "policy", None)
        if creds is None or not getattr(policy, "new_attempts_allowed", False):
            return False
        return bool(await creds.is_available())

    async def resume_decided_runs(self) -> list[str]:
        """Queue attempt+1 for awaiting_input runs whose every approval request is decided
        (spec §9.5). The decisions reach exactly that child: ``consumed_by_run_id``."""
        if not await self._require_live_lease():
            return []
        async with acquire_connection(self._conn) as db:
            cur = await db.execute(
                """
                SELECT r.run_id, r.team_id, r.launched_by, r.factory_id, r.issue_number,
                       r.attempt, r.target, r.base_sha, r.harness
                FROM codaf.runs r
                WHERE r.state = 'awaiting_input'
                  AND EXISTS (
                      SELECT 1 FROM codaf.run_approval_requests a WHERE a.run_id = r.run_id
                  )
                  AND NOT EXISTS (
                      SELECT 1 FROM codaf.run_approval_requests a
                      WHERE a.run_id = r.run_id AND a.status = 'pending'
                  )
                  AND NOT EXISTS (
                      SELECT 1 FROM codaf.runs child WHERE child.parent_run_id = r.run_id
                  )
                ORDER BY r.last_event_at
                LIMIT 10
                """
            )
            rows = await cur.fetchall()
        if not rows or not await self._new_attempts_allowed():
            return []
        resumed: list[str] = []
        async with acquire_connection(self._conn) as db:
            for r in rows:
                new_id = f"run_{uuid.uuid4().hex[:12]}"
                next_attempt = int(r[5]) + 1
                try:
                    done = await self._resume_one(db, r, new_id, next_attempt)
                except _ResumeConflictError:
                    logger.warning(
                        "Attempt %d of %s already exists; not resumed", next_attempt, r[0]
                    )
                    continue
                if done:
                    resumed.append(new_id)
        return resumed

    async def _resume_one(self, db: Any, r: Any, new_id: str, next_attempt: int) -> bool:
        """One fenced transaction: parent → cancelled, child queued, decisions bound to it."""
        async with fenced_tx(db, expected_epoch=self._epoch) as tx:
            upd = await tx.execute(
                """
                UPDATE codaf.runs
                SET state = 'cancelled', ended_at = NOW(), last_event_at = NOW(),
                    fencing_epoch = %s, summary = %s
                WHERE run_id = %s AND state = 'awaiting_input'
                RETURNING run_id
                """,
                (
                    self._epoch,
                    f"Continued as attempt {next_attempt} ({new_id}) after the owner's "
                    "decision on the blocked calls",
                    r[0],
                ),
            )
            if await upd.fetchone() is None:
                return False
            ins = await tx.execute(
                """
                INSERT INTO codaf.runs
                  (run_id, team_id, launched_by, factory_id, issue_number, attempt,
                   parent_run_id, target, base_sha, harness, state, fencing_epoch, intent)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'queued', %s,
                        (SELECT intent FROM codaf.runs WHERE run_id = %s))
                ON CONFLICT DO NOTHING
                RETURNING run_id
                """,
                (new_id, r[1], r[2], r[3], int(r[4]), next_attempt, r[0], r[6], r[7], r[8],
                 self._epoch, r[0]),
            )
            if await ins.fetchone() is None:
                # That attempt number exists already: roll the parent's move back too
                raise _ResumeConflictError(str(r[0]))
            await tx.execute(
                """
                UPDATE codaf.run_approval_requests
                SET consumed_by_run_id = %s
                WHERE run_id = %s AND consumed_by_run_id IS NULL AND status <> 'pending'
                """,
                (new_id, r[0]),
            )
            await tx.execute(
                """
                INSERT INTO codaf.events
                  (team_id, launched_by, factory_id, run_id, source, type, data)
                VALUES (%s, %s, %s, %s, 'worker', 'approvals_resumed', %s::jsonb)
                """,
                (r[1], r[2], r[3], r[0],
                 json.dumps({"child_run_id": new_id, "attempt": next_attempt})),
            )
        return True

    async def _resume_plan(
        self, db: Any, *, run_id: str, parent_run_id: str, issue_number: int
    ) -> approvals.ResumePlan | None:
        """The owner's decisions this attempt received from its parent, re-assessed now."""
        cur = await db.execute(
            """
            SELECT a.tool, a.command, a.command_sha256, a.status, a.decision_note, p.session_id
            FROM codaf.run_approval_requests a
            JOIN codaf.runs p ON p.run_id = a.run_id
            WHERE a.run_id = %s AND a.consumed_by_run_id = %s AND a.status <> 'pending'
            ORDER BY a.request_id
            """,
            (parent_run_id, run_id),
        )
        rows = await cur.fetchall()
        if not rows:
            return None
        rules = approvals.rules_for(
            getattr(self._target_resolver, "prepare_worker", None),
            str(getattr(self._target_resolver, "owner_workspace_user", "") or ""),
        )
        decisions: list[approvals.Decision] = []
        for tool, command, sha, status, note, _sid in rows:
            approved = (
                status == "approved"
                and approvals.command_sha256(str(command)) == sha
                and approvals.assess(str(tool), str(command), rules)[0]
            )
            decisions.append(
                approvals.Decision(str(tool), str(command), approved, note and str(note))
            )
        sid = rows[0][5]
        return approvals.ResumePlan(
            parent_run_id=parent_run_id,
            parent_branch=f"codaf/{issue_number}-{parent_run_id}",
            session_id=str(sid) if sid and approvals.SESSION_ID_RE.match(str(sid)) else None,
            decisions=tuple(decisions),
        )

    async def _record_approval_requests(
        self, active: _ActiveExecution, artifacts: Any, result: dict[str, Any]
    ) -> None:
        """Copy the attempt's pf-guard denials into Lakebase (§9.5 step 3), with the app's own
        hash and assessment. Only when one of them could be approved: otherwise there is
        nothing to decide and an agent question keeps its answer box."""
        rules = approvals.rules_for(
            getattr(self._target_resolver, "prepare_worker", None),
            str(getattr(self._target_resolver, "owner_workspace_user", "") or ""),
        )
        requests = await asyncio.to_thread(
            approvals.parse_approval_requests,
            getattr(artifacts, "approval_requests_path", None),
            rules,
        )
        if not any(r.approvable for r in requests):
            requests = []
        sid = result.get("session_id")
        session_id = sid if isinstance(sid, str) and approvals.SESSION_ID_RE.match(sid) else None
        if not requests and session_id is None:
            return
        async with acquire_connection(self._conn) as db:
            async with fenced_tx(db, expected_epoch=self._epoch) as tx:
                for req in requests:
                    await tx.execute(
                        _INSERT_APPROVAL_REQUEST_SQL,
                        (active.run_id, active.team_id, active.launched_by, active.factory_id,
                         req.tool, req.command, req.sha256, req.reason, req.approvable,
                         req.not_approvable_reason, self._epoch),
                    )
                if session_id is not None:
                    await tx.execute(
                        "UPDATE codaf.runs SET session_id = %s WHERE run_id = %s",
                        (session_id, active.run_id),
                    )

    async def _fail_queued_in_app_runs(self) -> None:
        """#205: fail (fenced) every queued run that names the removed in_app target.

        A factory saved before #205 can still say in_app (it parses, so the contract is unchanged),
        and a retry copies its parent's target. The dispatcher has no target for them, so they would
        hold the ticket's active slot and the head of the queue forever. This runs before the
        stored config is parsed, so it keeps working once the enum member is dropped.
        """
        async with acquire_connection(self._conn) as db:
            await db.execute(
                """
                UPDATE codaf.runs r
                SET state = 'failed',
                    fencing_epoch = %s,
                    summary = %s,
                    ended_at = NOW(),
                    last_event_at = NOW()
                FROM codaf.leader l
                WHERE r.state = 'queued'
                  AND (r.target = 'in_app' OR EXISTS (
                        SELECT 1 FROM codaf.factories f
                        WHERE f.factory_id = r.factory_id
                          AND f.config->>'execution_target' = 'in_app'))
                  AND l.id = 1
                  AND l.epoch = %s
                """,
                (self._epoch, IN_APP_REMOVED_SUMMARY, self._epoch),
            )

    async def dispatch_queued_runs(self) -> list[str]:
        """Evaluate the 6-check Gate on queued runs and launch approved executions."""
        self._dispatching = None
        if not await self._require_live_lease() or self._target_resolver is None:
            self._holds = {}  # nothing evaluated (#302)
            return []
        dispatched: list[str] = []
        await self._fail_queued_in_app_runs()
        # #258: every run ends in a pull request, and the GitHub token lives only in memory (so
        # every restart disconnects it). Hold queued runs before the Gate, the base pin and any
        # Sandbox; the Floor says connect_github, and connecting wakes this loop.
        connected = getattr(self._publisher, "github_connected", None)
        if connected is not None and not connected():
            self._holds = {}  # none was evaluated (#302)
            return dispatched

        async with acquire_connection(self._conn) as db:
            cur = await db.execute(
                """
                SELECT r.run_id, r.team_id, r.launched_by, r.factory_id, r.issue_number,
                       r.target, r.base_sha, r.intent
                FROM codaf.runs r
                WHERE r.state = 'queued'
                ORDER BY r.started_at ASC
                LIMIT 10
                """
            )
            queued_rows = await cur.fetchall()
        # #302: only a queued run this pass reaches keeps a hold, and the pass renews it
        reached = {str(row[0]) for row in queued_rows}
        self._holds = {k: v for k, v in self._holds.items() if k in reached}

        for (
            run_id, _team_id, owner, factory_id, issue_num, _target_name, base_sha, run_intent
        ) in queued_rows:
            self._dispatching = None
            if not await self._require_live_lease():
                self._holds = {}
                break
            async with acquire_connection(self._conn) as db:
                factory = await FactoryRepo(db).get_factory(factory_id)
                if factory is None:
                    continue
                cfg = FactoryConfig.model_validate(factory["config"])

                t_cur = await db.execute(
                    """
                    SELECT title, body_hash, paths, depends_on, est_usd,
                           approved_by, approved_body_hash, approved_paths, approved_depends_on
                    FROM codaf.tickets
                    WHERE factory_id = %s AND issue_number = %s
                    """,
                    (factory_id, int(issue_num)),
                )
                t_row = await t_cur.fetchone()
                if t_row is None:
                    continue

                ticket_input = TicketGateInput(
                    factory_id=factory_id,
                    issue_number=int(issue_num),
                    body_hash=str(t_row[1]),
                    paths=list(t_row[2] or []),
                    depends_on=[int(x) for x in (t_row[3] or [])],
                    est_usd=float(t_row[4] or 0.0),
                    approved_by=t_row[5],
                    approved_body_hash=t_row[6],
                    approved_paths=list(t_row[7]) if t_row[7] is not None else None,
                    approved_depends_on=(
                        [int(x) for x in t_row[8]] if t_row[8] is not None else None
                    ),
                )

                # Build live GateContext from Postgres + broker
                c_cur = await db.execute(
                    """
                    SELECT
                      COUNT(*) FILTER (WHERE factory_id = %s),
                      COUNT(*)
                    FROM codaf.runs
                    WHERE state IN ('dispatched', 'running', 'publishing')
                    """,
                    (factory_id,),
                )
                c_row = await c_cur.fetchone()
                assert c_row is not None

                p_cur = await db.execute(
                    """
                    SELECT t.paths
                    FROM codaf.runs r
                    JOIN codaf.tickets t
                      ON t.factory_id = r.factory_id AND t.issue_number = r.issue_number
                    WHERE r.factory_id = %s
                      AND r.state IN ('dispatched', 'running', 'publishing')
                    """,
                    (factory_id,),
                )
                active_paths = [list(pr[0] or []) for pr in await p_cur.fetchall()]
                # #313: an open chat's files warn the new run; they never hold it
                oc_cur = await db.execute(
                    """
                    SELECT r.run_id, t.paths
                    FROM codaf.run_chats c
                    JOIN codaf.runs r ON r.run_id = c.run_id
                    JOIN codaf.tickets t
                      ON t.factory_id = r.factory_id AND t.issue_number = r.issue_number
                    WHERE c.factory_id = %s AND c.state IN ('open', 'closing')
                    """,
                    (factory_id,),
                )
                chat_overlaps = [
                    str(row[0]) for row in await oc_cur.fetchall()
                    if paths_overlap(list(t_row[2] or []), list(row[1] or []))
                ]

                s_row = await _todays_run_spend(db, factory_id)
                # Also include non-run orchestrator LLM calls today in Gate #5 daily spend
                llm_cur = await db.execute(
                    """
                    SELECT
                      COALESCE(SUM(usd_cost) FILTER (WHERE factory_id = %s), 0),
                      COALESCE(SUM(usd_cost), 0)
                    FROM codaf.llm_calls
                    WHERE run_id IS NULL AND at >= date_trunc('day', NOW())
                    """,
                    (factory_id,),
                )
                llm_row = await llm_cur.fetchone()
                fac_llm_usd = float(llm_row[0] or 0.0) if llm_row else 0.0
                ind_llm_usd = float(llm_row[1] or 0.0) if llm_row else 0.0

                satisfied_deps = await _done_tickets(db, factory_id)

                ttl = await self.broker.remaining_ttl_seconds()
                ctx = GateContext(
                    factory_max_concurrency=cfg.max_concurrency,
                    active_factory_runs=int(c_row[0]),
                    active_industry_runs=int(c_row[1]),
                    active_ticket_paths=active_paths,
                    factory_today_spend_usd=float(s_row[0]) + fac_llm_usd,
                    industry_today_spend_usd=float(s_row[1]) + ind_llm_usd,
                    factory_daily_cap_usd=cfg.daily_spend_cap_usd,
                    wall_clock_limit_seconds=cfg.wall_clock_limit_minutes * 60,
                    remaining_auth_ttl_seconds=ttl,
                    satisfied_dependencies=satisfied_deps,
                )
                decision = self._gate.evaluate(ticket_input, ctx)
                if not decision.allowed:
                    try:
                        hold = gate_hold(decision, ticket_input, ctx)
                    except Exception:  # noqa: BLE001 - words never stop the dispatch pass
                        hold = GateHold(str(decision.failed_check), decision.reason)
                    self._holds[run_id] = hold
                    continue

                target = self._target_resolver(cfg.execution_target, factory)
                if target is None:
                    self._holds.pop(run_id, None)
                    continue
                # #290: the owner's setting may send the run to a reusable Sandbox. #315: it
                # joins it when it is available (decided at the CAS below), else gets its own
                box = await reusable.reuse_box_for(db, str(owner))

            # #145: an approved run is queued at 'HEAD'. Pin it to the default branch's commit
            # now (no DB connection held during the network call), so the worker checks out,
            # bundles and publishes the same base. A transient failure keeps the run queued.
            base_sha = str(base_sha)
            pin = getattr(self._publisher, "resolve_base_sha", None)
            if pin is not None and not _COMMIT_SHA_RE.match(base_sha):
                try:
                    base_sha = await pin(cfg.repo, cfg.default_branch)
                except Exception as exc:  # noqa: BLE001 - recorded on the run
                    transient = getattr(exc, "transient", False) is True
                    if transient:
                        self._holds[run_id] = base_commit_hold(cfg.repo, cfg.default_branch)
                    else:
                        self._holds.pop(run_id, None)  # failed: it waits for nothing
                    await self._fenced_transition(
                        run_id,
                        expected="queued",
                        new_state="queued" if transient else "failed",
                        summary=(
                            f"Waiting to pin the base commit of {cfg.repo} (retrying): {exc}"
                            if transient
                            else f"Launch failed: could not pin the base commit of {cfg.repo}: "
                            f"{exc}"
                        )[:2000],
                    )
                    continue
            # Kept until here, so a base_commit hold stays shown while the pin is retried
            self._holds.pop(run_id, None)

            async with acquire_connection(self._conn) as db:
                base_root = self.runs_root or (Path(tempfile.gettempdir()) / "codaf_runs")
                run_folder = base_root / run_id
                bundle_dir = run_folder / "bundle"
                branch = f"codaf/{int(issue_num)}-{run_id}"

                # #315: whether the run joins the shared Sandbox, takes it (empty), or gets its
                # own, decided under the Sandbox's lock through the CAS: a run ending in it
                # decides under the same lock whether it was the last one (and resets it)
                place = None
                box_lock: asyncio.Lock | None = None
                if box is not None:
                    box_lock = self._boxes.lock(box.sandbox_id)
                    try:
                        await asyncio.wait_for(box_lock.acquire(), LOCK_WAIT_SECONDS)
                    except TimeoutError:
                        box_lock, box = None, None
                try:
                    if box is not None:
                        place = await self._boxes.place(
                            db, box, target, cfg.wall_clock_limit_minutes * 60
                        )
                        box = box if place is not None else None
                    cas_ok, claimed = await self._claim_queued(
                        db, run_id, box, str(run_folder), base_sha
                    )
                finally:
                    if box_lock is not None:
                        box_lock.release()
                if not cas_ok:
                    continue
                if claimed is None:
                    box = None
                self._dispatching = run_id

                pref_ctx = await PreferenceStore(db).format_prompt_context(
                    owner=str(owner), factory_id=factory_id
                )
                # Load parent run failure context when dispatching a retry (#71)
                p_cur = await db.execute(
                    "SELECT parent_run_id FROM codaf.runs WHERE run_id = %s",
                    (run_id,),
                )
                p_row = await p_cur.fetchone()
                parent_run_id = str(p_row[0]) if p_row and p_row[0] else None
                prev_ctx: dict[str, Any] | None = None
                resume_plan = (
                    await self._resume_plan(
                        db, run_id=run_id, parent_run_id=parent_run_id,
                        issue_number=int(issue_num),
                    )
                    if parent_run_id
                    else None
                )
                if parent_run_id:
                    pr_cur = await db.execute(
                        """
                        SELECT state, exit_code, summary, bundle_check, report_json
                        FROM codaf.runs
                        WHERE run_id = %s
                        """,
                        (parent_run_id,),
                    )
                    pr_row = await pr_cur.fetchone()
                    if pr_row is not None:
                        prev_ctx = {
                            "state": pr_row[0],
                            "exit_code": pr_row[1],
                            "summary": pr_row[2],
                            "bundle_check": pr_row[3],
                            "report": pr_row[4],
                        }
                        if resume_plan is not None:
                            # The restart fallback's summary of the prior attempt (§9.5): the
                            # agent's own last message, from the worker-recorded results.
                            prev_ctx["agent_summary"] = await _agent_summary(db, parent_run_id)

            self._compiler.compile(
                dest_dir=bundle_dir,
                run_id=run_id,
                factory_id=factory_id,
                factory_config=cfg,
                issue_number=int(issue_num),
                branch=branch,
                base_sha=str(base_sha),
                approved_title=str(t_row[0]),
                # #221: a chat run's own ask (approved with the ticket); else the ticket title
                approved_body=str(run_intent or t_row[0]),
                preferences_prompt=pref_ctx,
                parent_run_id=parent_run_id,
                previous_attempt_context=prev_ctx,
                owner_decisions=(
                    approvals.decisions_text(resume_plan) if resume_plan is not None else None
                ),
            )
            set_resume = getattr(target, "set_resume", None)
            if resume_plan is not None and set_resume is not None:
                set_resume(resume_plan)
            # #290: approved commands are installed as root, once per attempt, and a reused
            # Sandbox has no root, so an attempt that carries them gets a new Sandbox.
            use_reusable = getattr(target, "use_reusable", None)
            if (
                box is not None
                and box.status == reusable.STATUS_READY
                and box.hardening is not None
                and use_reusable is not None
                and not (resume_plan is not None and resume_plan.approved_commands)
            ):
                use_reusable(box, join=place == "join")  # #315
                set_peers = getattr(target, "set_box_peers", None)
                if set_peers is not None:
                    set_peers(self._boxes)
            set_on_change = getattr(target, "set_on_change", None)
            if set_on_change is not None:  # #282: record the attempt's progress as it happens
                set_on_change(self.wake)

            try:
                handle = await target.create(
                    run_id=run_id,
                    factory_id=factory_id,
                    base_sha=str(base_sha),
                )
            except Exception as exc:
                # Signed out, no prepare_worker, an unsupported repo or a create error: the
                # launch fails cleanly with the reason; nothing is left running.
                # #290: a reusable Sandbox deleted outside PartyFact is retired
                async with acquire_connection(self._conn) as db:
                    await self._record_box_changes(db, target)
                await self._fenced_transition(
                    run_id,
                    expected="dispatched",
                    new_state="failed",
                    summary=_launch_failure_summary(exc),
                )
                continue
            recorded = await self._record_attempt(
                target, team_id=str(_team_id), launched_by=str(owner), factory_id=factory_id
            )
            if recorded is False:
                # The reaper can only ever delete recorded Sandboxes: never run an unrecorded one.
                with contextlib.suppress(Exception):
                    await target.cleanup(handle)
                await self._fenced_transition(
                    run_id,
                    expected="dispatched",
                    new_state="failed",
                    summary="Launch failed: could not record the Sandbox in Lakebase; deleted it",
                )
                continue

            async with acquire_connection(self._conn) as db:
                await db.execute(
                    """
                    UPDATE codaf.runs r
                    SET state = 'running',
                        sandbox_id = %s,
                        sandbox_name = %s,
                        fencing_epoch = %s,
                        last_event_at = NOW()
                    FROM codaf.leader l
                    WHERE r.run_id = %s
                      AND r.state = 'dispatched'
                      AND l.id = 1
                      AND l.epoch = %s
                    """,
                    (handle.sandbox_id, handle.sandbox_name, self._epoch, run_id, self._epoch),
                )

            async def _run_target(
                _target: ExecutionTarget = target,
                _handle: TargetHandle = handle,
                _bundle_dir: Path = bundle_dir,
                _run_folder: Path = run_folder,
            ) -> TargetHandle:
                return await _target.start(
                    _handle,
                    run_bundle_dir=_bundle_dir,
                    repo_bundle_path=None,
                    run_folder=_run_folder,
                )

            if chat_overlaps:
                await self._gate_warning(str(_team_id), str(owner), factory_id, run_id,
                                         chat_overlaps)
            task = asyncio.create_task(_run_target(), name=f"codaf-run-{run_id}")
            task.add_done_callback(lambda _t: self.wake())
            self._active[run_id] = _ActiveExecution(
                run_id=run_id,
                team_id=str(_team_id),
                launched_by=str(owner),
                factory_id=factory_id,
                issue_number=int(issue_num),
                branch=branch,
                base_sha=str(base_sha),
                repo=cfg.repo,
                base_branch=cfg.default_branch,
                title=str(t_row[0]),
                ticket_paths=list(t_row[2] or ["**"]),
                factory_allowed_paths=list(cfg.allowed_paths or ["**"]),
                run_folder=run_folder,
                target=target,
                handle=handle,
                task=task,
                track=cfg.track,
                partner_name=cfg.partner_name,
                tps_ticket=cfg.tps_ticket,
            )
            dispatched.append(run_id)

        self._dispatching = None
        return dispatched

    async def _claim_queued(
        self, db: Any, run_id: str, box: reusable.ReusableBox | None, run_folder: str,
        base_sha: str,
    ) -> tuple[bool, str | None]:
        """The fenced queued -> dispatched CAS; ``(claimed, the reusable Sandbox it names)``.

        #290: the run names its reusable Sandbox from the CAS on, under the Sandbox row's lock,
        so the owner's Stop or Delete (which take the same lock and then look for a run in it)
        never lands under a starting run. Stopped or deleted meanwhile: the setting fell back,
        and the run gets a new Sandbox.
        """
        async with db.transaction():
            claimed: str | None = None
            if box is not None and box.status == reusable.STATUS_READY:
                lock = await db.execute(
                    """
                    SELECT sandbox_id FROM codaf.reusable_sandboxes
                    WHERE sandbox_id = %s AND status = 'ready' FOR UPDATE
                    """,
                    (box.sandbox_id,),
                )
                if await lock.fetchone() is not None:
                    claimed = box.sandbox_id
            cas_cur = await db.execute(
                """
                UPDATE codaf.runs r
                SET state = 'dispatched',
                    fencing_epoch = %s,
                    run_folder = %s,
                    base_sha = %s,
                    sandbox_id = COALESCE(%s, r.sandbox_id),
                    summary = CASE
                        WHEN r.summary LIKE 'Waiting to pin the base commit%%' THEN NULL
                        ELSE r.summary
                    END,
                    last_event_at = NOW()
                FROM codaf.leader l
                WHERE r.run_id = %s
                  AND r.state = 'queued'
                  AND l.id = 1
                  AND l.epoch = %s
                RETURNING r.run_id
                """,
                (self._epoch, run_folder, base_sha, claimed, run_id, self._epoch),
            )
            return await cas_cur.fetchone() is not None, claimed

    async def _gate_warning(
        self, team_id: str, owner: str, factory_id: str, run_id: str, chat_run_ids: list[str]
    ) -> None:
        """#313: the new run's paths overlap open chats' files; it starts anyway, warned."""
        names = ", ".join(chat_run_ids[:3])
        text = (
            f"Its files overlap the open chat of {names}: changes there may conflict with this"
            " run's PR."
        )
        if not await self._require_live_lease():
            return
        async with acquire_connection(self._conn) as db:
            await db.execute(
                """
                INSERT INTO codaf.events
                  (team_id, launched_by, factory_id, run_id, source, type, data)
                SELECT %s, %s, %s, %s, 'worker', 'gate_warning', %s::jsonb
                FROM codaf.leader l WHERE l.id = 1 AND l.epoch = %s
                """,
                (team_id, owner, factory_id, run_id,
                 json.dumps({"check": "file_overlap", "text": text, "runs": chat_run_ids}),
                 self._epoch),
            )

    async def prepare_reusable_sandboxes(self) -> list[str]:
        """#290: create and harden every reusable Sandbox an owner asked for, one task each.

        A record still ``creating`` after a restart is picked up again: the Sandbox already
        exists under its recorded id, so it is hardened again rather than made twice.
        """
        create = getattr(self._target_resolver, "create_reusable", None)
        if create is None or not await self._require_live_lease():
            return []
        async with acquire_connection(self._conn) as db:
            cur = await db.execute(
                "SELECT sandbox_id FROM codaf.reusable_sandboxes WHERE status = 'creating' "
                "ORDER BY created_at"
            )
            boxes = [
                box
                for (sid,) in await cur.fetchall()
                if str(sid) not in self._box_tasks
                and (box := await reusable.get_box_by_id(db, str(sid))) is not None
            ]
        for box in boxes:
            task = asyncio.create_task(self._create_box(create, box), name=f"codaf-box-{box.name}")
            self._box_tasks[box.sandbox_id] = task
            task.add_done_callback(
                lambda _t, sid=box.sandbox_id: (self._box_tasks.pop(sid, None), self.wake())
            )
        return [b.sandbox_id for b in boxes]

    async def _create_box(self, create: Any, box: reusable.ReusableBox) -> None:
        try:
            hardening = await create(box)
        except asyncio.CancelledError:
            raise  # the worker stopped: the next leader picks the record up again
        except Exception as exc:  # noqa: BLE001 - recorded on the Sandbox's record
            logger.warning("Could not create reusable Sandbox %s: %s", box.name, exc)
            if await self._require_live_lease():
                async with acquire_connection(self._conn) as db:
                    await self._update_box(
                        db, box.sandbox_id, status=reusable.STATUS_FAILED, hardening=None,
                        reason=f"Couldn't create and harden it: {exc}",
                    )
            return
        if await self._require_live_lease():
            async with acquire_connection(self._conn) as db:
                await self._update_box(
                    db, box.sandbox_id, status=reusable.STATUS_READY, hardening=hardening,
                    reason=None,
                )

    async def reconcile_active_runs(self) -> list[dict[str, Any]]:
        """Poll finished executions, validate result.json LAST, and publish via BundleChecker."""
        if not await self._require_live_lease():
            return []
        reconciled: list[dict[str, Any]] = []

        for run_id, active in list(self._active.items()):
            if not active.task.done():
                await self._record_attempt(active.target, active=active)
                record = getattr(active.target, "attempt", None)
                if (
                    isinstance(record, SandboxAttemptRecord)
                    and record.state is AttemptState.LAUNCHED
                ):
                    # The dispatcher's wall-clock budget bounds a launched attempt, so its run is
                    # not stalled while the poll task is alive.
                    await self._touch_running(run_id)
                status = await active.target.poll(active.handle)
                if status.alive:
                    continue

            self._active.pop(run_id, None)
            chat_opened = False  # #313: the Sandbox stays for the run's open chat
            box = getattr(active.target, "reusable_box", None)
            if box is not None:  # #315: still in its shared Sandbox until it has ended there
                self._boxes.finishing[run_id] = box.sandbox_id
            try:
                if active.task.done() and not active.task.cancelled():
                    exc = active.task.exception()
                    if isinstance(exc, HardeningFailedError | WorkerHardeningUnavailableError):
                        label = (
                            "hardening_failed"
                            if isinstance(exc, HardeningFailedError)
                            else "hardening_unavailable"
                        )
                        await self._fenced_transition(
                            run_id,
                            expected="running",
                            new_state="failed",
                            summary=f"{label}: {exc}",
                        )
                        reconciled.append({"run_id": run_id, "state": "failed"})
                        continue
                    if exc is not None:
                        await self._fenced_transition(
                            run_id,
                            expected="running",
                            new_state="needs_human",
                            summary=f"Target execution raised error: {exc}",
                        )
                        reconciled.append({"run_id": run_id, "state": "needs_human"})
                        continue

                artifacts_dir = active.run_folder / "artifacts"
                try:
                    artifacts = await active.target.download_artifacts(active.handle, artifacts_dir)
                except Exception as exc:
                    await self._fenced_transition(
                        run_id,
                        expected="running",
                        new_state="needs_human",
                        summary=f"Run results rejected: {exc}",
                    )
                    reconciled.append({"run_id": run_id, "state": "needs_human"})
                    continue
                if artifacts.result_json_path is None or not artifacts.result_json_path.exists():
                    await self._fenced_transition(
                        run_id,
                        expected="running",
                        new_state="needs_human",
                        summary="Run exited without writing result.json",
                    )
                    reconciled.append({"run_id": run_id, "state": "needs_human"})
                    continue

                res_data = _parse_result_json(artifacts.result_json_path)
                if res_data is None:
                    await self._fenced_transition(
                        run_id,
                        expected="running",
                        new_state="needs_human",
                        summary="Run wrote an unreadable result.json (not a JSON object)",
                    )
                    reconciled.append({"run_id": run_id, "state": "needs_human"})
                    continue
                status_str = str(res_data.get("status") or "failed")[:64]
                exit_code = res_data.get("exit_code")
                results = await self._record_run_results(active, artifacts, res_data)
                blocked = blocked_total(results)
                chat = self._chats.can_open(active.target)
                # An optional bounded report.json, if the run left one (nothing in PartyFact
                # writes it since the in-app wrapper went in #205; an agent may)
                report_folder = (
                    artifacts.report_json_path.parent
                    if artifacts.report_json_path is not None
                    else active.run_folder
                )
                report_data = safe_read_run_report(report_folder, allowed_root=self.runs_root)
                if report_data is not None:
                    async with acquire_connection(self._conn) as db:
                        await db.execute(
                            "UPDATE codaf.runs SET report_json = %s::jsonb WHERE run_id = %s",
                            (json.dumps(report_data, ensure_ascii=True), run_id),
                        )

                if status_str == "awaiting_input":
                    await self._record_approval_requests(active, artifacts, res_data)
                    question = str(res_data.get("question") or "Agent requested human input")
                    await self._fenced_transition(
                        run_id,
                        expected="running",
                        new_state="awaiting_input",
                        summary=question,
                        exit_code=_safe_int(exit_code, 42),
                    )
                    reconciled.append({"run_id": run_id, "state": "awaiting_input"})
                elif status_str == "ok" and artifacts.bundle_path is not None:
                    expected_sha = str(res_data.get("bundle_sha256") or "")
                    outcome, published = await self._publish_completed_run(
                        active=active,
                        bundle_path=artifacts.bundle_path,
                        expected_sha=expected_sha,
                        exit_code=_safe_int(exit_code, 0) or 0,
                        update_summary=res_data.get("update_summary"),
                        blocked=blocked,
                    )
                    reconciled.append(outcome)
                    # The chat opens on a PR or on "no changes"; a rejected bundle ends the run
                    if chat and (outcome["state"] == "in_review" or outcome.get("no_changes")):
                        chat_opened = await self._chats.open(
                            active,
                            pr_number=outcome.get("pr_number"),
                            pr_url=outcome.get("pr_url"),
                            commit_sha=published.commit_sha if published else None,
                            worker_head=published.worker_head if published else None,
                            blocked_seen=blocked,
                        )
                elif status_str == "no_commits":
                    await self._fenced_transition(
                        run_id,
                        expected="running",
                        new_state="needs_human",
                        summary=NO_CHANGES_SUMMARY,
                        exit_code=_safe_int(exit_code),
                    )
                    reconciled.append({"run_id": run_id, "state": "needs_human"})
                    if chat:
                        chat_opened = await self._chats.open(
                            active, pr_number=None, pr_url=None, commit_sha=None,
                            worker_head=None, blocked_seen=blocked,
                        )
                else:
                    await self._fenced_transition(
                        run_id,
                        expected="running",
                        new_state="needs_human",
                        summary=f"Run finished with status={status_str} (exit_code={exit_code})",
                        exit_code=_safe_int(exit_code),
                    )
                    reconciled.append({"run_id": run_id, "state": "needs_human"})
            except Exception as exc:
                # Whatever the run folder held, one bad run never aborts the tick or strands
                # itself in `running`.
                logger.exception("Reconcile of %s failed", run_id)
                for expected in ("running", "publishing"):
                    if await self._fenced_transition(
                        run_id,
                        expected=expected,
                        new_state="needs_human",
                        summary=f"Reconcile failed: {type(exc).__name__}",
                    ):
                        break
                reconciled.append({"run_id": run_id, "state": "needs_human"})
            finally:
                if not chat_opened:
                    with contextlib.suppress(Exception):
                        await active.target.cleanup(active.handle)
                await self._record_attempt(active.target, active=active)
                self._boxes.finishing.pop(run_id, None)

        return reconciled

    async def _record_attempt(
        self,
        target: ExecutionTarget,
        *,
        active: _ActiveExecution | None = None,
        team_id: str | None = None,
        launched_by: str | None = None,
        factory_id: str | None = None,
    ) -> bool | None:
        """Upsert the target's Sandbox attempt into codaf.sandbox_attempts (fenced).

        Returns None when ``target`` has no Sandbox attempt, True when the row was written and
        False when it was not (lease lost, stale epoch or a database error).
        """
        record = getattr(target, "attempt", None)
        if not isinstance(record, SandboxAttemptRecord):
            return None
        if active is not None:
            team_id, launched_by, factory_id = active.team_id, active.launched_by, active.factory_id
        if not await self._require_live_lease():
            return False
        try:
            async with acquire_connection(self._conn) as db:
                cur = await db.execute(
                    _UPSERT_ATTEMPT_SQL,
                    (
                        record.sandbox_id,
                        record.sandbox_name,
                        record.run_id,
                        record.attempt_id,
                        team_id,
                        launched_by,
                        factory_id,
                        record.created_with,
                        record.state.value,
                        record.failure_reason,
                        record.created_at,
                        record.prepared_at,
                        record.launched_at,
                        record.result_at,
                        record.ended_at,
                        record.deleted_at,
                        record.omni_host_id,
                        record.omni_session_id,
                        record.reusable,
                        self._epoch,
                    ),
                )
                await self._record_box_changes(db, target)
        except Exception:
            logger.exception("Could not record Sandbox attempt %s", record.sandbox_id)
            return False
        return cur.rowcount == 1

    async def _record_box_changes(self, db: Any, target: ExecutionTarget) -> None:
        """#290, fenced, written once each: the new hardening an attempt gave its reusable Sandbox
        after a restart (it stays ready), or why the attempt found it unusable (deleted outside
        PartyFact, or its guardrails changed): the setting then falls back."""
        box = getattr(target, "reusable_box", None)
        if not isinstance(box, reusable.ReusableBox):
            return
        t: Any = target
        hardening = getattr(target, "box_hardening", None)
        if isinstance(hardening, reusable.Hardening):
            await self._update_box(db, box.sandbox_id, status=reusable.STATUS_READY,
                                   hardening=hardening, reason=None)
            t.box_hardening = None
        if getattr(target, "box_confirmed", False) is True:
            # #315: a run prepared it alone (its reset ran) and every check passed
            self._boxes.suspect.discard(box.sandbox_id)
            t.box_confirmed = False
        if getattr(target, "box_unconfirmed", False) is True:
            # #315: a joining run could not confirm its guardrails: the runs in it work in an
            # unhardened Sandbox. Their chats close, and no run joins it until it is empty
            self._boxes.suspect.add(box.sandbox_id)
            await chats.request_close(
                db, await chats.open_chat_runs_in(db, box.sandbox_id), chats.SANDBOX_UNCONFIRMED
            )
            t.box_unconfirmed = False
        retire = getattr(target, "box_retire", None)
        if isinstance(retire, tuple):
            status, reason = retire
            await self._update_box(db, box.sandbox_id, status=status, hardening=None,
                                   reason=reason)
            t.box_retire = None

    async def _update_box(
        self,
        db: Any,
        sandbox_id: str,
        *,
        status: str,
        hardening: reusable.Hardening | None,
        reason: str | None,
    ) -> bool:
        """Fenced status change of a reusable Sandbox; a failed one leaves the setting."""
        cur = await db.execute(
            """
            UPDATE codaf.reusable_sandboxes b
            SET status = %s,
                status_reason = %s,
                hardening = COALESCE(%s::jsonb, b.hardening),
                ready_at = CASE WHEN %s = 'ready' THEN NOW() ELSE b.ready_at END,
                updated_at = NOW()
            FROM codaf.leader l
            WHERE b.sandbox_id = %s AND b.status IN ('creating', 'ready')
              AND l.id = 1 AND l.epoch = %s
            RETURNING b.sandbox_id
            """,
            (
                status,
                reusable.short_reason(reason) if reason else None,
                hardening.to_json() if hardening is not None else None,
                status,
                sandbox_id,
                self._epoch,
            ),
        )
        changed = await cur.fetchone() is not None
        if changed and status != reusable.STATUS_READY:
            await reusable.fall_back_from(db, sandbox_id)
        return changed

    async def _record_run_results(
        self, active: _ActiveExecution, artifacts: Any, result: dict[str, Any]
    ) -> dict[str, Any] | None:
        """One ``run_results`` event (source ``run_folder``) for the results view (#145).

        Convenience only: everything comes from the agent-writable run folder. A failure here
        is logged and never changes the run's outcome. Returns what it recorded.
        """
        if not await self._require_live_lease():
            return None
        data: dict[str, Any] | None = None
        try:
            data = await asyncio.to_thread(
                summarize_run_folder,
                result=result,
                events_path=getattr(artifacts, "events_path", None),
                hook_events_path=getattr(artifacts, "hook_events_path", None),
                approval_requests_path=getattr(artifacts, "approval_requests_path", None),
            )
            async with acquire_connection(self._conn) as db:
                await db.execute(
                    """
                    INSERT INTO codaf.events
                      (team_id, launched_by, factory_id, run_id, source, type, data)
                    SELECT %s, %s, %s, %s, 'run_folder', 'run_results', %s::jsonb
                    FROM codaf.leader l
                    WHERE l.id = 1 AND l.epoch = %s
                    """,
                    (
                        active.team_id,
                        active.launched_by,
                        active.factory_id,
                        active.run_id,
                        json.dumps(data, ensure_ascii=True),
                        self._epoch,
                    ),
                )
        except Exception:
            logger.exception("Could not record the results of %s", active.run_id)
        return data

    async def _record_evidence_pack(
        self,
        active: _ActiveExecution,
        *,
        bundle_path: Path,
        expected_sha: str,
        origin_bare: Path | None,
        pr_url: str | None,
    ) -> None:
        """Build the run's evidence pack in the app and record it (#181, spec §14 step 6).

        A background task, started after the bundle check passed and the PR opened, for a
        factory with a track. ``validate_pwaf`` runs in the app on a tree rebuilt from the bundle
        without a checkout (``codaf.evidence.tree``), inside a killable child with a wall-clock
        limit (``codaf.evidence.runner``), never in the Sandbox. A build that fails or times out
        is recorded as ``status: failed`` with its reason, so a repo cannot hide its evidence by
        breaking the build. Every write (the run-folder copy, the events) needs the live lease.
        The run's outcome never changes.
        """
        assert active.track is not None
        template = TEMPLATES[active.track]
        data: dict[str, Any]
        contents: list[str] | None = None
        try:
            origin = origin_bare
            if origin is None:
                origin_for = getattr(self._publisher, "origin_for", None)
                if origin_for is None:
                    raise EvidenceTreeError("the publisher cannot provide the origin")
                origin = await origin_for(active.repo, active.base_sha)
            data = await _build_evidence_pack(
                active, origin, bundle_path, expected_sha, pr_url
            )
            contents = data.pop("contents")
        except asyncio.CancelledError:
            # Worker stop: the child is already killed; say so on the card, then stop.
            await self._insert_evidence(
                active, _failed_evidence(active, template, pr_url, "interrupted: the worker "
                                         "stopped before the evidence pack was built"), None
            )
            raise
        except Exception as exc:
            logger.warning("Could not build the evidence pack of %s: %s", active.run_id, exc)
            reason = str(exc) if isinstance(exc, EvidenceTreeError) else type(exc).__name__
            data = _failed_evidence(active, template, pr_url, reason)
        stored: str | None = None
        store = getattr(active.target, "store_evidence", None)
        if contents is not None and store is not None:
            files = [
                (str(f["name"]), base64.b64decode(c))
                for f, c in zip(data["files"], contents, strict=True)
            ]
            try:
                for one in files:  # the lease is checked before every workspace write
                    if not await self._require_live_lease():
                        stored = None
                        break
                    stored = await store(active.handle, [one])
            except Exception as exc:  # the Lakebase copy is the one the app serves
                logger.warning("Could not copy the evidence of %s: %s", active.run_id, exc)
                stored = None
        data["stored_in"] = stored
        await self._insert_evidence(active, data, contents)

    async def _insert_evidence(
        self, active: _ActiveExecution, data: dict[str, Any], contents: list[str] | None
    ) -> None:
        try:
            if not await self._require_live_lease():
                return
            row = (active.team_id, active.launched_by, active.factory_id, active.run_id)
            async with acquire_connection(self._conn) as db:
                if contents is None:
                    await db.execute(_INSERT_EVIDENCE_FAILED_SQL,
                                     (*row, json.dumps(data, ensure_ascii=True), self._epoch))
                else:
                    await db.execute(
                        _INSERT_EVIDENCE_SQL,
                        (*row, json.dumps(data, ensure_ascii=True), self._epoch,
                         json.dumps(contents)),
                    )
        except Exception:
            logger.exception("Could not record the evidence pack of %s", active.run_id)

    async def _touch_running(self, run_id: str) -> None:
        if not await self._require_live_lease():
            return
        async with acquire_connection(self._conn) as db:
            await db.execute(
                """
                UPDATE codaf.runs r
                SET last_event_at = NOW()
                FROM codaf.leader l
                WHERE r.run_id = %s AND r.state = 'running' AND l.id = 1 AND l.epoch = %s
                """,
                (run_id, self._epoch),
            )

    async def reap_sandboxes(self) -> list[str]:
        """Ask the dispatcher to delete recorded Sandboxes that no live run uses (§7.1).

        Candidates are rows of codaf.sandbox_attempts not yet deleted whose run is not active
        on this worker, or that are older than the 24 h Sandbox runtime cap. The dispatcher
        re-checks each one (``pf-run-*`` only, secure-code credential only). Returns the ids
        now recorded as deleted.
        """
        reap = getattr(self._target_resolver, "reap", None)
        if reap is None or not await self._require_live_lease():
            return []
        async with acquire_connection(self._conn) as db:
            cur = await db.execute(
                """
                SELECT a.sandbox_id, a.run_id,
                       a.created_at < NOW() - make_interval(secs => %s),
                       COALESCE(r.state IN ('running', 'publishing'), FALSE)
                FROM codaf.sandbox_attempts a
                LEFT JOIN codaf.runs r ON r.run_id = a.run_id
                WHERE a.deleted_at IS NULL
                  -- #290: a reusable Sandbox is never reaped, at any age
                  AND NOT a.reusable
                  -- #313: nor one an open chat runs in (closing the chat deletes it)
                  AND NOT EXISTS (
                      SELECT 1 FROM codaf.run_chats c
                      WHERE c.sandbox_id = a.sandbox_id AND c.state IN ('open', 'closing')
                  )
                  AND NOT EXISTS (
                      SELECT 1 FROM codaf.reusable_sandboxes b WHERE b.sandbox_id = a.sandbox_id
                  )
                ORDER BY a.created_at
                """,
                (SANDBOX_MAX_AGE_SECONDS,),
            )
            rows = await cur.fetchall()
        # Spare a Sandbox whose run is live in memory or running/publishing in Lakebase (after a
        # restart, start_leader fails such a run first, #267). A Sandbox is created and its run
        # moved past 'dispatched' within one dispatch pass, so a 'dispatched' row with no
        # in-memory run is an orphan. Past the 24 h runtime cap nothing is spared.
        candidates = [
            str(sid)
            for sid, run_id, too_old, run_live in rows
            if too_old or (str(run_id) not in self._active and not run_live)
        ]
        if not candidates:
            return []
        result = await reap(candidates)
        done = sorted({*result.deleted, *result.gone})
        if done and await self._require_live_lease():
            async with acquire_connection(self._conn) as db:
                await db.execute(
                    """
                    UPDATE codaf.sandbox_attempts a
                    SET deleted_at = NOW(), updated_at = NOW()
                    FROM codaf.leader l
                    WHERE a.sandbox_id = ANY(%s)
                      AND a.deleted_at IS NULL
                      AND l.id = 1
                      AND l.epoch = %s
                    """,
                    (done, self._epoch),
                )
        return done

    def _reap_due(self) -> bool:
        now = self._monotonic()
        if self._last_reap is not None and now - self._last_reap < self._reap_interval:
            return False
        self._last_reap = now
        return True

    def _pr_check_due(self) -> bool:
        now = self._monotonic()
        last = self._last_pr_check
        if last is not None and now - last < self._pr_check_interval:
            return False
        self._last_pr_check = now
        return True

    async def track_pull_requests(self) -> dict[str, str]:
        """Record what GitHub says of the open PRs runs opened (#220): ``{run_id: state}``.

        Asks through the publisher, in process with the vault's in-memory token (nothing when
        GitHub is not connected), at most ``PR_CHECK_BATCH`` runs a pass, least recently checked
        first. A rate limit, a 401, a timeout or a sign-out ends the pass; one repo's 403 or 404
        moves on. ``merged`` and ``closed`` are final here (a reopened PR keeps reading closed)
        and each logs one ``github`` event. Writes are fenced; the run's own state never changes.
        """
        ask = getattr(self._publisher, "pull_request_state", None)
        if ask is None or not await self._require_live_lease():
            return {}
        async with acquire_connection(self._conn) as db:
            cur = await db.execute(
                """
                SELECT r.run_id, r.team_id, r.launched_by, r.factory_id, f.config ->> 'repo',
                       r.pr_number, r.pr_state
                FROM codaf.runs r JOIN codaf.factories f ON f.factory_id = r.factory_id
                WHERE r.pr_number IS NOT NULL AND r.state IN ('in_review', 'done')
                  AND r.pr_state IS DISTINCT FROM 'merged'
                  AND r.pr_state IS DISTINCT FROM 'closed'
                ORDER BY r.pr_checked_at NULLS FIRST, r.run_id
                LIMIT %s
                """,
                (PR_CHECK_BATCH,),
            )
            rows = await cur.fetchall()
        seen: dict[str, str] = {}
        for run_id, team_id, launched_by, factory_id, repo, number, before in rows:
            if not isinstance(repo, str) or not _REPO_SLUG.fullmatch(repo):
                continue
            try:
                state = await asyncio.wait_for(ask(repo, int(number)), PR_CHECK_TIMEOUT_SECONDS)
            except GitHubRateLimitError:
                logger.warning("GitHub rate-limited the PR check; retrying next interval")
                break
            except GitHubAPIError as exc:
                if exc.status_code == 401:  # a revoked token: every call would fail
                    logger.warning("PR check stopped (GitHub HTTP 401)")
                    break
                # One repo's 403 (SSO, no access) or 404 (gone): move on, check it again later
                logger.warning("PR check of %s failed (HTTP %s)", run_id, exc.status_code)
                state = None
            except Exception as exc:  # signed out meanwhile, a network error: stop this pass
                logger.warning("PR check stopped (%s)", type(exc).__name__)
                break
            else:
                if state is None:  # GitHub is not connected
                    break
            if not await self._require_live_lease():
                break
            # One transaction, and the event only for a row still there: a run the owner deleted
            # meanwhile (#266) gets no event, and a delete waits for this run's row lock
            async with acquire_connection(self._conn) as db, db.transaction():
                cur = await db.execute(
                    """
                    UPDATE codaf.runs r
                    SET pr_state = COALESCE(%s, r.pr_state), pr_checked_at = NOW()
                    FROM codaf.leader l
                    WHERE r.run_id = %s AND l.id = 1 AND l.epoch = %s
                    RETURNING r.run_id
                    """,
                    (state, run_id, self._epoch),
                )
                updated = await cur.fetchone() is not None
                if updated and state in {"merged", "closed"} and state != before:
                    await db.execute(
                        """
                        INSERT INTO codaf.events
                          (team_id, launched_by, factory_id, run_id, source, type, data)
                        SELECT %s, %s, %s, %s, 'github', %s, %s::jsonb
                        FROM codaf.leader l WHERE l.id = 1 AND l.epoch = %s
                        """,
                        (
                            team_id, launched_by, factory_id, run_id,
                            f"pull_request_{state}", json.dumps({"pr_number": int(number)}),
                            self._epoch,
                        ),
                    )
            if state is not None:
                seen[str(run_id)] = state
        return seen

    async def _publish_completed_run(
        self,
        *,
        active: _ActiveExecution,
        bundle_path: Path,
        expected_sha: str,
        exit_code: int,
        update_summary: Any = None,
        blocked: int = 0,
    ) -> tuple[dict[str, Any], Any]:
        """Publish the run's bundle: ``(the reconcile entry, the PublishOutcome or None)``."""
        moved = await self._fenced_transition(
            active.run_id,
            expected="running",
            new_state="publishing",
            exit_code=exit_code,
        )
        if not moved:
            return {"run_id": active.run_id, "state": "skipped_stale_epoch"}, None

        # The publisher slot (#145) fetches its own origin; a resolver (tests) wins.
        origin_bare = (
            self._origin_repo_resolver(active.factory_id, {"repo": active.repo})
            if self._origin_repo_resolver is not None
            else None
        )
        if self._publisher is None:
            await self._fenced_transition(
                active.run_id,
                expected="publishing",
                new_state="needs_human",
                summary="GitHubPublisher not configured",
            )
            return {"run_id": active.run_id, "state": "needs_human"}, None

        outcome = await self._publisher.publish_run(
            repo=active.repo,
            base_branch=active.base_branch,
            base_sha=active.base_sha,
            head_branch=active.branch,
            issue_number=active.issue_number,
            run_id=active.run_id,
            pr_title=active.title,
            pr_summary=(
                "Automated CoDAF delivery of a request made in chat."
                if is_chat_issue(active.issue_number)
                else f"Automated CoDAF delivery for issue #{active.issue_number}."
            ),
            origin_bare_path=origin_bare,
            bundle_path=bundle_path,
            expected_bundle_sha256=expected_sha,
            ticket_paths=active.ticket_paths,
            factory_allowed_paths=active.factory_allowed_paths,
            **({"blocked": blocked} if blocked else {}),
        )
        if outcome.status == "no_changes":
            await self._fenced_transition(
                active.run_id,
                expected="publishing",
                new_state="needs_human",
                summary=NO_CHANGES_SUMMARY,
            )
            return {"run_id": active.run_id, "state": "needs_human", "no_changes": True}, outcome
        if outcome.status == "in_review":
            await self._fenced_transition(
                active.run_id,
                expected="publishing",
                new_state="in_review",
                pr_number=outcome.pr_number,
                pr_url=outcome.pr_url,
                summary=f"Opened PR #{outcome.pr_number}",
            )
            # #313: the first update's summary (RunView.updates): the worker's done / you
            # (untrusted) and the matters the app read from the bundle it checked
            done, you = worker_summary(update_summary)
            await self._insert_worker_event(active, "pr_updated", {
                "pr": {"number": outcome.pr_number, "url": outcome.pr_url},
                "update": update_view(
                    datetime.now(UTC), done, you, getattr(outcome, "matters", ())
                ),
            })
            if active.track is not None:
                task = asyncio.create_task(
                    self._record_evidence_pack(
                        active,
                        bundle_path=bundle_path,
                        expected_sha=expected_sha,
                        origin_bare=origin_bare,
                        pr_url=outcome.pr_url,
                    ),
                    name=f"{EVIDENCE_TASK_PREFIX}{active.run_id}",
                )
                self._evidence_tasks.add(task)
                task.add_done_callback(self._evidence_tasks.discard)
            return {
                "run_id": active.run_id,
                "state": "in_review",
                "pr_number": outcome.pr_number,
                "pr_url": outcome.pr_url,
            }, outcome

        reason_text = "; ".join(outcome.reasons) or "BundleChecker rejected bundle"
        await self._fenced_transition(
            active.run_id,
            expected="publishing",
            new_state="needs_human",
            summary=reason_text,
        )
        return (
            {"run_id": active.run_id, "state": "needs_human", "reasons": list(outcome.reasons)},
            outcome,
        )

    async def _insert_worker_event(
        self, active: _ActiveExecution, kind: str, data: dict[str, Any]
    ) -> None:
        """One fenced ``worker`` event on the run; a failure is logged, never raised."""
        try:
            if not await self._require_live_lease():
                return
            async with acquire_connection(self._conn) as db:
                await db.execute(
                    """
                    INSERT INTO codaf.events
                      (team_id, launched_by, factory_id, run_id, source, type, data)
                    SELECT %s, %s, %s, %s, 'worker', %s, %s::jsonb
                    FROM codaf.leader l WHERE l.id = 1 AND l.epoch = %s
                    """,
                    (active.team_id, active.launched_by, active.factory_id, active.run_id, kind,
                     json.dumps(data, ensure_ascii=True), self._epoch),
                )
        except Exception:
            logger.exception("Could not record %s for %s", kind, active.run_id)

    async def _fenced_transition(
        self,
        run_id: str,
        *,
        expected: str,
        new_state: str,
        summary: str | None = None,
        exit_code: int | None = None,
        pr_number: int | None = None,
        pr_url: str | None = None,
    ) -> bool:
        if not await self._require_live_lease():
            return False
        terminal = new_state in {"in_review", "done", "needs_human", "failed", "cancelled"}
        async with acquire_connection(self._conn) as db:
            cur = await db.execute(
                """
                UPDATE codaf.runs r
                SET state = %s,
                    fencing_epoch = %s,
                    summary = COALESCE(%s, r.summary),
                    exit_code = COALESCE(%s, r.exit_code),
                    pr_number = COALESCE(%s, r.pr_number),
                    pr_url = COALESCE(%s, r.pr_url),
                    ended_at = CASE WHEN %s THEN NOW() ELSE r.ended_at END,
                    last_event_at = NOW()
                FROM codaf.leader l
                WHERE r.run_id = %s
                  AND r.state = %s
                  AND l.id = 1
                  AND l.epoch = %s
                RETURNING r.run_id
                """,
                (
                    new_state,
                    self._epoch,
                    summary,
                    exit_code,
                    pr_number,
                    pr_url,
                    terminal,
                    run_id,
                    expected,
                    self._epoch,
                ),
            )
            return (await cur.fetchone()) is not None

    async def detect_stalls(self) -> list[str]:
        """Flag stalled running runs -> needs_human; SUSPENDED during PAUSED_AUTH."""
        if not await self._require_live_lease():
            return []
        auth_state = await self.broker.auth_state()
        if auth_state == "PAUSED_AUTH":
            return []

        async with acquire_connection(self._conn) as db:
            cur = await db.execute(
                """
                UPDATE codaf.runs r
                SET state = 'needs_human',
                    fencing_epoch = %s,
                    summary = 'Run exceeded stall window without observable events',
                    last_event_at = NOW()
                FROM codaf.leader l
                WHERE r.state = 'running'
                  AND r.last_event_at < NOW() - make_interval(secs => %s)
                  AND l.id = 1
                  AND l.epoch = %s
                RETURNING r.run_id
                """,
                (self._epoch, self.stall_window_seconds, self._epoch),
            )
            return [str(r[0]) for r in await cur.fetchall()]

    def prune_old_run_folders(self, retention_days: int = DEFAULT_RUN_RETENTION_DAYS) -> list[Path]:
        """Remove local run folders older than retention_days."""
        if self.runs_root is None or not self.runs_root.exists():
            return []
        cutoff = time.time() - retention_days * 86400
        removed: list[Path] = []
        for child in self.runs_root.iterdir():
            if child.is_dir() and child.stat().st_mtime < cutoff:
                shutil.rmtree(child, ignore_errors=True)
                removed.append(child)
        return removed

    async def tick(self) -> dict[str, Any]:
        """Execute one deterministic fenced worker cycle (halts immediately if lease dropped)."""
        if not await self._require_live_lease():
            self._holds = {}  # #302: a pass that never ran holds nothing
            return {"status": "lease_lost"}
        await self.write_heartbeat()
        if self._interrupted_pending:
            # Raises until it succeeds, so nothing dispatches next to an orphan (#267)
            await self._fail_interrupted_runs()
        if self.paused:
            return {"status": "paused", "epoch": self._epoch}
        claimed = await self.claim_intake_items()
        await self.prepare_reusable_sandboxes()
        reconciled = await self.reconcile_active_runs()
        await self._chats.tick()  # #313: push, close and re-attach the open chats
        await self._messages.tick()  # #314: the workers' reach, delivered, the latest reply
        resumed = await self.resume_answered_runs() + await self.resume_decided_runs()
        dispatched = await self.dispatch_queued_runs()
        stalled = await self.detect_stalls()
        reaped: list[str] = []
        if self._reap_due():
            try:
                reaped = await self.reap_sandboxes()
            except Exception:
                logger.exception("Sandbox reaper failed; retrying next interval")
        if self._pr_check_due():
            try:
                await self.track_pull_requests()
            except Exception:
                logger.exception("PR check failed; retrying next interval")
        pruned = self.prune_old_run_folders()
        return {
            "status": "ok",
            "epoch": self._epoch,
            "claimed_intake": claimed,
            "reconciled_runs": reconciled,
            "resumed_runs": resumed,
            "dispatched_runs": dispatched,
            "stalled_runs": stalled,
            "reaped_sandboxes": reaped,
            "pruned_folders": len(pruned),
        }


async def _build_evidence_pack(
    active: _ActiveExecution,
    origin: Path,
    bundle_path: Path,
    expected_sha: str,
    pr_url: str | None,
) -> dict[str, Any]:
    """The pack's event payload, built in a killable child (``codaf.evidence.runner``) in a
    fresh dir under the run's local folder, which is removed afterwards."""
    assert active.track is not None
    active.run_folder.mkdir(parents=True, exist_ok=True)
    holder = Path(tempfile.mkdtemp(prefix="evidence_", dir=active.run_folder))
    try:
        return await build_evidence_in_subprocess(
            EvidenceSpec(
                origin_bare_path=origin,
                bundle_path=bundle_path,
                expected_bundle_sha256=expected_sha,
                base_sha=active.base_sha,
                branch=active.branch,
                work_dir=holder / "work",
                track=active.track,
                run_id=active.run_id,
                repo=active.repo,
                pr_url=pr_url,
                partner_name=active.partner_name,
                tps_ticket=active.tps_ticket,
            )
        )
    finally:
        shutil.rmtree(holder, ignore_errors=True)


def _failed_evidence(
    active: _ActiveExecution, template: Any, pr_url: str | None, reason: str
) -> dict[str, Any]:
    return {
        "version": 1,
        "status": "failed",
        "reason": reason[:300],
        "track": template.track.value,
        "title": template.title,
        "programme": template.programme,
        "run_id": active.run_id,
        "repo": active.repo,
        "pr_url": pr_url,
        "stored_in": None,
    }


async def _todays_run_spend(db: Any, factory_id: str) -> tuple[float, float]:
    """Gate #5: today's run spend, this factory's and every factory's. A run the owner deleted
    still counts (``codaf.run_deletions``, #266), so a delete never lifts the daily cap. A run
    whose chat is open (or closed today) counts whatever day it started (#313): its chat's spend
    is added to its ``usd_spent``."""
    cur = await db.execute(
        """
        SELECT
          COALESCE(SUM(usd_spent) FILTER (WHERE factory_id = %s), 0),
          COALESCE(SUM(usd_spent), 0)
        FROM (
            SELECT r.factory_id, r.usd_spent, r.started_at,
                   c.state IN ('open', 'closing')
                   OR c.closed_at >= date_trunc('day', NOW()) AS chatting
            FROM codaf.runs r LEFT JOIN codaf.run_chats c ON c.run_id = r.run_id
            UNION ALL
            SELECT factory_id, usd_spent, started_at, FALSE FROM codaf.run_deletions
        ) spent
        WHERE started_at >= date_trunc('day', NOW()) OR chatting
        """,
        (factory_id,),
    )
    row = await cur.fetchone()
    assert row is not None
    return float(row[0]), float(row[1])


async def _done_tickets(db: Any, factory_id: str) -> set[int]:
    """The factory's tickets with a done run: the dependencies they satisfy. A deleted done run
    still satisfies its dependents (#266)."""
    cur = await db.execute(
        """
        SELECT issue_number FROM codaf.runs WHERE factory_id = %s AND state = 'done'
        UNION
        SELECT issue_number FROM codaf.run_deletions WHERE factory_id = %s AND state = 'done'
        """,
        (factory_id, factory_id),
    )
    return {int(r[0]) for r in await cur.fetchall()}


async def _agent_summary(db: Any, run_id: str) -> str | None:
    cur = await db.execute(
        """
        SELECT data ->> 'summary' FROM codaf.events
        WHERE run_id = %s AND type = 'run_results' AND source = 'run_folder'
        ORDER BY event_id DESC LIMIT 1
        """,
        (run_id,),
    )
    row = await cur.fetchone()
    return str(row[0])[:2000] if row and row[0] else None


def _launch_failure_summary(exc: BaseException) -> str:
    reason = getattr(exc, "failure_reason", None)
    prefix = f"{reason}: " if isinstance(reason, str) and reason else ""
    return f"Launch failed: {prefix}{exc}"[:2000]


def _parse_result_json(path: Path) -> dict[str, Any] | None:
    """result.json is hostile input: only a JSON object is accepted."""
    try:
        data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, ValueError, RecursionError):
        return None
    return data if isinstance(data, dict) else None


def _safe_int(value: object, default: int | None = None) -> int | None:
    """An agent-supplied exit code as a bounded int, or ``default``."""
    if isinstance(value, bool) or not isinstance(value, int | str):
        return default
    try:
        number = int(value)
    except ValueError:
        return default
    return number if -(2**31) <= number < 2**31 else default
