"""TDD tests for single-schema codaf Postgres migrations and explicit App-SP grant SQL."""

from __future__ import annotations

import psycopg
import pytest

from codaf.db.migrations import EXPECTED_TABLES, grant_app_sp_only_sql, run_migrations


async def test_migrations_create_all_tables_idempotently_on_real_postgres(
    db_conn: psycopg.AsyncConnection,
) -> None:
    # Second run must be completely idempotent
    await run_migrations(db_conn)

    cur = await db_conn.execute(
        """
        SELECT table_name
        FROM information_schema.tables
        WHERE table_schema = 'codaf'
        ORDER BY table_name
        """
    )
    rows = await cur.fetchall()
    actual = {r[0] for r in rows}
    assert EXPECTED_TABLES.issubset(actual)

    # Single-row codaf.leader is seeded with id=1, epoch=0
    cur = await db_conn.execute("SELECT id, epoch FROM codaf.leader")
    leader_rows = await cur.fetchall()
    assert leader_rows == [(1, 0)]

    # Reject inserting a second row into codaf.leader (CHECK id = 1)
    with pytest.raises(psycopg.errors.CheckViolation):
        await db_conn.execute("INSERT INTO codaf.leader (id, epoch) VALUES (2, 0)")


async def test_preferences_partial_unique_index_and_scope_check(
    db_conn: psycopg.AsyncConnection,
) -> None:
    # CHECK ((scope = 'global') = (factory_id IS NULL)) enforced
    with pytest.raises(psycopg.errors.CheckViolation):
        await db_conn.execute(
            """
            INSERT INTO codaf.preferences
              (pref_id, team_id, owner, scope, factory_id, pref_key, value_text, raw_signal,
               status, source_type, created_by)
            VALUES
              ('p-bad', 't1', 'u1', 'global', 'f1', 'style', 'concise', 'raw',
               'active', 'human', 'u1')
            """
        )

    # Two global active rows with same pref_key collide (NULLS NOT DISTINCT works on PG 16.2!)
    await db_conn.execute(
        """
        INSERT INTO codaf.preferences
          (pref_id, team_id, owner, scope, factory_id, pref_key, value_text, raw_signal,
           status, source_type, created_by)
        VALUES
          ('p1', 't1', 'u1', 'global', NULL, 'style', 'concise', 'be concise',
           'active', 'human', 'u1')
        """
    )
    with pytest.raises(psycopg.errors.UniqueViolation):
        await db_conn.execute(
            """
            INSERT INTO codaf.preferences
              (pref_id, team_id, owner, scope, factory_id, pref_key, value_text, raw_signal,
               status, source_type, created_by)
            VALUES
              ('p2', 't1', 'u1', 'global', NULL, 'style', 'verbose', 'be verbose',
               'active', 'human', 'u1')
            """
        )

    # Quarantined suggestion for the SAME key coexists cleanly alongside active row!
    await db_conn.execute(
        """
        INSERT INTO codaf.preferences
          (pref_id, team_id, owner, scope, factory_id, pref_key, value_text, raw_signal,
           status, source_type, created_by)
        VALUES
          ('p3', 't1', 'u1', 'global', NULL, 'style', 'terse', 'prefer terse',
           'quarantined', 'human', 'u1')
        """
    )


def test_grant_app_sp_only_sql_revokes_public_and_validates_identifier() -> None:
    sql = grant_app_sp_only_sql("app_codaf_sp")
    assert "REVOKE ALL ON SCHEMA codaf FROM PUBLIC" in sql
    assert 'GRANT USAGE ON SCHEMA codaf TO "app_codaf_sp"' in sql
    expected_dml = (
        'GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA codaf TO "app_codaf_sp"'
    )
    assert expected_dml in sql

    with pytest.raises(ValueError, match="identifier"):
        grant_app_sp_only_sql("bad; DROP TABLE codaf.runs;")
