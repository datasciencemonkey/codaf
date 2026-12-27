"""The validation record on real Postgres (#370): migration 211, then ``validation/record.py``."""

from __future__ import annotations

from typing import Any

import psycopg
import pytest

from codaf.db import migrations
from codaf.db.migrations import EXPECTED_TABLES, VERSIONED_MIGRATIONS, run_migrations

VALIDATION_TABLES = {
    "validations", "validation_cycles", "validation_files", "validation_points",
    "validation_work", "validation_observations", "validation_packages", "validation_alerts",
    "validation_facts", "validation_settings", "validation_leader",
}
INSTALL_LEVEL = {"validation_settings", "validation_leader"}
SHA = "a" * 64
COMMIT = "c" * 40
BY = {"team_id": "default", "launched_by": "owner@example.com"}


async def _insert(conn: psycopg.AsyncConnection, table: str, **values: Any) -> None:
    row = values if table in INSTALL_LEVEL else {**BY, **values}
    marks = ", ".join(["%s"] * len(row))
    await conn.execute(
        f"INSERT INTO codaf.{table} ({', '.join(row)}) VALUES ({marks})",  # noqa: S608
        tuple(row.values()),
    )


GOOD: dict[str, dict[str, Any]] = {
    "validations": {"validation_id": "v9", "partner_name": "Acme", "product_name": "Other"},
    "validation_cycles": {
        "cycle_id": "c9", "validation_id": "v1", "number": 9, "origin": "resubmit",
        "closed_at": "2026-12-01",
    },
    "validation_files": {
        "file_id": "f9", "cycle_id": "c1", "kind": "demo", "name": "demo.mp4", "size_bytes": 1,
        "sha256": "b" * 64, "volume_path": "/Volumes/main/pf/private/f9", "state": "received",
    },
    "validation_points": {
        "point_id": "p9", "cycle_id": "c1", "title": "Reads a table", "source": "partner",
        "state": "confirmed",
    },
    "validation_work": {
        "work_id": "w9", "cycle_id": "c1", "kind": "log_check", "state": "ready",
        "input": '{"target": "other"}',
    },
    "validation_observations": {
        "observation_key": "k9", "cycle_id": "c1", "item_id": "i", "source": "demo",
        "subject": "f1", "observation": "supports", "work_id": "w1", "evidence": "{}",
    },
    "validation_packages": {
        "package_id": "g9", "cycle_id": "c1", "manifest": "{}", "manifest_sha256": SHA,
        "state": "draft",
    },
    "validation_alerts": {
        "alert_key": "a9", "validation_id": "v1", "cycle_id": "c1", "kind": "lapsed",
    },
    "validation_facts": {"cycle_id": "c1", "fact_id": "g", "value": True},
}

CHECK, UNIQUE, FOREIGN = (
    psycopg.errors.CheckViolation,
    psycopg.errors.UniqueViolation,
    psycopg.errors.ForeignKeyViolation,
)

BAD: list[tuple[str, dict[str, Any], type[Exception]]] = [
    ("validations", {"partner_name": " "}, CHECK),
    ("validations", {"partner_name": "x" * 81}, CHECK),
    ("validations", {"product_name": "x" * 121}, CHECK),
    ("validations", {"track": "other", "track_confirmed_at": "2026-12-01"}, CHECK),
    ("validations", {"track": "mcpm"}, CHECK),  # a track is only ever a confirmed one
    ("validations", {"proposed_track": "other"}, CHECK),
    ("validations", {"proposed_track_reason": "x" * 501}, CHECK),
    ("validations", {"expectations": "x" * 8001}, CHECK),
    ("validations", {"expectations_confirmed_at": "2026-12-01"}, CHECK),
    ("validations", {"user_agent_product": "Acme/1.0"}, CHECK),
    ("validations", {"user_agent_product": "Acme\n"}, CHECK),
    ("validations", {"product_name": "Sync"}, UNIQUE),  # both tracks NULL
    ("validation_cycles", {"origin": "other"}, CHECK),
    ("validation_cycles", {"number": 0}, CHECK),
    ("validation_cycles", {"number": 1}, UNIQUE),
    ("validation_cycles", {"closed_at": None}, UNIQUE),  # c1 is still open
    ("validation_cycles", {"checklist": "mcpm@1"}, CHECK),
    ("validation_cycles", {"commit_sha": "main"}, CHECK),
    ("validation_cycles", {"repo": "acme/sync", "source_file_id": "f1"}, CHECK),
    ("validation_cycles", {"source_file_id": "f1"}, FOREIGN),  # f1 belongs to c1
    ("validation_files", {"kind": "other_kind"}, CHECK),
    ("validation_files", {"state": "sent"}, CHECK),
    ("validation_files", {"name": "x" * 256}, CHECK),
    ("validation_files", {"sha256": "zz"}, CHECK),
    ("validation_files", {"size_bytes": -1}, CHECK),
    ("validation_files", {"volume_path": "/Volumes/Main/pf/private/f9"}, CHECK),
    ("validation_files", {"volume_path": "/Volumes/main/pf/private/../outbox/f9"}, CHECK),
    ("validation_files", {"state": "rejected"}, CHECK),  # no reason
    ("validation_files", {"state": "checked"}, CHECK),  # no checked_at
    ("validation_files", {"sha256": SHA}, UNIQUE),
    ("validation_points", {"title": "x" * 201}, CHECK),
    ("validation_points", {"source": "agent"}, CHECK),
    ("validation_points", {"state": "open"}, CHECK),
    ("validation_points", {"evidence_text": "x" * 501}, CHECK),
    ("validation_points", {"start_s": -1}, CHECK),
    ("validation_work", {"kind": "other"}, CHECK),
    ("validation_work", {"state": "paused"}, CHECK),
    ("validation_work", {"state": "waiting"}, CHECK),
    ("validation_work", {"waiting_for": "owner"}, CHECK),
    ("validation_work", {"state": "waiting", "waiting_for": "time"}, CHECK),  # never wakes
    ("validation_work", {"state": "running"}, CHECK),  # no epoch: never reclaimed
    ("validation_work", {"input": '{"target": "live"}'}, UNIQUE),
    ("validation_observations", {"source": "chat"}, CHECK),
    ("validation_observations", {"observation": "verified"}, CHECK),
    ("validation_observations", {"observation_key": "k1"}, UNIQUE),
    ("validation_packages", {"state": "sent"}, CHECK),
    ("validation_packages", {"state": "approved"}, CHECK),
    ("validation_packages", {"state": "written", "approved_at": "2026-12-01"}, CHECK),
    ("validation_packages", {"manifest_sha256": "zz"}, CHECK),
    ("validation_packages", {"outbox_path": "/Volumes/main/pf/Outbox/g9.zip"}, CHECK),
    ("validation_alerts", {"kind": "other"}, CHECK),
    ("validation_alerts", {"alert_key": "a1"}, UNIQUE),
    ("validation_facts", {"value": False}, CHECK),
    ("validation_facts", {"value": False, "reason": " \n"}, CHECK),
    ("validation_facts", {"value": False, "reason": "x" * 1001}, CHECK),
    ("validation_facts", {"fact_id": "f"}, UNIQUE),
    ("validation_settings", {"id": 2}, CHECK),
    ("validation_settings", {"id": 1, "private_volume": "/Volumes/Main/pf/private"}, CHECK),
    ("validation_settings", {"id": 1, "outbox_volume": "/Volumes/main/pf/outbox/"}, CHECK),
    ("validation_settings",
     {"id": 1, "private_volume": "/Volumes/a/b/c", "outbox_volume": "/Volumes/a/b/c"}, CHECK),
    ("validation_settings", {"id": 1}, UNIQUE),
    ("validation_leader", {"id": 2}, CHECK),
]


async def test_migration_211_applies_to_a_database_at_195_and_twice(
    db_conn: psycopg.AsyncConnection, monkeypatch: pytest.MonkeyPatch
) -> None:
    await db_conn.execute("DROP SCHEMA codaf CASCADE")
    before = tuple(m for m in VERSIONED_MIGRATIONS if m[0] <= 195)
    monkeypatch.setattr(migrations, "VERSIONED_MIGRATIONS", before)
    await run_migrations(db_conn)
    await db_conn.execute("UPDATE codaf.leader SET epoch = 7")
    await db_conn.execute(
        "INSERT INTO codaf.factories (factory_id, team_id, launched_by, owner, name, config)"
        " VALUES ('f', 'default', 'o', 'o', 'n', '{}')"
    )
    monkeypatch.undo()

    await run_migrations(db_conn)
    await db_conn.execute("UPDATE codaf.validation_leader SET epoch = 3")
    await db_conn.execute("UPDATE codaf.validation_settings SET warehouse_id = 'w'")
    # Both ways it can run again: recorded (skipped), and with its record lost (re-applied).
    await run_migrations(db_conn)
    await db_conn.execute("DELETE FROM codaf.schema_migrations WHERE version = 211")
    await run_migrations(db_conn)

    cur = await db_conn.execute(
        "SELECT (SELECT epoch FROM codaf.leader), (SELECT count(*) FROM codaf.factories),"
        " (SELECT array_agg((id, epoch)::text) FROM codaf.validation_leader),"
        " (SELECT array_agg((id, warehouse_id)::text) FROM codaf.validation_settings)"
    )
    assert await cur.fetchone() == (7, 1, ["(1,3)"], ["(1,w)"])


async def test_validation_tables_carry_the_ownership_columns(
    db_conn: psycopg.AsyncConnection,
) -> None:
    cur = await db_conn.execute(
        "SELECT table_name::text, count(*) FILTER (WHERE column_name IN"
        " ('team_id', 'launched_by', 'factory_id')) FROM information_schema.columns"
        " WHERE table_schema = 'codaf' AND table_name LIKE 'validation%' GROUP BY 1"
    )
    found = dict(await cur.fetchall())
    assert found == {t: 0 if t in INSTALL_LEVEL else 3 for t in VALIDATION_TABLES}
    assert VALIDATION_TABLES <= EXPECTED_TABLES


async def test_every_check_and_unique_index_refuses_a_bad_row(
    db_conn: psycopg.AsyncConnection,
) -> None:
    await _insert(
        db_conn, "validations", validation_id="v1", partner_name="Acme", product_name="Sync"
    )
    await _insert(
        db_conn, "validation_cycles", cycle_id="c1", validation_id="v1", number=1, origin="first"
    )
    await _insert(db_conn, "validation_files", **{
        **GOOD["validation_files"], "file_id": "f1", "sha256": SHA,
    })
    await _insert(db_conn, "validation_work", **{
        **GOOD["validation_work"], "work_id": "w1", "input": '{"target": "live"}',
    })
    await _insert(db_conn, "validation_observations", **{
        **GOOD["validation_observations"], "observation_key": "k1",
    })
    await _insert(db_conn, "validation_alerts", **{**GOOD["validation_alerts"], "alert_key": "a1"})
    await _insert(db_conn, "validation_facts", cycle_id="c1", fact_id="f", value=True)

    for table, change, error in BAD:
        with pytest.raises(error):
            await _insert(db_conn, table, **{**GOOD.get(table, {}), **change})
    # ... and each unchanged row is accepted, so the change is what was refused.
    for table, row in GOOD.items():
        await _insert(db_conn, table, **row)
    # What a removed or rejected file, and a finished work row, free up again
    await db_conn.execute("UPDATE codaf.validation_files SET state = 'removed' WHERE file_id='f1'")
    await _insert(db_conn, "validation_files", **{
        **GOOD["validation_files"], "file_id": "f2", "sha256": SHA,
    })
    await db_conn.execute("UPDATE codaf.validation_work SET state = 'failed' WHERE work_id = 'w1'")
    await _insert(db_conn, "validation_work", **{
        **GOOD["validation_work"], "work_id": "w2", "input": '{"target": "live"}',
    })
