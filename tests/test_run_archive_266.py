"""TDD (#266): archive, restore and delete finished runs, through the real app and Postgres.

A run's attempt chain is every run of its ticket (retries, approve-and-resume, relaunches): the
three routes move it as one unit, so no attempt is left on the Floor without the others.
"""

from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
from typing import Any

import httpx
import psycopg
import pytest

import codaf.worker.loop as loop_mod
from codaf.auth.middleware import issue_csrf_token
from codaf.db.leader import WORKER_ADVISORY_LOCK_KEY, PostgresLeaderLease
from codaf.execution.sandbox import SandboxTarget
from codaf.protocols import FakeCredentialBroker
from codaf.source_tree.tree import EvidenceTreeError
from codaf.worker.loop import FactoryWorker, _done_tickets, _todays_run_spend
from test_floorplan_views_198 import (
    BASE_URL,
    OWNER,
    _answer,
    _app,
    _attempt,
    _blocked_command,
    _by_id,
    _event,
    _factory,
    _json,
    _post,
    _run,
    _ticket,
)
from test_worker_publish_145 import _committing_agent, _Rig, _seed, _worker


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


async def test_a_run_still_going_or_with_an_attempt_still_going_cannot_be_archived(
    db_conn: psycopg.AsyncConnection,
) -> None:
    await _chain(db_conn)
    await _run(db_conn, "run-3", state="queued", attempt=3)
    app = _app(db_conn)

    itself = await _post(app, "/api/runs/run-3/archive")
    sibling = await _post(app, "/api/runs/run-1/archive")

    assert (itself.status_code, itself.json()["detail"]) == (409, "Cancel the run first.")
    assert (sibling.status_code, sibling.json()["detail"]) == (
        409, "Attempt 3 of this run is still going. Cancel it first.")
    assert _by_id(await _json(app, "/api/floor"))["run-1"]["can_archive"] is False
    cur = await db_conn.execute("SELECT count(*) FROM codaf.runs WHERE archived_at IS NOT NULL")
    assert await cur.fetchone() == (0,)


async def test_the_routes_are_owner_scoped(db_conn: psycopg.AsyncConnection) -> None:
    await _chain(db_conn)
    # Every attempt must be the owner's, or the chain is not the owner's to move
    await db_conn.execute(
        "UPDATE codaf.runs SET launched_by = 'someone-else' WHERE run_id = 'run-2'")
    app = _app(db_conn)

    assert _by_id(await _json(app, "/api/floor"))["run-1"]["can_archive"] is False
    for resp in (
        await _post(app, "/api/runs/run-1/archive"),
        await _post(app, "/api/runs/run-1/restore"),
        await _delete(app, "/api/runs/run-1"),
    ):
        assert (resp.status_code, resp.json()["detail"]) == (404, "Run not found")


async def test_restoring_brings_the_whole_chain_back_to_the_floor(
    db_conn: psycopg.AsyncConnection,
) -> None:
    await _chain(db_conn)
    app = _app(db_conn)
    assert (await _post(app, "/api/runs/run-1/archive")).status_code == 200

    resp = await _post(app, "/api/runs/run-2/restore")

    assert resp.status_code == 200, resp.text
    assert resp.json() == {"run_ids": ["run-1", "run-2"], "archived_at": None}
    floor = _by_id(await _json(app, "/api/floor"))
    assert sorted(floor) == ["run-1", "run-2", "run-live"]
    assert floor["run-2"]["needs_you"]["reason"] == "stopped" and floor["run-2"]["can_retry"]
    # Idempotent: restoring a chain on the Floor changes nothing
    assert (await _post(app, "/api/runs/run-1/restore")).json() == resp.json()
    cur = await db_conn.execute(
        "SELECT run_id FROM codaf.events WHERE type = 'run_restored' ORDER BY run_id")
    assert await cur.fetchall() == [("run-1",), ("run-2",)]


async def _run_ids_left(db: psycopg.AsyncConnection) -> set[str]:
    """Every run id any codaf table still names (but the audit rows), read from the catalog so
    a table added later is checked too."""
    cur = await db.execute(
        """
        SELECT table_name, column_name, data_type FROM information_schema.columns
        WHERE table_schema = 'codaf' AND table_name <> 'run_deletions'
          AND (column_name = 'run_id' OR column_name LIKE '%\\_run\\_id'
               OR column_name = 'run_ids')
        """
    )
    columns = await cur.fetchall()
    assert len(columns) >= 9  # the run-naming columns of today's schema
    left: set[str] = set()
    for table, column, data_type in columns:
        value = f"unnest({column})" if data_type == "ARRAY" else column
        cur = await db.execute(f"SELECT {value} FROM codaf.{table}")  # noqa: S608 (catalog names)
        left |= {str(r[0]) for r in await cur.fetchall() if r[0] is not None}
    return left


async def _dependents(db: psycopg.AsyncConnection) -> None:
    """One row of every kind that hangs off a run, for the chain and for run-live."""
    await _ticket(db, 7, "check the User-Agent")
    for run_id in ("run-1", "run-2", "run-live"):
        await _event(db, run_id, "run_folder", "run_results",
                     {"judge_flags": [{"tool": "Read", "blocked": False}]})
        await _attempt(db, run_id, state="result_ready", deleted=True)
    await db.execute(
        """
        INSERT INTO codaf.judge_flag_dismissals
          (results_event_id, run_id, team_id, launched_by, factory_id)
        SELECT event_id, run_id, 't1', %s, 'f1' FROM codaf.events WHERE run_id = 'run-1'
        """,
        (OWNER,),
    )
    await _answer(db, "run-1")
    await _blocked_command(db, "run-1", "git push --force")
    await db.execute(
        "UPDATE codaf.run_approval_requests SET status = 'approved', consumed_by_run_id = 'run-2'")
    await db.execute(
        """
        INSERT INTO codaf.llm_calls (team_id, launched_by, factory_id, run_id, mode, model)
        VALUES ('t1', %s, 'f1', 'run-2', 'worker', 'claude')
        """,
        (OWNER,),
    )
    await db.execute(
        """
        INSERT INTO codaf.intake (team_id, launched_by, factory_id, source, body, run_ids)
        VALUES ('t1', %s, 'f1', 'main_agent', '{}', ARRAY['run-1', 'run-live'])
        """,
        (OWNER,),
    )
    await db.execute("UPDATE codaf.runs SET usd_spent = 1.25 WHERE run_id = 'run-1'")


async def test_deleting_an_archived_chain_removes_its_rows_for_good_with_an_audit_record(
    db_conn: psycopg.AsyncConnection,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    await _chain(db_conn)
    await _dependents(db_conn)
    app = _app(db_conn)
    assert (await _post(app, "/api/runs/run-1/archive")).status_code == 200
    seq = _by_id(await _json(app, "/api/floor"))["run-live"]["seq"]

    async def no_network(*_a: Any, **_k: Any) -> None:
        raise AssertionError("delete never calls out: not GitHub, not the workspace")

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", no_network)
    with caplog.at_level(logging.INFO, logger="codaf.audit"):
        resp = await _delete(app, "/api/runs/run-2")

    assert resp.status_code == 200, resp.text
    reply = resp.json()
    assert reply["run_ids"] == ["run-1", "run-2"]
    # Every row of the chain is gone; run-live keeps all of its rows
    assert await _run_ids_left(db_conn) == {"run-live"}
    cur = await db_conn.execute("SELECT count(*) FROM codaf.events WHERE run_id = 'run-live'")
    assert await cur.fetchone() == (1,)
    cur = await db_conn.execute("SELECT count(*) FROM codaf.tickets")
    assert await cur.fetchone() == (1,)  # the ticket is not a run row
    cur = await db_conn.execute(
        "SELECT run_id, deleted_by, state, usd_spent FROM codaf.run_deletions ORDER BY run_id")
    assert [(r[0], r[1], r[2], float(r[3])) for r in await cur.fetchall()] == [
        ("run-1", OWNER, "failed", 1.25), ("run-2", OWNER, "needs_human", 0.0)]
    logged = [json.loads(r.getMessage()) for r in caplog.records if r.name == "codaf.audit"]
    [audit] = [r for r in logged if r.get("audit_event") == "run_deleted"]
    assert (audit["actor"], audit["details"]["run_ids"]) == (OWNER, ["run-1", "run-2"])
    view = await _json(app, "/api/floor")
    assert view["archived_total"] == 0
    assert _by_id(view)["run-live"]["seq"] == seq  # bay numbers stay put
    # Idempotent: a repeat finds the audit record and answers the same; an unknown run is 404
    assert (await _delete(app, "/api/runs/run-1")).json() == reply
    assert (await _delete(app, "/api/runs/nope")).status_code == 404


class _Worker:
    """The in-process worker: the leader, or on standby while another instance leads."""

    def __init__(self, *, is_leader: bool = True, busy: frozenset[str] = frozenset()) -> None:
        self.is_leader = is_leader
        self.busy = busy

    def busy_run_ids(self) -> frozenset[str]:
        return self.busy


async def test_delete_refuses_while_the_chain_is_shown_or_a_writer_may_remain(
    db_conn: psycopg.AsyncConnection,
) -> None:
    await _chain(db_conn)
    app = _app(db_conn)

    async def detail() -> tuple[int, str]:
        resp = await _delete(app, "/api/runs/run-1")
        return resp.status_code, resp.json()["detail"]

    assert await detail() == (409, "Archive the run first.")
    assert (await _post(app, "/api/runs/run-1/archive")).status_code == 200
    await _run(db_conn, "run-3", state="queued", attempt=3)  # a relaunch after the archive
    assert await detail() == (409, "Attempt 3 of this run is still going. Cancel it first.")
    await db_conn.execute("DELETE FROM codaf.runs WHERE run_id = 'run-3'")
    await _attempt(db_conn, "run-1", state="result_ready")  # its Sandbox is not deleted yet
    assert await detail() == (409, "This run's Sandbox isn't deleted yet. The worker deletes "
                              "it while you're signed in with a code: try again in a few minutes.")
    await db_conn.execute("UPDATE codaf.sandbox_attempts SET deleted_at = NOW()")
    app.state.worker = _Worker(busy=frozenset({"run-2"}))  # its evidence pack, say
    assert await detail() == (409, "The worker is still finishing this run. Try again in a minute.")
    # A standby instance cannot see what the leading one is still writing
    app.state.worker = _Worker(is_leader=False)
    assert await detail() == (409, "The app is restarting. Try again in a minute.")
    cur = await db_conn.execute("SELECT count(*) FROM codaf.runs")
    assert await cur.fetchone() == (3,)


async def test_the_worker_reports_a_run_busy_until_it_stops_writing_to_it(
    pg_dsn: str, db_conn: psycopg.AsyncConnection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    release = asyncio.Event()

    async def stalled(*_a: object) -> dict[str, Any]:
        await release.wait()
        raise EvidenceTreeError("evidence build timed out")

    monkeypatch.setattr(loop_mod, "_build_evidence_pack", stalled)
    await _seed(db_conn, track="mcpm")
    rig = _Rig(tmp_path)
    rig.agent = _committing_agent(rig)
    worker = await _worker(pg_dsn, db_conn, rig, tmp_path)
    while_dispatching: list[frozenset[str]] = []
    create = SandboxTarget.create

    async def spy(self: SandboxTarget, **kwargs: Any) -> Any:
        while_dispatching.append(worker.busy_run_ids())
        return await create(self, **kwargs)

    monkeypatch.setattr(SandboxTarget, "create", spy)
    try:
        assert worker.busy_run_ids() == frozenset()
        await worker.tick()
        assert while_dispatching == [{"run_p1"}]  # before its Sandbox is even recorded
        assert worker.busy_run_ids() == {"run_p1"}  # executing
        await asyncio.wait({a.task for a in worker._active.values()}, timeout=10)
        await worker.tick()  # in review: its evidence pack is still building
        assert worker.busy_run_ids() == {"run_p1"}
        release.set()
        await asyncio.gather(*worker._evidence_tasks)
        assert worker.busy_run_ids() == frozenset()
    finally:
        release.set()
        await worker.stop()


async def test_a_pr_check_records_nothing_for_a_run_deleted_while_github_answered(
    pg_dsn: str, db_conn: psycopg.AsyncConnection
) -> None:
    await _factory(db_conn)
    await _run(db_conn, "run-41", state="in_review", issue_number=41, pr_number=41,
               pr_url="https://github.com/acme/conn/pull/41")

    class DeletedMeanwhile:
        async def pull_request_state(self, repo: str, number: int) -> str:
            await db_conn.execute("DELETE FROM codaf.runs WHERE run_id = 'run-41'")
            return "merged"

    worker = FactoryWorker(conn=db_conn, lease=PostgresLeaderLease(pg_dsn),
                           broker=FakeCredentialBroker(), publisher=DeletedMeanwhile())
    await worker.start_leader(WORKER_ADVISORY_LOCK_KEY)
    try:
        await worker.track_pull_requests()
    finally:
        await worker.stop()

    cur = await db_conn.execute("SELECT count(*) FROM codaf.events")
    assert await cur.fetchone() == (0,)


async def test_a_delete_changes_neither_todays_spend_nor_the_tickets_a_done_run_satisfied(
    db_conn: psycopg.AsyncConnection,
) -> None:
    await _factory(db_conn)
    await _factory(db_conn, "f2", "acme/other")
    await _run(db_conn, "run-done", state="done", issue_number=5)
    await _run(db_conn, "run-f2", state="failed", factory_id="f2", issue_number=9)
    await db_conn.execute("UPDATE codaf.runs SET usd_spent = 1.25 WHERE run_id = 'run-done'")
    await db_conn.execute("UPDATE codaf.runs SET usd_spent = 0.5 WHERE run_id = 'run-f2'")
    before = (await _todays_run_spend(db_conn, "f1"), await _done_tickets(db_conn, "f1"))
    app = _app(db_conn)
    for run_id in ("run-done", "run-f2"):
        assert (await _post(app, f"/api/runs/{run_id}/archive")).status_code == 200
        assert (await _delete(app, f"/api/runs/{run_id}")).status_code == 200

    after = (await _todays_run_spend(db_conn, "f1"), await _done_tickets(db_conn, "f1"))

    assert before == after == ((1.25, 1.75), {5})


async def test_an_archived_run_is_restored_before_it_is_retried(
    db_conn: psycopg.AsyncConnection,
) -> None:
    await _chain(db_conn)
    app = _app(db_conn)
    assert (await _post(app, "/api/runs/run-2/archive")).status_code == 200

    resp = await _post(app, "/api/runs/run-2/retry")

    assert (resp.status_code, resp.json()["detail"]) == (409, "Restore the run first.")
    cur = await db_conn.execute("SELECT count(*) FROM codaf.runs WHERE issue_number = 7")
    assert await cur.fetchone() == (2,)


async def test_a_retry_waits_for_an_archive_in_progress_and_then_refuses(
    pg_dsn: str, db_conn: psycopg.AsyncConnection
) -> None:
    await _chain(db_conn)
    app = _app(db_conn)
    async with await psycopg.AsyncConnection.connect(pg_dsn) as archiving:
        # The archive route's lock on the chain, held while it archives
        await archiving.execute(
            "SELECT 1 FROM codaf.runs WHERE issue_number = 7 FOR UPDATE")
        retry = asyncio.create_task(_post(app, "/api/runs/run-2/retry"))
        await asyncio.sleep(0.3)
        await archiving.execute("UPDATE codaf.runs SET archived_at = NOW() WHERE issue_number = 7")
        await archiving.commit()
        resp = await retry

    assert (resp.status_code, resp.json()["detail"]) == (409, "Restore the run first.")
    cur = await db_conn.execute("SELECT count(*) FROM codaf.runs WHERE issue_number = 7")
    assert await cur.fetchone() == (2,)


async def test_a_run_being_cancelled_stays_busy_until_its_last_write(
    pg_dsn: str, db_conn: psycopg.AsyncConnection
) -> None:
    worker = FactoryWorker(conn=db_conn, lease=PostgresLeaderLease(pg_dsn),
                           broker=FakeCredentialBroker())
    seen: list[frozenset[str]] = []

    class Target:
        async def cancel(self, _handle: object) -> None:
            seen.append(worker.busy_run_ids())

    async def record_attempt(_target: object, **_kw: object) -> None:
        seen.append(worker.busy_run_ids())

    async def sleeping() -> None:
        await asyncio.sleep(60)

    task = asyncio.create_task(sleeping())
    worker._active["run-1"] = type("Active", (), {"task": task, "target": Target(),
                                                  "handle": None})()
    worker._record_attempt = record_attempt  # type: ignore[method-assign]

    assert await worker.cancel_active_run("run-1") is True

    assert seen == [{"run-1"}, {"run-1"}] and worker.busy_run_ids() == frozenset()


async def test_the_attention_queue_leaves_archived_runs_out(
    db_conn: psycopg.AsyncConnection,
) -> None:
    await _chain(db_conn)
    app = _app(db_conn)
    assert (await _post(app, "/api/runs/run-1/archive")).status_code == 200

    items = (await _json(app, "/api/attention"))["items"]

    assert [i["id"] for i in items if i["kind"] == "needs_human"] == []


async def test_the_archive_pages_by_bay_number(
    db_conn: psycopg.AsyncConnection, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("codaf.api.floor_views.ARCHIVE_PAGE", 1)
    await _chain(db_conn)
    app = _app(db_conn)
    assert (await _post(app, "/api/runs/run-1/archive")).status_code == 200

    first = await _json(app, "/api/floor/archive")
    second = await _json(app, f"/api/floor/archive?cursor={first['cursor']}")

    assert [r["run_id"] for r in first["runs"]] == ["run-2"] and first["total"] == 2
    assert [r["run_id"] for r in second["runs"]] == ["run-1"] and second["cursor"] is None
