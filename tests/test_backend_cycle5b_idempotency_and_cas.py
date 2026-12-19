"""TDD tests for Issue #61: versioned migrations, DB constraints, CAS & Idempotency-Key."""

from __future__ import annotations

import asyncio
import json

import httpx
import psycopg
import pytest

from codaf.app import create_main_app
from codaf.auth.middleware import issue_csrf_token
from codaf.config import load_settings
from codaf.db.migrations import run_migrations
from codaf.db.repos import FactoryConfig, FactoryRepo, RunEventRepo
from codaf.db.webauthn_store import PostgresWebAuthnStore
from codaf.protocols import FakeCredentialBroker

BASE_URL = "http://localhost:8000"


async def test_versioned_schema_migrations_and_runs_db_constraints(
    db_conn: psycopg.AsyncConnection,
) -> None:
    await run_migrations(db_conn)
    cur = await db_conn.execute(
        "SELECT version, name FROM codaf.schema_migrations ORDER BY version"
    )
    rows = await cur.fetchall()
    assert len(rows) >= 2
    assert rows[0][0] == 1 and rows[1][0] == 2

    # Idempotent re-run does not fail or duplicate versions
    await run_migrations(db_conn)
    cur2 = await db_conn.execute("SELECT COUNT(*) FROM codaf.schema_migrations")
    cnt = await cur2.fetchone()
    assert cnt is not None and int(cnt[0]) == len(rows)

    # Invalid run state rejected by DB CHECK constraint
    with pytest.raises(psycopg.errors.CheckViolation):
        await db_conn.execute(
            """
            INSERT INTO codaf.runs
              (run_id, team_id, launched_by, factory_id, issue_number, attempt, target, state)
            VALUES ('r-bad-state', 't1', 'owner', 'f1', 99, 1, 'sandbox', 'bogus_state')
            """
        )

    # Duplicate (factory_id, issue_number, attempt) rejected by UNIQUE constraint
    await db_conn.execute(
        """
        INSERT INTO codaf.runs
          (run_id, team_id, launched_by, factory_id, issue_number, attempt, target, state)
        VALUES ('r-u1', 't1', 'owner', 'f1', 50, 1, 'sandbox', 'failed')
        """
    )
    with pytest.raises(psycopg.errors.UniqueViolation):
        await db_conn.execute(
            """
            INSERT INTO codaf.runs
              (run_id, team_id, launched_by, factory_id, issue_number, attempt, target, state)
            VALUES ('r-u2', 't1', 'owner', 'f1', 50, 1, 'sandbox', 'failed')
            """
        )

    # Partial unique index enforces at most ONE active run per (factory_id, issue_number)
    await db_conn.execute(
        """
        INSERT INTO codaf.runs
          (run_id, team_id, launched_by, factory_id, issue_number, attempt, target, state)
        VALUES ('r-act1', 't1', 'owner', 'f1', 51, 1, 'sandbox', 'running')
        """
    )
    with pytest.raises(psycopg.errors.UniqueViolation):
        await db_conn.execute(
            """
            INSERT INTO codaf.runs
              (run_id, team_id, launched_by, factory_id, issue_number, attempt, target, state)
            VALUES ('r-act2', 't1', 'owner', 'f1', 51, 2, 'sandbox', 'queued')
            """
        )


async def test_concurrent_20_retries_create_exactly_one_child_and_emit_event(
    pg_dsn: str,
) -> None:
    from psycopg_pool import AsyncConnectionPool

    pool = AsyncConnectionPool(
        pg_dsn, min_size=4, max_size=24, open=False, kwargs={"autocommit": True}
    )
    async with pool:
        async with pool.connection() as conn:
            await conn.execute("DROP SCHEMA IF EXISTS codaf CASCADE")
            await run_migrations(conn)
            await RunEventRepo(conn).create_run(
                run_id="run-fail-1",
                team_id="t1",
                launched_by="owner-42",
                factory_id="f1",
                issue_number=7,
                target="sandbox",
                base_sha="abc123",
            )
            await conn.execute("UPDATE codaf.runs SET state = 'failed' WHERE run_id = 'run-fail-1'")

        settings = load_settings({"CODAF_DEV_MODE": "true", "CODAF_OWNER_USER": "owner-42"})
        app = create_main_app(
            settings=settings,
            webauthn_store=PostgresWebAuthnStore(pool),
            broker=FakeCredentialBroker(),
        )
        app.state.db_pool = pool
        csrf = issue_csrf_token(settings.csrf_secret, "owner-42")
        hdrs = {
            "X-Forwarded-User": "owner-42",
            "Origin": BASE_URL,
            "X-CoDAF-CSRF": csrf,
        }

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("203.0.113.5", 44444)),
            base_url=BASE_URL,
        ) as client:
            responses = await asyncio.gather(
                *[client.post("/api/runs/run-fail-1/retry", headers=hdrs) for _ in range(20)]
            )

        ok_resps = [r for r in responses if r.status_code == 200]
        conflict_resps = [r for r in responses if r.status_code == 409]
        assert len(ok_resps) == 1
        assert len(conflict_resps) == 19

        async with pool.connection() as conn:
            cur = await conn.execute(
                "SELECT COUNT(*) FROM codaf.runs WHERE parent_run_id = 'run-fail-1'"
            )
            row = await cur.fetchone()
            assert row is not None and int(row[0]) == 1

            ev_cur = await conn.execute(
                "SELECT type FROM codaf.events WHERE factory_id = 'f1' AND type = 'run_retried'"
            )
            assert await ev_cur.fetchone() is not None


async def test_atomic_cancel_answer_and_idempotency_key_replay_and_422_mismatch(
    db_conn: psycopg.AsyncConnection,
) -> None:
    await run_migrations(db_conn)
    await FactoryRepo(db_conn).upsert_factory(
        factory_id="f1",
        team_id="t1",
        launched_by="owner-42",
        owner="owner-42",
        name="F1",
        config=FactoryConfig(intent="test", repo="org/repo"),
    )
    await db_conn.execute(
        """
        INSERT INTO codaf.tickets
          (factory_id, issue_number, team_id, launched_by, title, body_hash)
        VALUES ('f1', 1, 't1', 'owner-42', 'Ticket 1', 'hash-1')
        """
    )
    await RunEventRepo(db_conn).create_run(
        run_id="run-failed",
        team_id="t1",
        launched_by="owner-42",
        factory_id="f1",
        issue_number=2,
        target="sandbox",
        base_sha="abc",
    )
    await db_conn.execute("UPDATE codaf.runs SET state = 'failed' WHERE run_id = 'run-failed'")
    await RunEventRepo(db_conn).create_run(
        run_id="run-await",
        team_id="t1",
        launched_by="owner-42",
        factory_id="f1",
        issue_number=3,
        target="sandbox",
        base_sha="abc",
    )
    await db_conn.execute(
        "UPDATE codaf.runs SET state = 'awaiting_input' WHERE run_id = 'run-await'"
    )

    settings = load_settings({"CODAF_DEV_MODE": "true", "CODAF_OWNER_USER": "owner-42"})
    app = create_main_app(
        settings=settings,
        webauthn_store=PostgresWebAuthnStore(db_conn),
        broker=FakeCredentialBroker(),
    )
    app.state.db_conn = db_conn
    csrf = issue_csrf_token(settings.csrf_secret, "owner-42")
    hdrs = {"X-Forwarded-User": "owner-42", "Origin": BASE_URL, "X-CoDAF-CSRF": csrf}

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, client=("203.0.113.5", 44444)),
        base_url=BASE_URL,
    ) as client:
        # 1. Cancel refuses already-failed run (404)
        c_bad = await client.post("/api/runs/run-failed/cancel", headers=hdrs)
        assert c_bad.status_code == 404

        # 2. Duplicate answer on awaiting_input rejected (409)
        a1 = await client.post(
            "/api/runs/run-await/input", json={"answer": "Use option B"}, headers=hdrs
        )
        assert a1.status_code == 200
        a2 = await client.post(
            "/api/runs/run-await/input", json={"answer": "Second answer"}, headers=hdrs
        )
        assert a2.status_code == 409

        # 3. Idempotency-Key replay on /api/intake (same body -> exact replay; diff body -> 422)
        idem_hdrs = {**hdrs, "Idempotency-Key": "idem-intake-1"}
        i1 = await client.post(
            "/api/intake",
            json={"factory_id": "f1", "body": "Ship feature X"},
            headers=idem_hdrs,
        )
        assert i1.status_code == 200
        i2 = await client.post(
            "/api/intake",
            json={"factory_id": "f1", "body": "Ship feature X"},
            headers=idem_hdrs,
        )
        assert i2.status_code == 200
        assert i2.json()["intake_id"] == i1.json()["intake_id"]

        i_mismatch = await client.post(
            "/api/intake",
            json={"factory_id": "f1", "body": "Different body"},
            headers=idem_hdrs,
        )
        assert i_mismatch.status_code == 422

        # 4. Idempotency-Key replay on ticket approve
        ap_hdrs = {**hdrs, "Idempotency-Key": "idem-approve-1"}
        ap1 = await client.post(
            "/api/tickets/f1/1/approve",
            json={"expected_body_hash": "hash-1"},
            headers=ap_hdrs,
        )
        assert ap1.status_code == 200
        ap2 = await client.post(
            "/api/tickets/f1/1/approve",
            json={"expected_body_hash": "hash-1"},
            headers=ap_hdrs,
        )
        assert ap2.status_code == 200
        assert ap2.json() == ap1.json()


async def test_v2_migration_upgrades_preexisting_duplicate_rows_cleanly(
    db_conn: psycopg.AsyncConnection,
) -> None:
    """B1 regression: pre-v2 DB with duplicate attempt=1 runs & answers upgrades cleanly."""
    from codaf.db.migrations import SCHEMA_SQL

    await db_conn.execute("DROP SCHEMA IF EXISTS codaf CASCADE")
    for stmt in SCHEMA_SQL:
        await db_conn.execute(stmt)
    await db_conn.execute(
        """
        CREATE TABLE IF NOT EXISTS codaf.schema_migrations (
            version INT PRIMARY KEY,
            name TEXT NOT NULL,
            applied_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """
    )
    await db_conn.execute(
        "INSERT INTO codaf.schema_migrations (version, name) VALUES (1, 'core_codaf_schema')"
    )
    # Seed legacy duplicate attempt=1 runs & duplicate active runs & duplicate owner answers
    await db_conn.execute(
        """
        INSERT INTO codaf.runs
          (run_id, team_id, launched_by, factory_id, issue_number, attempt, target, state)
        VALUES
          ('old-1', 't1', 'owner', 'f1', 42, 1, 'sandbox', 'done'),
          ('old-2', 't1', 'owner', 'f1', 42, 1, 'sandbox', 'running'),
          ('old-3', 't1', 'owner', 'f1', 42, 1, 'sandbox', 'running')
        """
    )
    await db_conn.execute(
        """
        INSERT INTO codaf.messages (team_id, launched_by, factory_id, run_id, direction, body)
        VALUES
          ('t1', 'owner', 'f1', 'old-1', 'owner_to_run', 'first'),
          ('t1', 'owner', 'f1', 'old-1', 'owner_to_run', 'duplicate')
        """
    )

    # Running versioned migrations MUST succeed without UniqueViolation
    await run_migrations(db_conn)
    cur = await db_conn.execute(
        "SELECT attempt FROM codaf.runs WHERE factory_id = 'f1' AND issue_number = 42 "
        "ORDER BY attempt"
    )
    assert [int(r[0]) for r in await cur.fetchall()] == [1, 2, 3]
    m_cur = await db_conn.execute(
        "SELECT COUNT(*) FROM codaf.messages WHERE run_id = 'old-1' AND direction = 'owner_to_run'"
    )
    m_row = await m_cur.fetchone()
    assert m_row is not None and int(m_row[0]) == 1


async def test_10_concurrent_intake_posts_with_same_idempotency_key_create_exactly_one_row(
    pg_dsn: str,
) -> None:
    """B4 regression: transactional Idempotency-Key reservation prevents concurrent duplicates."""
    from psycopg_pool import AsyncConnectionPool

    pool = AsyncConnectionPool(
        pg_dsn, min_size=4, max_size=16, open=False, kwargs={"autocommit": True}
    )
    async with pool:
        async with pool.connection() as conn:
            await conn.execute("DROP SCHEMA IF EXISTS codaf CASCADE")
            await run_migrations(conn)

        settings = load_settings({"CODAF_DEV_MODE": "true", "CODAF_OWNER_USER": "owner-42"})
        app = create_main_app(
            settings=settings,
            webauthn_store=PostgresWebAuthnStore(pool),
            broker=FakeCredentialBroker(),
        )
        app.state.db_pool = pool
        csrf = issue_csrf_token(settings.csrf_secret, "owner-42")
        hdrs = {
            "X-Forwarded-User": "owner-42",
            "Origin": BASE_URL,
            "X-CoDAF-CSRF": csrf,
            "Idempotency-Key": "concurrent-intake-key-99",
        }

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("203.0.113.5", 44444)),
            base_url=BASE_URL,
        ) as client:
            resps = await asyncio.gather(
                *[
                    client.post(
                        "/api/intake",
                        json={"factory_id": "f1", "body": "Idempotent payload"},
                        headers=hdrs,
                    )
                    for _ in range(10)
                ]
            )
        assert all(r.status_code == 200 for r in resps)
        ids = {r.json()["intake_id"] for r in resps}
        assert len(ids) == 1

        async with pool.connection() as conn:
            cur = await conn.execute("SELECT COUNT(*) FROM codaf.intake WHERE factory_id = 'f1'")
            row = await cur.fetchone()
            assert row is not None and int(row[0]) == 1


async def test_mcp_approval_execute_and_reject_write_codaf_events(
    db_conn: psycopg.AsyncConnection,
) -> None:
    """B5 regression: MCP write approval execution and rejection both emit codaf.events rows."""
    from codaf.genie.client import GenieOneClient

    await run_migrations(db_conn)

    def _mcp_handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content.decode("utf-8"))
        if body.get("method") == "initialize":
            return httpx.Response(200, json={"jsonrpc": "2.0", "id": body["id"], "result": {}})
        return httpx.Response(
            200, json={"jsonrpc": "2.0", "id": body["id"], "result": {"ok": True}}
        )

    genie = GenieOneClient(
        conn=db_conn,
        workspace_host="https://ws.cloud.databricks.com",
        broker=FakeCredentialBroker(),
        transport=httpx.MockTransport(_mcp_handler),
    )
    q1 = await genie.invoke_tool(
        tool_name="write_metric",
        arguments={"name": "m1"},
        team_id="t1",
        owner_user="owner-42",
        factory_id="f1",
    )
    await genie.approve_and_execute_write(
        approval_id=q1["approval_id"],
        expected_args_sha256=q1["args_sha256"],
        expected_mcp_service="system.ai.genie_one_mcp",
        approver="owner-42",
        fresh_obo_token="fresh-obo",
    )
    q2 = await genie.invoke_tool(
        tool_name="write_metric",
        arguments={"name": "m2"},
        team_id="t1",
        owner_user="owner-42",
        factory_id="f1",
    )
    settings = load_settings({"CODAF_DEV_MODE": "true", "CODAF_OWNER_USER": "owner-42"})
    app = create_main_app(
        settings=settings,
        webauthn_store=PostgresWebAuthnStore(db_conn),
        broker=FakeCredentialBroker(),
    )
    app.state.db_conn = db_conn
    csrf = issue_csrf_token(settings.csrf_secret, "owner-42")
    hdrs = {"X-Forwarded-User": "owner-42", "Origin": BASE_URL, "X-CoDAF-CSRF": csrf}
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, client=("203.0.113.5", 44444)),
        base_url=BASE_URL,
    ) as client:
        rej = await client.post(f"/api/mcp-approvals/{q2['approval_id']}/reject", headers=hdrs)
        assert rej.status_code == 200

    ev_cur = await db_conn.execute(
        "SELECT type FROM codaf.events WHERE type IN ('mcp_write_executed', 'mcp_write_rejected')"
    )
    types = {str(r[0]) for r in await ev_cur.fetchall()}
    assert types == {"mcp_write_executed", "mcp_write_rejected"}
