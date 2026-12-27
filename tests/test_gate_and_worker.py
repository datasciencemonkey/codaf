"""TDD tests for TOCTOU-safe 6-check Gate, fenced FactoryWorker, and Attention Queue API."""

from __future__ import annotations

import httpx
import psycopg

from codaf.app import create_main_app
from codaf.auth.middleware import issue_csrf_token
from codaf.config import load_settings
from codaf.db.leader import WORKER_ADVISORY_LOCK_KEY, PostgresLeaderLease
from codaf.db.repos import FactoryConfig, FactoryRepo, RunEventRepo
from codaf.gate.evaluator import (
    GateContext,
    GateEvaluator,
    TicketGateInput,
    paths_overlap,
)
from codaf.protocols import FakeCredentialBroker
from codaf.worker.loop import FactoryWorker


def test_glob_path_overlap_and_shared_manifest_policy() -> None:
    assert paths_overlap(["backend/codaf/gate/"], ["backend/codaf/gate/eval.py"]) is True
    assert paths_overlap(["src/**/*.py"], ["src/a/b.py"]) is True
    assert paths_overlap(["backend/a.py"], ["frontend/b.ts"]) is False
    assert paths_overlap(["pyproject.toml"], ["pyproject.toml"]) is True


async def test_six_check_gate_enforces_toctou_deps_overlap_concurrency_spend_and_runway() -> None:
    gate = GateEvaluator()
    base_ticket = TicketGateInput(
        factory_id="f1",
        issue_number=10,
        body_hash="hash-v1",
        paths=["backend/a.py"],
        depends_on=[1],
        est_usd=5.0,
        approved_by="owner-1",
        approved_body_hash="hash-v1",
        approved_paths=["backend/a.py"],
        approved_depends_on=[1],
    )
    base_ctx = GateContext(
        factory_max_concurrency=4,
        industry_max_concurrency=10,
        active_factory_runs=0,
        active_industry_runs=0,
        active_ticket_paths=[],
        factory_today_spend_usd=0.0,
        industry_today_spend_usd=0.0,
        factory_daily_cap_usd=25.0,
        industry_daily_cap_usd=50.0,
        wall_clock_limit_seconds=14400,
        remaining_auth_ttl_seconds=20000,
        satisfied_dependencies={1},
    )

    assert gate.evaluate(base_ticket, base_ctx).allowed is True

    # 1. TOCTOU: issue body edited after approval -> REJECTED!
    edited = base_ticket.model_copy(update={"body_hash": "hash-v2-edited"})
    d1 = gate.evaluate(edited, base_ctx)
    assert d1.allowed is False and d1.failed_check == "human_approval"

    # 2. Unsatisfied dependency -> REJECTED!
    d2 = gate.evaluate(base_ticket, base_ctx.model_copy(update={"satisfied_dependencies": set()}))
    assert d2.allowed is False and d2.failed_check == "dependencies"

    # 3. File overlap -> REJECTED!
    d3 = gate.evaluate(
        base_ticket,
        base_ctx.model_copy(update={"active_ticket_paths": [["backend/"]]}),
    )
    assert d3.allowed is False and d3.failed_check == "file_overlap"

    # 4. Factory or industry concurrency cap -> REJECTED at max_concurrency active!
    for busy in ({"active_factory_runs": 4}, {"active_industry_runs": 10}):
        d4 = gate.evaluate(base_ticket, base_ctx.model_copy(update=busy))
        assert d4.allowed is False and d4.failed_check == "concurrency", busy

    # 5. Spend cap -> REJECTED!
    d5 = gate.evaluate(
        base_ticket,
        base_ctx.model_copy(update={"factory_today_spend_usd": 22.0}),
    )
    assert d5.allowed is False and d5.failed_check == "spend_cap"

    # 6. Auth runway < wall_clock_limit -> REJECTED!
    d6 = gate.evaluate(
        base_ticket,
        base_ctx.model_copy(update={"remaining_auth_ttl_seconds": 3600}),
    )
    assert d6.allowed is False and d6.failed_check == "auth_runway"


async def test_fenced_worker_suspends_stall_in_paused_auth_and_attention_api(
    pg_dsn: str,
    db_conn: psycopg.AsyncConnection,
) -> None:
    await FactoryRepo(db_conn).upsert_factory(
        factory_id="f1",
        team_id="t1",
        launched_by="owner-42",
        owner="owner-42",
        name="CoDAF",
        config=FactoryConfig(intent="Build CoDAF", repo="datasciencemonkey/codaf"),
    )
    runs = RunEventRepo(db_conn)

    # Start worker while PAUSED_AUTH -> it SUSPENDS stall detection on the sandbox run
    lease = PostgresLeaderLease(pg_dsn)
    paused_broker = FakeCredentialBroker(remaining_ttl_seconds=0, state="PAUSED_AUTH")
    worker = FactoryWorker(
        conn=db_conn,
        lease=lease,
        broker=paused_broker,
        worker_id="w1",
        stall_window_seconds=1800,
    )
    await worker.start_leader(WORKER_ADVISORY_LOCK_KEY)
    # A stale sandbox run of this leader (one left by an earlier worker fails at start, #267)
    await runs.create_run(
        run_id="run-stale-sbx",
        team_id="t1",
        launched_by="owner-42",
        factory_id="f1",
        issue_number=2,
        target="sandbox",
        base_sha="abc123",
    )
    await db_conn.execute(
        "UPDATE codaf.runs SET state = 'running', "
        "last_event_at = NOW() - INTERVAL '2 hours' WHERE run_id = 'run-stale-sbx'"
    )
    try:
        await worker.tick()
        cur = await db_conn.execute("SELECT run_id, state FROM codaf.runs ORDER BY run_id")
        states = dict(await cur.fetchall())
        assert states["run-stale-sbx"] == "running"  # stall suspended in PAUSED_AUTH!

        # Once auth is RUNNING again, stall detection moves run-stale-sbx -> needs_human
        worker.broker = FakeCredentialBroker(remaining_ttl_seconds=20000, state="RUNNING")
        await worker.tick()
        cur2 = await db_conn.execute("SELECT state FROM codaf.runs WHERE run_id = 'run-stale-sbx'")
        row2 = await cur2.fetchone()
        assert row2 is not None and row2[0] == "needs_human"

        # Attention Queue API surfaces needs_human run and allows owner approval + pause/resume
        settings = load_settings({"CODAF_DEV_MODE": "true", "CODAF_DEVELOPER_MODE": "true",
                                  "CODAF_OWNER_USER": "owner-42"})
        app = create_main_app(
            settings=settings,
            broker=worker.broker,
        )
        app.state.db_conn = db_conn
        app.state.worker = worker
        assert "attention" in app.state.mounted_routers

        csrf = issue_csrf_token(settings.csrf_secret, settings.owner_user)
        headers = {
            "X-Forwarded-User": "owner-42",
            "Origin": "http://localhost:8000",
            "X-CoDAF-CSRF": csrf,
        }
        transport = httpx.ASGITransport(app=app, client=("203.0.113.5", 44444))
        async with httpx.AsyncClient(transport=transport, base_url="http://localhost:8000") as c:
            att = await c.get("/api/attention", headers=headers)
            assert att.status_code == 200
            items = att.json()["items"]
            assert any(i["kind"] == "needs_human" and i["run_id"] == "run-stale-sbx" for i in items)

            p = await c.post("/api/worker/pause", headers=headers)
            assert p.status_code == 200 and p.json()["paused"] is True
            ws = await c.get("/api/worker/status", headers=headers)
            assert ws.status_code == 200 and ws.json()["paused"] is True
            worker.wake_event.clear()
            r = await c.post("/api/worker/resume", headers=headers)
            assert r.status_code == 200 and r.json()["paused"] is False
            assert worker.wake_event.is_set()  # #302: the runs it held start now

            # TOCTOU ticket approval: empty body (422), stale body_hash/paths (409),
            # exact reviewed hash+paths succeeds (200)
            await db_conn.execute(
                """
                INSERT INTO codaf.tickets
                  (factory_id, issue_number, team_id, launched_by, title,
                   body_hash, paths, depends_on)
                VALUES ('f1', 77, 't1', 'owner-42', 'Harden API',
                        'hash-v1', ARRAY['backend/**'], ARRAY[12])
                """
            )
            att2 = await c.get("/api/attention", headers=headers)
            t_items = [i for i in att2.json()["items"] if i["kind"] == "ticket_approval"]
            assert any(
                i["issue_number"] == 77
                and i["body_hash"] == "hash-v1"
                and i["paths"] == ["backend/**"]
                and i["depends_on"] == [12]
                for i in t_items
            )

            no_body = await c.post("/api/tickets/f1/77/approve", headers=headers)
            assert no_body.status_code == 422

            stale = await c.post(
                "/api/tickets/f1/77/approve",
                json={
                    "expected_body_hash": "hash-stale",
                    "expected_paths": ["backend/**"],
                    "expected_depends_on": [12],
                },
                headers=headers,
            )
            assert stale.status_code == 409

            stale_paths = await c.post(
                "/api/tickets/f1/77/approve",
                json={
                    "expected_body_hash": "hash-v1",
                    "expected_paths": ["other/**"],
                },
                headers=headers,
            )
            assert stale_paths.status_code == 409

            ok = await c.post(
                "/api/tickets/f1/77/approve",
                json={
                    "expected_body_hash": "hash-v1",
                    "expected_paths": ["backend/**"],
                    "expected_depends_on": [12],
                },
                headers=headers,
            )
            assert ok.status_code == 200
            assert ok.json()["approved_body_hash"] == "hash-v1"
            assert ok.json()["approved_paths"] == ["backend/**"]
            assert ok.json()["approved_depends_on"] == [12]
    finally:
        await worker.stop()


async def test_queued_runs_naming_the_removed_in_app_target_fail_with_the_fix(
    pg_dsn: str,
    db_conn: psycopg.AsyncConnection,
) -> None:
    """#205: a factory saved as in_app (raw JSON, as stored before) and an in_app run copied by a
    retry after the factory was re-saved as sandbox both fail, so neither holds the queue."""
    await db_conn.execute(
        """
        INSERT INTO codaf.factories (factory_id, team_id, launched_by, owner, name, config)
        VALUES ('f-old', 't1', 'owner-42', 'owner-42', 'Old',
                '{"intent": "x", "repo": "o/r", "execution_target": "in_app"}'::jsonb),
               ('f-new', 't1', 'owner-42', 'owner-42', 'New',
                '{"intent": "x", "repo": "o/r", "execution_target": "sandbox"}'::jsonb)
        """
    )
    runs = RunEventRepo(db_conn)
    for run_id, factory_id in (("run-old", "f-old"), ("run-retry", "f-new")):
        await runs.create_run(
            run_id=run_id,
            team_id="t1",
            launched_by="owner-42",
            factory_id=factory_id,
            issue_number=1,
            target="in_app",
            base_sha="abc123",
        )
    asked: list[str] = []
    worker = FactoryWorker(
        conn=db_conn,
        lease=PostgresLeaderLease(pg_dsn),
        broker=FakeCredentialBroker(remaining_ttl_seconds=20000, state="RUNNING"),
        target_resolver=lambda name, _factory: asked.append(name),
    )
    await worker.start_leader(WORKER_ADVISORY_LOCK_KEY)
    try:
        assert (await worker.tick())["status"] == "ok"
        cur = await db_conn.execute("SELECT state, summary FROM codaf.runs ORDER BY run_id")
        rows = await cur.fetchall()
        assert [state for state, _ in rows] == ["failed", "failed"]
        assert all("in_app" in s and "sandbox" in s for _, s in rows)
        assert asked == []
    finally:
        await worker.stop()
