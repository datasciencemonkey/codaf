"""Auto-registered archive, restore and delete of finished runs (#266).

* ``POST /api/runs/{run_id}/archive`` → ``RunArchiveReply``: off the Floor, onto the Archive page
* ``POST /api/runs/{run_id}/restore`` → ``RunArchiveReply``: back on the Floor

**The attempt chain moves as one unit.** A run's chain is every run of its ticket
(``factory_id``, ``issue_number``): retry and approve-and-resume add attempt + 1 with a
``parent_run_id``, and a relaunch of the same ticket adds the next attempt number too. The Floor
already reads them as one sequence (only the newest attempt needs you or can be retried), so
archiving any attempt archives them all, and restore brings them all back: no attempt is ever left
on the Floor without the others (a stopped parent without its retry, say).

Owner-scoped: the run must be the owner's (``launched_by``), and the trust boundary checks owner,
JWKS, Origin and CSRF on every one of these writes. Idempotent: archiving an archived chain keeps
its first ``archived_at``; restoring a chain on the Floor changes nothing. Each change logs one
``human`` event per run, like cancel and retry.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from fastapi import APIRouter, HTTPException, Request

from codaf.api.views import RunArchiveReply
from codaf.db.pool import request_db_connection

router = APIRouter(tags=["runs"])

# Finished: shipped (in_review, done), stopped (needs_human, closed_unmerged), cancelled, failed.
# Every other state is one the cancel route accepts, so the refusal always says what to do.
ARCHIVABLE_STATES = frozenset(
    {"in_review", "done", "needs_human", "closed_unmerged", "cancelled", "failed"}
)
CANCEL_FIRST = "Cancel the run first."


@dataclass(frozen=True, slots=True)
class _Attempt:
    run_id: str
    attempt: int
    state: str
    team_id: str
    factory_id: str
    archived_at: datetime | None


async def _chain(conn: Any, run_id: str, owner: str) -> list[_Attempt]:
    """The owner's run's attempt chain, oldest first, each row locked until the transaction ends
    (a concurrent archive, restore or delete waits). Empty when the run is not the owner's."""
    cur = await conn.execute(
        """
        SELECT r.run_id, r.attempt, r.state, r.team_id, r.factory_id, r.archived_at
        FROM codaf.runs r
        JOIN codaf.runs me ON me.factory_id = r.factory_id AND me.issue_number = r.issue_number
        WHERE me.run_id = %s AND me.launched_by = %s
        ORDER BY r.attempt, r.run_id
        FOR UPDATE OF r
        """,
        (run_id, owner),
    )
    return [
        _Attempt(str(r[0]), int(r[1]), str(r[2]), str(r[3]), str(r[4]), r[5])
        for r in await cur.fetchall()
    ]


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
    return RunArchiveReply(
        run_ids=[a.run_id for a in chain], archived_at=row[0].isoformat()
    )
