"""TDD (#266): archive, restore and delete finished runs, through the real app and Postgres.

A run's attempt chain is every run of its ticket (retries, approve-and-resume, relaunches): the
three routes move it as one unit, so no attempt is left on the Floor without the others.
"""

from __future__ import annotations

from typing import Any

import httpx
import psycopg

from codaf.auth.middleware import issue_csrf_token
from test_floorplan_views_198 import (
    BASE_URL,
    OWNER,
    _app,
    _by_id,
    _event,
    _factory,
    _json,
    _post,
    _run,
)


async def _delete(app: Any, path: str) -> httpx.Response:
    headers = {
        "X-Forwarded-User": OWNER,
        "Origin": BASE_URL,
        "X-CoDAF-CSRF": issue_csrf_token(app.state.settings.csrf_secret, OWNER),
    }
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, client=("203.0.113.5", 44444)), base_url=BASE_URL
    ) as client:
        return await client.delete(path, headers=headers)


async def _chain(db: psycopg.AsyncConnection) -> None:
    """Ticket 7 failed, was retried and stopped again; ticket 8 is still running."""
    await _factory(db)
    await _run(db, "run-1", state="failed", attempt=1, minutes_ago=30)
    await _run(db, "run-2", state="needs_human", attempt=2, minutes_ago=20)
    await db.execute("UPDATE codaf.runs SET parent_run_id = 'run-1' WHERE run_id = 'run-2'")
    await _run(db, "run-live", issue_number=8, minutes_ago=10)


async def test_archiving_a_finished_run_moves_its_whole_attempt_chain_to_the_archive(
    db_conn: psycopg.AsyncConnection,
) -> None:
    await _chain(db_conn)
    app = _app(db_conn)
    before = _by_id(await _json(app, "/api/floor"))
    assert before["run-1"]["can_archive"] is True and before["run-live"]["can_archive"] is False
    assert before["run-1"]["chain_run_ids"] == ["run-1", "run-2"]

    resp = await _post(app, "/api/runs/run-1/archive")

    assert resp.status_code == 200, resp.text
    reply = resp.json()
    assert reply["run_ids"] == ["run-1", "run-2"] and reply["archived_at"] is not None
    floor = await _json(app, "/api/floor")
    assert [r["run_id"] for r in floor["runs"]] == ["run-live"]
    assert floor["archived_total"] == 2
    assert [(r["needs_you"], r["working"]) for r in floor["repos"]] == [(0, 1)]
    archive = await _json(app, "/api/floor/archive")
    assert [r["run_id"] for r in archive["runs"]] == ["run-2", "run-1"]
    assert (archive["total"], archive["cursor"]) == (2, None)
    stopped = archive["runs"][0]
    assert stopped["archived_at"] == reply["archived_at"]
    # Archived, it needs nothing from the owner and is restored, not retried
    assert (stopped["needs_you"], stopped["can_retry"], stopped["can_archive"]) == (
        None, False, False)
    # Idempotent: archiving again (from the other attempt) keeps the first time
    again = await _post(app, "/api/runs/run-2/archive")
    assert again.status_code == 200 and again.json() == reply
    cur = await db_conn.execute(
        "SELECT run_id FROM codaf.events WHERE type = 'run_archived' ORDER BY run_id")
    assert await cur.fetchall() == [("run-1",), ("run-2",)]
