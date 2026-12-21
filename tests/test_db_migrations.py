"""TDD tests for single-schema codaf Postgres migrations and explicit App-SP grant SQL."""

from __future__ import annotations

import json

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


async def test_migration_185_backfills_github_url_repos_as_owner_name(
    db_conn: psycopg.AsyncConnection,
) -> None:
    # #282 / #278 item 2: factories saved before FactoryConfig normalised the repo
    from codaf.db.migrations import MIGRATION_V185_SQL, VERSIONED_MIGRATIONS
    from codaf.github.public_repo import owner_name

    assert (185, "factory_repo_owner_name") in {(v, n) for v, n, _ in VERSIONED_MIGRATIONS}
    repos = [
        "https://github.com/datasciencemonkey/partyfact-live-test",  # the dev factory
        "https://github.com/acme/widgets.git",
        " https://github.com/acme/widgets/ ",
        "github.com/acme/tools",
        "https://github.com/acme/web/tree/main/src",
        "acme/plain",
        "https://gitlab.com/acme/x",
        "https://github.com/acme/x?tab=readme",
        "http://github.com/acme/x",
    ]
    for i, repo in enumerate(repos):
        await db_conn.execute(
            "INSERT INTO codaf.factories (factory_id, team_id, launched_by, owner, name, config) "
            "VALUES (%s, 't', 'u', 'u', 'n', jsonb_build_object('intent', 'x', 'repo', %s::text))",
            (f"f{i}", repo),
        )
    for _ in range(2):  # applied once by run_migrations; a second pass changes nothing
        for stmt in MIGRATION_V185_SQL:
            await db_conn.execute(stmt)
    cur = await db_conn.execute(
        "SELECT config ->> 'repo' FROM codaf.factories ORDER BY substr(factory_id, 2)::int"
    )
    # The same answer as the write path's owner_name, for every shape seen in practice
    assert [r[0] for r in await cur.fetchall()] == [owner_name(r) for r in repos]


async def test_migration_186_drops_mcp_services_from_stored_factory_configs(
    db_conn: psycopg.AsyncConnection,
) -> None:
    # #278 item 3: no worker loads factory MCP services (#259), and #274 took them out of the
    # contract; a config saved before still parses for the worker, and the backfill drops them
    from codaf.db.migrations import MIGRATION_V186_SQL, VERSIONED_MIGRATIONS
    from codaf.db.repos import FactoryConfig

    assert (186, "factory_config_drop_mcp_services") in {(v, n) for v, n, _ in VERSIONED_MIGRATIONS}
    saved = {"intent": "x", "repo": "acme/x", "mcp_services": ["system.ai.genie_one_mcp"]}
    assert FactoryConfig.model_validate(saved).repo == "acme/x"
    await db_conn.execute(
        "INSERT INTO codaf.factories (factory_id, team_id, launched_by, owner, name, config) "
        "VALUES ('f1', 't', 'u', 'u', 'n', %s::jsonb), ('f2', 't', 'u', 'u', 'n', %s::jsonb)",
        (json.dumps(saved), json.dumps({"intent": "y", "repo": "acme/y"})),
    )
    for _ in range(2):  # applied once by run_migrations; a second pass changes nothing
        for stmt in MIGRATION_V186_SQL:
            await db_conn.execute(stmt)
    cur = await db_conn.execute("SELECT config FROM codaf.factories ORDER BY factory_id")
    assert [r[0] for r in await cur.fetchall()] == [
        {"intent": "x", "repo": "acme/x"}, {"intent": "y", "repo": "acme/y"}]
