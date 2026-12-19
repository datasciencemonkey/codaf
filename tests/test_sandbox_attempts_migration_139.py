"""TDD (#139): migration 151 records every Sandbox this install creates (spec §7.1 reaper)."""

from __future__ import annotations

import psycopg
import pytest

from codaf.db.migrations import VERSIONED_MIGRATIONS, migration_block_owner


def test_sandbox_attempts_migration_sits_in_the_issue_5_block() -> None:
    versions = {v: name for v, name, _ in VERSIONED_MIGRATIONS}
    assert versions[151] == "sandbox_attempts"
    assert migration_block_owner(151) == 5


async def test_sandbox_attempts_table_shape(db_conn: psycopg.AsyncConnection) -> None:
    cur = await db_conn.execute(
        """
        SELECT column_name FROM information_schema.columns
        WHERE table_schema = 'codaf' AND table_name = 'sandbox_attempts'
        """
    )
    cols = {r[0] for r in await cur.fetchall()}
    assert {
        "sandbox_id",
        "sandbox_name",
        "run_id",
        "attempt_id",
        "team_id",
        "launched_by",
        "factory_id",
        "created_with",
        "state",
        "failure_reason",
        "created_at",
        "prepared_at",
        "launched_at",
        "result_at",
        "ended_at",
        "deleted_at",
        "updated_at",
    } <= cols


async def test_sandbox_attempts_rejects_unknown_states_and_duplicate_ids(
    db_conn: psycopg.AsyncConnection,
) -> None:
    insert = """
        INSERT INTO codaf.sandbox_attempts
          (sandbox_id, sandbox_name, run_id, attempt_id, team_id, launched_by, factory_id, state)
        VALUES (%s, 'pf-run-r1', 'r1', 'a1', 't', 'u', 'f', %s)
    """
    await db_conn.execute(insert, ("sbx-1", "created"))
    with pytest.raises(psycopg.errors.CheckViolation):
        await db_conn.execute(insert, ("sbx-2", "exploded"))
    with pytest.raises(psycopg.errors.UniqueViolation):
        await db_conn.execute(insert, ("sbx-1", "created"))
