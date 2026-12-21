"""Single source of truth for enqueuing an approved ticket's run (Path A + browser approve)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any, Literal

import psycopg

# Must match the partial unique index uq_codaf_runs_one_active_per_ticket (db/migrations.py)
ACTIVE_RUN_STATES: tuple[str, ...] = (
    "queued",
    "dispatched",
    "running",
    "publishing",
    "awaiting_input",
)

LaunchStatus = Literal["queued_for_gate", "needs_approval", "ticket_not_found"]

_ACTIVE_RUN_SQL = """
    SELECT run_id, state FROM codaf.runs
    WHERE factory_id = %s AND issue_number = %s AND state = ANY(%s::text[])
    LIMIT 1
"""


@dataclass(frozen=True, slots=True)
class LaunchResult:
    status: LaunchStatus
    run_id: str | None = None
    run_state: str | None = None
    already_active: bool = False

    @property
    def queued(self) -> bool:
        """True only when this call inserted a new queued run."""
        return self.run_id is not None and not self.already_active

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "run_id": self.run_id,
            "run_state": self.run_state,
            "already_active": self.already_active,
        }


async def _active_run(
    conn: psycopg.AsyncConnection, factory_id: str, issue_number: int
) -> tuple[str, str] | None:
    cur = await conn.execute(_ACTIVE_RUN_SQL, (factory_id, issue_number, list(ACTIVE_RUN_STATES)))
    row = await cur.fetchone()
    return (str(row[0]), str(row[1])) if row is not None else None


async def enqueue_approved_ticket_run(
    conn: psycopg.AsyncConnection,
    *,
    factory_id: str,
    issue_number: int,
    launched_by: str,
) -> LaunchResult:
    """Queue a run for an approved ticket, or return the run that is already active.

    The ticket must exist and its approval must still cover the current body
    (`approved_by` set and `approved_body_hash == body_hash`); otherwise nothing is inserted.
    The insert relies on `uq_codaf_runs_one_active_per_ticket`, so concurrent callers converge
    on one active run. Callers wake the worker after their transaction commits.
    """
    cur = await conn.execute(
        """
        SELECT t.approved_by, t.body_hash, t.approved_body_hash, t.team_id,
               COALESCE(NULLIF(f.config->>'execution_target', ''), 'sandbox'), t.intent
        FROM codaf.tickets t
        LEFT JOIN codaf.factories f ON f.factory_id = t.factory_id
        WHERE t.factory_id = %s AND t.issue_number = %s
        """,
        (factory_id, issue_number),
    )
    ticket = await cur.fetchone()
    if ticket is None:
        return LaunchResult(status="ticket_not_found")
    approved_by, body_hash, approved_body_hash, team_id, target, intent = ticket
    if not approved_by or body_hash != approved_body_hash:
        return LaunchResult(status="needs_approval")

    active = await _active_run(conn, factory_id, issue_number)
    if active is not None:
        return LaunchResult(
            status="queued_for_gate", run_id=active[0], run_state=active[1], already_active=True
        )

    ins = await conn.execute(
        """
        INSERT INTO codaf.runs
          (run_id, team_id, launched_by, factory_id, issue_number,
           attempt, target, base_sha, intent, state)
        VALUES (
            %s, %s, %s, %s, %s,
            (SELECT COALESCE(MAX(attempt), 0) + 1
             FROM codaf.runs
             WHERE factory_id = %s AND issue_number = %s),
            %s, 'HEAD', %s, 'queued'
        )
        ON CONFLICT DO NOTHING
        RETURNING run_id
        """,
        (
            f"run_{uuid.uuid4().hex[:12]}",
            str(team_id),
            launched_by,
            factory_id,
            issue_number,
            factory_id,
            issue_number,
            str(target),
            intent,  # #221: the run keeps the ask it was approved with (a chat ticket's intent)
        ),
    )
    inserted = await ins.fetchone()
    if inserted is not None:
        return LaunchResult(status="queued_for_gate", run_id=str(inserted[0]), run_state="queued")

    # A concurrent launch won the partial unique index; report the real active run
    active = await _active_run(conn, factory_id, issue_number)
    if active is None:
        return LaunchResult(status="queued_for_gate")
    return LaunchResult(
        status="queued_for_gate", run_id=active[0], run_state=active[1], already_active=True
    )


def wake_worker(worker: Any) -> None:
    """Nudge the worker loop (if one is attached) to evaluate newly queued runs."""
    if worker is not None and hasattr(worker, "wake"):
        worker.wake()
