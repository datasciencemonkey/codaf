"""Auto-registered archive, restore and delete of finished runs (#266).

* ``POST /api/runs/{run_id}/archive`` → ``RunArchiveReply``: off the Floor, onto the Archive page
* ``POST /api/runs/{run_id}/restore`` → ``RunArchiveReply``: back on the Floor
* ``DELETE /api/runs/{run_id}`` → ``RunDeleteReply``: an archived chain's PartyFact rows, for good

**The attempt chain moves as one unit.** A run's chain is every run of its ticket
(``factory_id``, ``issue_number``): retry and approve-and-resume add attempt + 1 with a
``parent_run_id``, and a relaunch of the same ticket adds the next attempt number too. The Floor
already reads them as one sequence (only the newest attempt needs you or can be retried), so
archiving any attempt archives them all, and restore brings them all back: no attempt is ever left
on the Floor without the others (a stopped parent without its retry, say). Delete takes the whole
archived chain too, so no attempt points at a parent or an approval that is gone.

**Delete** removes only rows in Lakebase, in one transaction, dependents first: judge-flag
dismissals, approval requests, owner answers, LLM call rows, Sandbox attempts, events, the run ids
in ``codaf.intake.run_ids``, then the runs. It never calls GitHub (the PR stays) or the workspace
(the Omni transcript and the run folder stay), and leaves the ticket. One ``codaf.run_deletions``
row per run is the audit record (run, owner, time), with what must keep counting: the bay
numbers, Gate #5's daily spend and the tickets a done run satisfied. The log gets a
``run_deleted`` security audit line too. It refuses while a writer may remain: a run of the chain
not archived, a Sandbox of the chain not yet deleted (the reaper deletes only recorded Sandboxes,
so its row must stay until then), a run the worker is still dispatching, executing, cancelling or
building an evidence pack for (``FactoryWorker.busy_run_ids``), or any run at all while this
instance's worker is on standby (it cannot see the leader's). A repeat answers from the audit rows.
Retry locks the run it retries (``FOR UPDATE``), so it waits for an archive in progress and then
refuses the archived run.

**Archiving closes an open chat first (#313):** the run's worker chat is asked to close (the
worker makes the final push and stops that run's worker on its next tick), and the run is
archived at once.

Owner-scoped: every run of the chain must be the owner's (``launched_by``; else 404), and the
trust boundary checks owner, JWKS, Origin and CSRF on every one of these writes. Idempotent:
archiving an archived chain keeps its first ``archived_at``; restoring a chain on the Floor
changes nothing. Each change logs one ``human`` event per run, like cancel and retry.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from fastapi import APIRouter, HTTPException, Request

from codaf.api.views import RunArchiveReply, RunDeleteReply
from codaf.db.pool import request_db_connection
from codaf.observability import emit_security_audit
from codaf.worker.chats import ARCHIVED, request_close

MOUNTED_WHEN = "developer_mode"  # #373: these routes do not exist in the validation app
router = APIRouter(tags=["runs"])

# Finished: shipped (in_review, done), stopped (needs_human, closed_unmerged), cancelled, failed.
# Every other state is one the cancel route accepts, so the refusal always says what to do.
ARCHIVABLE_STATES = frozenset(
    {"in_review", "done", "needs_human", "closed_unmerged", "cancelled", "failed"}
)
CANCEL_FIRST = "Cancel the run first."
ARCHIVE_FIRST = "Archive the run first."
WORKER_STILL_WRITING = "The worker is still finishing this run. Try again in a minute."
# A standby instance (another one holds the worker lock, as while a deploy overlaps) cannot see
# what the leading worker is still writing
WORKER_ELSEWHERE = "The app is restarting. Try again in a minute."
SANDBOX_NOT_DELETED = (
    "This run's Sandbox isn't deleted yet. The worker deletes it while you're signed in with a"
    " code: try again in a few minutes."
)
# Dependents first; `{ids}` is the chain's run ids
_DELETE_SQL = (
    "DELETE FROM codaf.judge_flag_dismissals WHERE run_id = ANY(%(ids)s::text[])",
    "DELETE FROM codaf.run_approval_requests WHERE run_id = ANY(%(ids)s::text[])",
    "DELETE FROM codaf.messages WHERE run_id = ANY(%(ids)s::text[])",
    "DELETE FROM codaf.llm_calls WHERE run_id = ANY(%(ids)s::text[])",
    "DELETE FROM codaf.sandbox_attempts WHERE run_id = ANY(%(ids)s::text[])",
    "DELETE FROM codaf.events WHERE run_id = ANY(%(ids)s::text[])",
    """
    UPDATE codaf.intake
    SET run_ids = ARRAY(SELECT x FROM unnest(run_ids) x WHERE x <> ALL(%(ids)s::text[]))
    WHERE run_ids && %(ids)s::text[]
    """,
    "DELETE FROM codaf.runs WHERE run_id = ANY(%(ids)s::text[])",
)


@dataclass(frozen=True, slots=True)
class _Attempt:
    run_id: str
    attempt: int
    state: str
    team_id: str
    factory_id: str
    archived_at: datetime | None
    launched_by: str


async def _chain(conn: Any, run_id: str, owner: str) -> list[_Attempt]:
    """The run's attempt chain, oldest first, each row locked until the transaction ends (a
    concurrent archive, restore, delete or retry waits). Empty unless every attempt is the
    owner's: a chain is moved whole or not at all."""
    cur = await conn.execute(
        """
        SELECT r.run_id, r.attempt, r.state, r.team_id, r.factory_id, r.archived_at,
               r.launched_by
        FROM codaf.runs r
        JOIN codaf.runs me ON me.factory_id = r.factory_id AND me.issue_number = r.issue_number
        WHERE me.run_id = %s
        ORDER BY r.attempt, r.run_id
        FOR UPDATE OF r
        """,
        (run_id,),
    )
    chain = [
        _Attempt(str(r[0]), int(r[1]), str(r[2]), str(r[3]), str(r[4]), r[5], str(r[6]))
        for r in await cur.fetchall()
    ]
    return chain if all(a.launched_by == owner for a in chain) else []


def _owner(request: Request) -> str:
    return str(request.scope["state"]["owner_user"])


def _not_found() -> HTTPException:
    return HTTPException(status_code=404, detail="Run not found")


async def _log(conn: Any, owner: str, moved: list[_Attempt], kind: str) -> None:
    for a in moved:
        await conn.execute(
            """
            INSERT INTO codaf.events
              (team_id, launched_by, factory_id, run_id, source, type, data)
            VALUES (%s, %s, %s, %s, 'human', %s, '{}'::jsonb)
            """,
            (a.team_id, owner, a.factory_id, a.run_id, kind),
        )


@router.post("/api/runs/{run_id}/archive", response_model=RunArchiveReply)
async def archive_run(run_id: str, request: Request) -> RunArchiveReply:
    owner = _owner(request)
    async with request_db_connection(request) as conn:
        assert conn is not None
        async with conn.transaction():
            chain = await _chain(conn, run_id, owner)
            if not chain:
                raise _not_found()
            going = [a for a in chain if a.state not in ARCHIVABLE_STATES]
            if any(a.run_id == run_id for a in going):
                raise HTTPException(status_code=409, detail=CANCEL_FIRST)
            if going:
                raise HTTPException(
                    status_code=409,
                    detail=f"Attempt {going[0].attempt} of this run is still going. Cancel it "
                    "first.",
                )
            closing = await request_close(conn, [a.run_id for a in chain], ARCHIVED)
            cur = await conn.execute(
                """
                UPDATE codaf.runs SET archived_at = NOW()
                WHERE run_id = ANY(%s::text[]) AND archived_at IS NULL
                RETURNING run_id
                """,
                ([a.run_id for a in chain],),
            )
            moved = {str(r[0]) for r in await cur.fetchall()}
            await _log(conn, owner, [a for a in chain if a.run_id in moved], "run_archived")
            cur = await conn.execute(
                "SELECT archived_at FROM codaf.runs WHERE run_id = %s", (run_id,)
            )
            row = await cur.fetchone()
    assert row is not None
    if closing:
        _wake(request)
    return RunArchiveReply(
        run_ids=[a.run_id for a in chain], archived_at=row[0].isoformat()
    )


def _wake(request: Request) -> None:
    wake = getattr(getattr(request.app.state, "worker", None), "wake", None)
    if callable(wake):
        wake()


@router.post("/api/runs/{run_id}/restore", response_model=RunArchiveReply)
async def restore_run(run_id: str, request: Request) -> RunArchiveReply:
    owner = _owner(request)
    async with request_db_connection(request) as conn:
        assert conn is not None
        async with conn.transaction():
            chain = await _chain(conn, run_id, owner)
            if not chain:
                raise _not_found()
            cur = await conn.execute(
                """
                UPDATE codaf.runs SET archived_at = NULL
                WHERE run_id = ANY(%s::text[]) AND archived_at IS NOT NULL
                RETURNING run_id
                """,
                ([a.run_id for a in chain],),
            )
            moved = {str(r[0]) for r in await cur.fetchall()}
            await _log(conn, owner, [a for a in chain if a.run_id in moved], "run_restored")
    return RunArchiveReply(run_ids=[a.run_id for a in chain], archived_at=None)


def _worker_refusal(request: Request, run_ids: list[str]) -> str | None:
    """Why the in-process worker may still write to these runs, or None."""
    worker = getattr(request.app.state, "worker", None)
    if worker is None:
        return None  # no worker in this app (tests, tools): nothing writes
    if not getattr(worker, "is_leader", False):
        return WORKER_ELSEWHERE
    busy = getattr(worker, "busy_run_ids", None)
    if callable(busy) and not busy().isdisjoint(run_ids):
        return WORKER_STILL_WRITING
    return None


async def _deleted(conn: Any, run_id: str, owner: str) -> RunDeleteReply | None:
    """The reply of the owner's earlier delete of this run's chain, from its audit rows."""
    cur = await conn.execute(
        """
        SELECT d.run_id, d.deleted_at
        FROM codaf.run_deletions d
        JOIN codaf.run_deletions me
          ON me.factory_id = d.factory_id AND me.issue_number = d.issue_number
         AND me.deleted_at = d.deleted_at
        WHERE me.run_id = %s AND me.deleted_by = %s
        ORDER BY d.attempt, d.run_id
        """,
        (run_id, owner),
    )
    rows = await cur.fetchall()
    if not rows:
        return None
    return RunDeleteReply(run_ids=[str(r[0]) for r in rows], deleted_at=rows[0][1].isoformat())


@router.delete("/api/runs/{run_id}", response_model=RunDeleteReply)
async def delete_run(run_id: str, request: Request) -> RunDeleteReply:
    owner = _owner(request)
    async with request_db_connection(request) as conn:
        assert conn is not None
        async with conn.transaction():
            chain = await _chain(conn, run_id, owner)
            if not chain:
                replay = await _deleted(conn, run_id, owner)
                if replay is None:
                    raise _not_found()
                return replay
            ids = [a.run_id for a in chain]
            shown = [a for a in chain if a.archived_at is None]
            if any(a.run_id == run_id for a in shown):
                raise HTTPException(status_code=409, detail=ARCHIVE_FIRST)
            if shown:
                # A relaunch after the archive: finished, archive it; still going, cancel it
                going = shown[0].state not in ARCHIVABLE_STATES
                raise HTTPException(
                    status_code=409,
                    detail=f"Attempt {shown[0].attempt} of this run "
                    + ("is still going. Cancel it first." if going
                       else "isn't archived. Archive it first."),
                )
            refusal = _worker_refusal(request, ids)
            if refusal is not None:
                raise HTTPException(status_code=409, detail=refusal)
            cur = await conn.execute(
                """
                SELECT 1 FROM codaf.sandbox_attempts
                WHERE run_id = ANY(%s::text[]) AND deleted_at IS NULL
                  -- #290: an ended attempt in a reusable Sandbox, which is never deleted
                  AND NOT (reusable AND ended_at IS NOT NULL)
                LIMIT 1
                """,
                (ids,),
            )
            if await cur.fetchone() is not None:
                raise HTTPException(status_code=409, detail=SANDBOX_NOT_DELETED)
            cur = await conn.execute(
                """
                INSERT INTO codaf.run_deletions
                  (run_id, team_id, launched_by, factory_id, issue_number, attempt, state,
                   usd_spent, started_at, deleted_by)
                SELECT run_id, team_id, launched_by, factory_id, issue_number, attempt, state,
                       usd_spent, started_at, %s
                FROM codaf.runs WHERE run_id = ANY(%s::text[])
                RETURNING deleted_at
                """,
                (owner, ids),
            )
            deleted_at = (await cur.fetchall())[0][0]
            for statement in _DELETE_SQL:
                await conn.execute(statement, {"ids": ids})
    emit_security_audit(
        "run_deleted",
        actor=owner,
        details={"run_ids": ids, "factory_id": chain[0].factory_id},
    )
    return RunDeleteReply(run_ids=ids, deleted_at=deleted_at.isoformat())
