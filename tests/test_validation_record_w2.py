"""The validation record on real Postgres (#370): migration 211, then ``validation/record.py``."""

from __future__ import annotations

import asyncio
import inspect
from collections.abc import Awaitable
from datetime import UTC, datetime
from typing import Any

import psycopg
import pytest
from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool

from codaf.db import migrations
from codaf.db.migrations import EXPECTED_TABLES, VERSIONED_MIGRATIONS, run_migrations
from codaf.validation import record

VALIDATION_TABLES = {
    "validations", "validation_cycles", "validation_files", "validation_points",
    "validation_work", "validation_observations", "validation_packages", "validation_alerts",
    "validation_facts", "validation_settings", "validation_leader", "validation_volume_roles",
    "validation_questions", "validation_not_real", "validation_wordings",
    "validation_interviews",
}
INSTALL_LEVEL = {"validation_settings", "validation_leader", "validation_volume_roles"}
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
    "validation_questions": {
        "question_id": "q9", "cycle_id": "c1", "checklist": "mcpm@2", "words": "How?",
        "after_check": 1,
    },
    "validation_not_real": {"validation_id": "v1", "sha256": SHA, "kinds": ["databricks_pat"]},
    "validation_wordings": {"validation_id": "v1", "sha256": SHA, "words": "It syncs"},
    "validation_interviews": {"validation_id": "v1"},
}

CHECK, UNIQUE, FOREIGN = (
    psycopg.errors.CheckViolation,
    psycopg.errors.UniqueViolation,
    psycopg.errors.ForeignKeyViolation,
)

LONG = '{"words": "' + "x" * 4001 + '"}'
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
    ("validations", {"deleted_at": "2026-12-01"}, CHECK),  # deleted by nobody
    ("validations", {"deleted_by": BY["launched_by"]}, CHECK),  # by somebody, but when
    ("validation_cycles", {"origin": "other"}, CHECK),
    ("validation_questions", {"words": ""}, CHECK),
    ("validation_questions", {"words": "x" * 4001}, CHECK),
    ("validation_questions", {"answer": "x" * 4001}, CHECK),
    ("validation_questions", {"cycle_id": "c0"}, FOREIGN),
    ("validation_not_real", {"kinds": []}, CHECK),
    ("validation_not_real", {"start_s": -1}, CHECK),
    ("validation_not_real", {"validation_id": "v0"}, FOREIGN),
    ("validation_wordings", {"words": "x" * 8001}, CHECK),
    ("validation_wordings", {"sha256": "zz"}, CHECK),
    ("validation_wordings", {"validation_id": "v0"}, FOREIGN),
    ("validation_interviews", {"state": "over"}, CHECK),
    ("validation_interviews", {"tip": "x" * 201}, CHECK),
    ("validation_interviews", {"plan_number": 1}, CHECK),  # without its date
    ("validation_interviews", {"heard": "{}"}, CHECK),
    ("validation_interviews", {"validation_id": "v0"}, FOREIGN),
    ("validation_facts", {"shown_sha256": "zz"}, CHECK),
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
    ("validation_points", {"detail": "x" * 2001}, CHECK),
    ("validation_points", {"reader_title": "x" * 201}, CHECK),
    ("validation_points", {"reader_detail": "x" * 2001}, CHECK),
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
    ("validation_observations", {"source": "partner"}, CHECK),  # a claim with no words
    ("validation_observations", {"source": "partner", "evidence": LONG}, CHECK),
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
    ("validation_volume_roles", {"volume": "/Volumes/Main/pf/a", "role": "private"}, CHECK),
    ("validation_volume_roles", {"volume": "/Volumes/main/pf/a", "role": "both"}, CHECK),
    ("validation_volume_roles", {"volume": "/Volumes/main/pf/used", "role": "outbox"}, UNIQUE),
]


async def test_migration_212_remembers_the_volumes_already_in_use(
    db_conn: psycopg.AsyncConnection, monkeypatch: pytest.MonkeyPatch
) -> None:
    await db_conn.execute("DROP SCHEMA codaf CASCADE")
    before = tuple(m for m in VERSIONED_MIGRATIONS if m[0] <= 211)
    monkeypatch.setattr(migrations, "VERSIONED_MIGRATIONS", before)
    await run_migrations(db_conn)
    monkeypatch.undo()
    await _insert(
        db_conn, "validations", validation_id="v1", partner_name="Acme", product_name="Sync"
    )
    await _insert(
        db_conn, "validation_cycles", cycle_id="c1", validation_id="v1", number=1, origin="first"
    )
    await _insert(db_conn, "validation_files", **GOOD["validation_files"])
    await _insert(db_conn, "validation_packages", **{
        **GOOD["validation_packages"], "outbox_path": "/Volumes/main/pf/outbox/c1.zip",
    })
    for _ in range(2):  # and again, with its record lost
        await run_migrations(db_conn)
        cur = await db_conn.execute("SELECT volume, role FROM codaf.validation_volume_roles")
        assert set(await cur.fetchall()) == {
            ("/Volumes/main/pf/private", "private"), ("/Volumes/main/pf/outbox", "outbox"),
        }
        await db_conn.execute("DELETE FROM codaf.schema_migrations WHERE version = 212")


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
    await _insert(
        db_conn, "validation_volume_roles", volume="/Volumes/main/pf/used", role="private"
    )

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


# --- record.py --------------------------------------------------------------------------------

OWNER = "owner@example.com"
PRIVATE, OUTBOX = "/Volumes/main/pf/private", "/Volumes/main/pf/outbox"


async def _refused(code: str, change: Awaitable[Any]) -> None:
    with pytest.raises(record.RecordError) as caught:
        await change
    assert caught.value.code == code


async def _new(conn: psycopg.AsyncConnection, product: str = "Sync") -> str:
    await conn.execute(
        "UPDATE codaf.validation_settings SET private_volume = %s, outbox_volume = %s"
        " WHERE private_volume IS NULL",
        (PRIVATE, OUTBOX),
    )
    return await record.create_validation(
        conn, partner_name="Acme", product_name=product, launched_by=OWNER
    )


async def _upload(
    conn: psycopg.AsyncConnection, vid: str, file_id: str, kind: str = "demo", *,
    checked: bool = True, media_type: str = "video/mp4", volume: str = PRIVATE,
) -> str:
    await record.receive_file(
        conn, vid, file_id=file_id, kind=kind, name=f"{file_id}.bin", media_type=None,
        size_bytes=1, sha256=(file_id.encode().hex() * 64)[:64],
        volume_path=f"{volume}/{vid}/{file_id}", owner=OWNER,
    )
    if checked:
        assert await record.mark_file_checked(conn, file_id, media_type=media_type)
        await conn.execute(
            "UPDATE codaf.validation_work SET state = 'done'"
            " WHERE kind = 'check_file' AND input ->> 'file_id' = %s",
            (file_id,),
        )
    return file_id


async def _finish_work(conn: psycopg.AsyncConnection) -> None:
    await conn.execute(
        "UPDATE codaf.validation_work SET state = 'done', waiting_for = NULL"
        " WHERE state IN ('ready', 'running', 'waiting')"
    )


async def _live(conn: psycopg.AsyncConnection, vid: str) -> dict[tuple[str, str], list[str]]:
    """The rows still to run: (kind, what it reads) -> its items."""
    snap = await record.get_validation(conn, vid, owner=OWNER)
    return {
        (w["kind"], w["input"].get("file_id") or w["input"].get("repo")
         or w["input"].get("user_agent") or ""): sorted(w["input"].get("item_ids", []))
        for w in snap.work if w["state"] in ("waiting", "ready", "running")
    }


async def _observe(
    conn: psycopg.AsyncConnection, vid: str, item: str, source: str, subject: str,
    observation: str = "supports", work: str = "w",
) -> bool:
    snap = await record.get_validation(conn, vid, owner=OWNER)
    return await record.add_observation(
        conn, cycle_id=snap.cycle["cycle_id"], work_id=work, item_id=item, source=source,
        subject=subject, observation=observation,
        evidence={"user_agent": snap.validation["user_agent_product"]},
    )


async def _status(conn: psycopg.AsyncConnection, vid: str, item: str) -> str:
    snap = await record.get_validation(conn, vid, owner=OWNER)
    return next(r.status for r in snap.results if r.item.id == item)


async def test_from_a_demo_to_a_confirmed_track_each_event_creates_its_work(
    db_conn: psycopg.AsyncConnection,
) -> None:
    vid = await _new(db_conn)
    await _refused("validation_exists", _new(db_conn))
    await _refused("track_not_confirmed", record.open_resubmit(db_conn, vid, owner=OWNER))
    await _upload(db_conn, vid, "demo1", checked=False)
    assert await _live(db_conn, vid) == {("check_file", "demo1"): []}
    await _finish_work(db_conn)
    assert await record.mark_file_checked(db_conn, "demo1", media_type="video/mp4", duration_s=9)
    assert await _live(db_conn, vid) == {("read_demo", "demo1"): []}
    await _finish_work(db_conn)
    # A diagram has nothing to be compared with until there is a checklist
    await _upload(db_conn, vid, "dia1", "diagram", media_type="image/png")
    await _finish_work(db_conn)

    seen = [{"start_s": 1.5, "what": "Reads a table", "evidence": "SELECT"},
            {"start_s": 4, "what": "x" * 201, "evidence": "y" * 600},
            {"start_s": 5, "what": " ", "evidence": ""}]  # nothing to confirm
    assert await record.propose_points(db_conn, "demo1", seen)
    assert await record.propose_points(db_conn, "demo1", seen)  # a repeat replaces, not adds
    first, second = (await record.get_validation(db_conn, vid, owner=OWNER)).points
    assert (len(second["title"]), second["detail"], len(second["evidence_text"])) == (
        200, "x" * 201, 500,
    )
    assert await _live(db_conn, vid) == {}  # nobody said yet what it is
    await record.confirm_expectations(db_conn, vid, "Syncs tables", owner=OWNER)
    assert await _live(db_conn, vid) == {("propose_track", ""): []}  # no moment is answered (#567)
    await _finish_work(db_conn)
    await record.update_point(db_conn, vid, first["point_id"], state="confirmed", owner=OWNER)
    assert await _live(db_conn, vid) == {}  # it changed no word
    await record.update_point(db_conn, vid, second["point_id"], state="dismissed", owner=OWNER)
    assert await _live(db_conn, vid) == {("propose_track", ""): []}
    await record.store_proposed_track(db_conn, vid, "connected_isv", "It connects")

    await _refused("unknown_track", record.confirm_track(db_conn, vid, "other", owner=OWNER))
    await record.confirm_track(db_conn, vid, "connected_isv", owner=OWNER)
    live = await _live(db_conn, vid)
    assert set(live) == {("match_evidence", "demo1"), ("read_diagram", "dia1")}
    assert "connected.demo" in live["match_evidence", "demo1"]
    assert live["read_diagram", "dia1"] == ["connected.diagram"]
    snap = await record.get_validation(db_conn, vid, owner=OWNER)
    assert snap.cycle["checklist"] == "connected_isv@1"
    assert (snap.score.total, snap.can_send, snap.stops) == (0, False, ["still_checking"])
    assert (snap.checklist_changed, snap.validation["proposed_track"]) == (False, "connected_isv")


async def test_work_is_not_doubled_and_ends_with_its_file(db_conn: psycopg.AsyncConnection) -> None:
    vid = await _new(db_conn)
    await record.confirm_track(db_conn, vid, "connected_isv", owner=OWNER)
    await record.set_user_agent(db_conn, vid, "Acme_Sync", owner=OWNER)
    await record.set_source(db_conn, vid, repo="https://github.com/acme/sync", owner=OWNER)
    await _upload(db_conn, vid, "doc1", "other", media_type="text/plain")
    await _upload(db_conn, vid, "clip1", "other")  # a clip is watched like a demo
    await _upload(db_conn, vid, "demo1", checked=False)
    cycle_id = (await record.get_validation(db_conn, vid, owner=OWNER)).cycle["cycle_id"]
    await db_conn.execute(
        "UPDATE codaf.validation_work SET state = 'running', leader_epoch = 1"
        " WHERE kind = 'repo_review'"
    )

    created = await record.create_work_for(db_conn, "check", cycle_id=cycle_id)
    assert created == []  # everything was live already
    live = await _live(db_conn, vid)
    assert set(live) == {
        ("repo_review", "acme/sync"), ("read_diagram", "doc1"), ("check_file", "demo1"),
        ("log_check", "Acme_Sync"), ("match_evidence", "clip1"),
    }
    assert "connected.demo" in live["match_evidence", "clip1"]
    # A row that has not started takes on items it did not have
    everything = live["read_diagram", "doc1"]
    await db_conn.execute(
        """UPDATE codaf.validation_work SET input = input || '{"item_ids": ["connected.docs"]}'
           WHERE kind = 'read_diagram'"""
    )
    assert await record.create_work_for(db_conn, "check", cycle_id=cycle_id) == []
    assert (await _live(db_conn, vid))["read_diagram", "doc1"] == everything

    # A new User-Agent or source ends the rows that were waiting on the old one
    await db_conn.execute(
        "UPDATE codaf.validation_work SET state = 'waiting', waiting_for = 'time',"
        " due_at = NOW() WHERE kind = 'log_check'"
    )
    await record.set_user_agent(db_conn, vid, "Acme_Sync2", owner=OWNER)
    await record.set_source(db_conn, vid, repo="acme/typo", owner=OWNER)
    await record.set_source(db_conn, vid, repo="acme/other", owner=OWNER)
    await record.remove_file(db_conn, vid, "doc1", owner=OWNER)
    await record.remove_file(db_conn, vid, "demo1", owner=OWNER)
    live = await _live(db_conn, vid)
    assert set(live) == {
        ("repo_review", "acme/sync"),  # running: it finds its source changed
        ("repo_review", "acme/other"), ("log_check", "Acme_Sync2"), ("match_evidence", "clip1"),
    }
    assert not await record.mark_file_checked(db_conn, "demo1", media_type="video/mp4")
    await _upload(db_conn, vid, "demo1b")
    await _refused("not_found", record.remove_file(db_conn, vid, "demo1", owner=OWNER))


async def test_whether_a_clip_has_sound_is_kept_for_its_reader(
    db_conn: psycopg.AsyncConnection,
) -> None:
    """Also for the copy that the next cycle reads, which is never checked again."""
    vid = await _new(db_conn)
    await record.confirm_track(db_conn, vid, "connected_isv", owner=OWNER)
    for file_id, sound in (("loud", True), ("silent", False), ("unknown", None)):
        await _upload(db_conn, vid, file_id, checked=False)
        assert await record.clip_has_sound(db_conn, file_id) is None
        await record.mark_file_checked(
            db_conn, file_id, media_type="video/mp4", duration_s=9, has_sound=sound
        )
    await record.open_resubmit(db_conn, vid, owner=OWNER)
    copies = (await record.get_validation(db_conn, vid, owner=OWNER)).files
    assert not {f["file_id"] for f in copies} & {"loud", "silent", "unknown"}
    for file_id, name in [(n, n) for n in ("loud", "silent", "unknown")] + [
        (f["file_id"], f["volume_path"].rpartition("/")[2]) for f in copies
    ]:
        expected = {"loud": True, "silent": False, "unknown": None}[name]
        assert await record.clip_has_sound(db_conn, file_id) is expected, name


async def test_check_picks_up_only_what_is_not_settled(db_conn: psycopg.AsyncConnection) -> None:
    vid = await _new(db_conn)
    await record.confirm_track(db_conn, vid, "connected_isv", owner=OWNER)
    await _upload(db_conn, vid, "doc1", "other", media_type="application/pdf")
    await _upload(db_conn, vid, "demo1")
    await _finish_work(db_conn)
    await _observe(db_conn, vid, "connected.docs", "document", "doc1")
    await _observe(db_conn, vid, "connected.public_apis", "document", "doc1", "contradicts")
    await record.set_fact(db_conn, vid, "uses_jdbc", False, "Python only", owner=OWNER)
    cycle_id = (await record.get_validation(db_conn, vid, owner=OWNER)).cycle["cycle_id"]
    await record.create_work_for(db_conn, "check", cycle_id=cycle_id)
    live = await _live(db_conn, vid)
    assert ("read_demo", "demo1") not in live  # it was read
    items = live["read_diagram", "doc1"]
    assert "connected.public_apis" in items and "connected.uc.staging" in items
    assert not {"connected.docs", "connected.jdbc.driver"} & set(items)
    # A failed reading is not a dead end
    await _finish_work(db_conn)
    await db_conn.execute(
        "UPDATE codaf.validation_work SET state = 'failed' WHERE kind = 'read_demo'"
    )
    await record.create_work_for(db_conn, "check", cycle_id=cycle_id)
    assert ("read_demo", "demo1") in await _live(db_conn, vid)


async def test_a_resubmit_copies_the_evidence_and_what_was_said_about_it(
    db_conn: psycopg.AsyncConnection,
) -> None:
    vid = await _new(db_conn)
    await record.confirm_track(db_conn, vid, "connected_isv", owner=OWNER)
    await _upload(db_conn, vid, "demo1")
    await _upload(db_conn, vid, "gone")
    await _upload(db_conn, vid, "code", "repo_bundle", media_type="application/x-git")
    await record.set_source(db_conn, vid, file_id="code", owner=OWNER)
    await record.propose_points(db_conn, "demo1", [{"start_s": 1, "what": "a", "evidence": "b"}])
    point = (await record.get_validation(db_conn, vid, owner=OWNER)).points[0]
    await record.update_point(db_conn, vid, point["point_id"], state="confirmed", owner=OWNER)
    await record.add_point(db_conn, vid, title="Not in the demo", owner=OWNER)
    await record.propose_points(db_conn, "gone", [{"start_s": 1, "what": "c", "evidence": "d"}])
    await record.remove_file(db_conn, vid, "gone", owner=OWNER)
    await record.set_fact(db_conn, vid, "uses_genie", False, "No Genie", owner=OWNER)
    await _observe(db_conn, vid, "connected.demo", "demo", "demo1")
    await record.add_claim(db_conn, vid, "connected.docs", "We have them", owner=OWNER)
    await _refused("item_not_found", record.add_claim(
        db_conn, vid, "connected.review", "ok", owner=OWNER
    ))
    old = await record.get_validation(db_conn, vid, owner=OWNER)
    assert await _status(db_conn, vid, "connected.docs") == "claimed"

    await record.open_resubmit(db_conn, vid, owner=OWNER)
    new = await record.get_validation(db_conn, vid, owner=OWNER)
    assert (new.cycle["number"], new.cycle["origin"], new.is_open) == (2, "resubmit", True)
    assert new.cycle["checklist_sha256"] == old.cycle["checklist_sha256"]
    files = {f["kind"]: f for f in new.files}
    assert set(files) == {"demo", "repo_bundle"}
    assert files["demo"]["file_id"] != "demo1"
    assert files["demo"]["volume_path"] == f"{PRIVATE}/{vid}/demo1"
    assert new.cycle["source_file_id"] == files["repo_bundle"]["file_id"]
    assert [(p["title"], p["file_id"]) for p in new.points] == [
        ("a", files["demo"]["file_id"]), ("Not in the demo", None),
    ]
    assert new.facts["uses_genie"]["reason"] == "No Genie"
    came = [(o["item_id"], o["subject"], o["evidence"]["from_check"]) for o in new.observations]
    assert came == [
        ("connected.demo", files["demo"]["file_id"], 1), ("connected.docs", "partner", 1)]
    assert await _status(db_conn, vid, "connected.docs") == "claimed"
    await record.create_work_for(db_conn, "check", cycle_id=new.cycle["cycle_id"])
    # The copied demo is not read again: its points came along. Nor compared for what was answered
    live = await _live(db_conn, vid)
    assert "connected.demo" not in live["match_evidence", files["demo"]["file_id"]]
    assert set(live) == {
        ("match_evidence", files["demo"]["file_id"]),
        ("repo_review", files["repo_bundle"]["file_id"]),
    }
    cur = await db_conn.execute(
        "SELECT closed_at IS NOT NULL, (SELECT count(*) FROM codaf.validation_work w WHERE"
        " w.cycle_id = c.cycle_id AND state IN ('ready', 'waiting')) FROM"
        " codaf.validation_cycles c WHERE cycle_id = %s",
        (old.cycle["cycle_id"],),
    )
    assert await cur.fetchone() == (True, 0)
    # Nothing lands in the closed cycle any more
    assert await record.create_work_for(db_conn, "check", cycle_id=old.cycle["cycle_id"]) == []


async def test_changing_the_track_before_and_after_the_first_answer(
    db_conn: psycopg.AsyncConnection,
) -> None:
    vid = await _new(db_conn)
    await _upload(db_conn, vid, "demo1")
    first = await record.confirm_track(db_conn, vid, "connected_isv", owner=OWNER)
    for fact in ("uses_jdbc", "is_agent"):
        await record.set_fact(db_conn, vid, fact, False, "No", owner=OWNER)
    assert await record.confirm_track(db_conn, vid, "connected_isv", owner=OWNER) == first
    # Only the facts the new checklist also asks about stay
    assert await record.confirm_track(db_conn, vid, "built_on", owner=OWNER) == first
    assert set((await record.get_validation(db_conn, vid, owner=OWNER)).facts) == {"is_agent"}
    assert await record.confirm_track(db_conn, vid, "mcpm", owner=OWNER) == first
    live = await _live(db_conn, vid)
    assert "mcpm.playground" in live["match_evidence", "demo1"]
    assert not any(i.startswith("connected.") for items in live.values() for i in items)

    await _observe(db_conn, vid, "mcpm.demo", "demo", "demo1")
    second = await record.confirm_track(db_conn, vid, "built_on", owner=OWNER)
    snap = await record.get_validation(db_conn, vid, owner=OWNER)
    assert second != first
    assert (snap.cycle["cycle_id"], snap.cycle["checklist"], snap.cycle["origin"]) == (
        second, "built_on@1", "resubmit",
    )
    other = await _new(db_conn)  # the same product again, for another track
    await _refused("validation_exists", record.confirm_track(
        db_conn, other, "built_on", owner=OWNER
    ))


async def _start_review(conn: psycopg.AsyncConnection) -> str:
    cur = await conn.execute(
        "UPDATE codaf.validation_work SET state = 'running', leader_epoch = 1"
        " WHERE kind = 'repo_review' AND state = 'ready' RETURNING work_id"
    )
    ((work_id,),) = await cur.fetchall()
    return str(work_id)


SQL_ITEM = "connected.telemetry.sql"


async def test_saving_the_same_source_again_keeps_the_review_and_its_answers(
    db_conn: psycopg.AsyncConnection,
) -> None:
    for product, pinned in (("Newest", None), ("Pinned", COMMIT)):
        vid = await _new(db_conn, product)
        await record.confirm_track(db_conn, vid, "connected_isv", owner=OWNER)
        await record.set_source(db_conn, vid, repo="acme/sync", commit_sha=pinned, owner=OWNER)
        running = await _start_review(db_conn)
        assert await record.resolve_commit(db_conn, running, COMMIT) == COMMIT
        await _observe(db_conn, vid, SQL_ITEM, "repo", COMMIT, work=running)
        await record.set_source(db_conn, vid, repo="https://github.com/acme/sync", owner=OWNER)
        snap = await record.get_validation(db_conn, vid, owner=OWNER)
        assert snap.cycle["commit_sha"] == COMMIT
        assert [w["work_id"] for w in snap.work if w["kind"] == "repo_review"] == [running]
        assert await _status(db_conn, vid, SQL_ITEM) == "verified"
        await _finish_work(db_conn)


async def test_going_back_to_a_source_still_under_review_does_not_review_it_twice(
    db_conn: psycopg.AsyncConnection,
) -> None:
    vid = await _new(db_conn)
    await record.confirm_track(db_conn, vid, "connected_isv", owner=OWNER)
    await record.set_source(db_conn, vid, repo="acme/sync", owner=OWNER)
    first = await _start_review(db_conn)
    assert await record.resolve_commit(db_conn, first, COMMIT) == COMMIT
    await _observe(db_conn, vid, SQL_ITEM, "repo", COMMIT, work=first)
    await record.set_source(db_conn, vid, repo="acme/other", owner=OWNER)
    assert await record.resolve_commit(db_conn, first, COMMIT) is None  # out of date
    assert await _status(db_conn, vid, SQL_ITEM) == "open"
    await record.set_source(db_conn, vid, repo="acme/sync", owner=OWNER)
    second = await _start_review(db_conn)
    # The first review already stands for this commit: the second has nothing to do
    assert await record.resolve_commit(db_conn, second, COMMIT) is None
    assert await _status(db_conn, vid, SQL_ITEM) == "verified"
    assert await record.resolve_commit(db_conn, first, COMMIT) == COMMIT


async def test_a_bundle_is_reviewed_once_it_is_checked_and_bad_sources_are_refused(
    db_conn: psycopg.AsyncConnection,
) -> None:
    vid = await _new(db_conn)
    cycle_id = await record.confirm_track(db_conn, vid, "connected_isv", owner=OWNER)
    await record.set_source(db_conn, vid, repo="acme/sync", owner=OWNER)
    running = await _start_review(db_conn)
    assert await record.resolve_commit(db_conn, running, COMMIT) == COMMIT
    assert await record.resolve_commit(db_conn, running, "d" * 40) == COMMIT  # after a crash
    assert await record.create_work_for(db_conn, "check", cycle_id=cycle_id) == []

    await _upload(db_conn, vid, "code", "repo_bundle", checked=False)
    await _finish_work(db_conn)
    await record.set_source(db_conn, vid, file_id="code", owner=OWNER)
    assert await _live(db_conn, vid) == {}  # nothing waits for a file
    await record.mark_file_checked(db_conn, "code", media_type="application/x-git")
    assert ("repo_review", "code") in await _live(db_conn, vid)
    for bad in ({}, {"repo": "a/b", "file_id": "code"}, {"file_id": "code", "commit_sha": COMMIT}):
        await _refused("one_source_needed", record.set_source(db_conn, vid, owner=OWNER, **bad))
    await _refused("bad_repo", record.set_source(
        db_conn, vid, repo="https://example.com/a/b", owner=OWNER
    ))
    await _refused("bad_commit", record.set_source(
        db_conn, vid, repo="a/b", commit_sha="main", owner=OWNER
    ))
    await _refused("not_found", record.set_source(db_conn, vid, file_id="nope", owner=OWNER))


async def test_sending_sets_the_dates_and_a_renewal_opens_once(
    db_conn: psycopg.AsyncConnection,
) -> None:
    vid = await _new(db_conn)
    cycle_id = await record.confirm_track(db_conn, vid, "connected_isv", owner=OWNER)
    await _upload(db_conn, vid, "demo1")
    await record.set_source(db_conn, vid, repo="acme/sync", owner=OWNER)
    await record.set_fact(db_conn, vid, "uses_genie", False, "No Genie", owner=OWNER)
    assert await record.mark_sent(db_conn, cycle_id, owner=OWNER)
    assert not await record.mark_sent(db_conn, cycle_id, owner=OWNER)
    assert await _live(db_conn, vid) == {}
    cur = await db_conn.execute(
        "SELECT valid_until = sent_at + INTERVAL '1 year', valid_until - next_check_at"
        " FROM codaf.validations JOIN codaf.validation_cycles USING (validation_id)"
    )
    exact, before = await cur.fetchone() or (None, None)
    assert (exact, before.days) == (True, 30)
    for change in (
        record.confirm_track(db_conn, vid, "mcpm", owner=OWNER),
        record.set_user_agent(db_conn, vid, "Acme", owner=OWNER),
        record.remove_file(db_conn, vid, "demo1", owner=OWNER),
    ):
        await _refused("no_open_cycle", change)

    due = "UPDATE codaf.validations SET next_check_at = NOW() - INTERVAL '1 minute'"
    assert await record.open_renewal(db_conn, vid) is None  # not due
    await db_conn.execute(due)
    assert await record.open_renewal(db_conn, vid) is not None
    assert await record.open_renewal(db_conn, vid) is None
    snap = await record.get_validation(db_conn, vid, owner=OWNER)
    assert (snap.cycle["origin"], snap.cycle["repo"], snap.files) == ("renewal", "acme/sync", [])
    # The date starts no review of the code (#531), and without a User-Agent there is no search
    assert snap.work == []
    assert set(snap.facts) == {"uses_genie"}
    # With a cycle open, only the date goes
    await db_conn.execute(due)
    assert await record.open_renewal(db_conn, vid) is None
    after = await record.get_validation(db_conn, vid, owner=OWNER)
    assert (after.cycle["number"], after.validation["next_check_at"]) == (2, None)

    # Each alert is raised once, and seen once
    assert not await record.raise_alert(db_conn, snap.cycle["cycle_id"], "renewal_started")
    for item in ("a", "b"):
        assert await record.raise_alert(
            db_conn, snap.cycle["cycle_id"], "no_longer_compliant", item
        )
    alerts = (await record.get_validation(db_conn, vid, owner=OWNER)).alerts
    assert [(a["kind"], a["item_id"]) for a in alerts] == [
        ("renewal_started", None), ("no_longer_compliant", "a"), ("no_longer_compliant", "b"),
    ]
    await record.mark_alert_seen(db_conn, vid, alerts[0]["alert_id"], owner=OWNER)
    await _refused("not_found", record.mark_alert_seen(
        db_conn, "x", alerts[1]["alert_id"], owner=OWNER
    ))
    assert len((await record.get_validation(db_conn, vid, owner=OWNER)).alerts) == 2


async def test_facts_need_a_reason_when_false_and_drop_their_items(
    db_conn: psycopg.AsyncConnection,
) -> None:
    vid = await _new(db_conn)
    await _refused("track_not_confirmed", record.set_fact(
        db_conn, vid, "uses_sql", True, owner=OWNER
    ))
    await record.confirm_track(db_conn, vid, "connected_isv", owner=OWNER)
    await _refused("reason_needed", record.set_fact(
        db_conn, vid, "uses_sql", False, " ", owner=OWNER
    ))
    await _refused("fact_not_found", record.set_fact(db_conn, vid, "likes_sql", True, owner=OWNER))
    await record.set_fact(db_conn, vid, "uses_sql", False, "REST only", owner=OWNER)
    assert await _status(db_conn, vid, "connected.telemetry.sql") == "not_applicable"
    await record.set_fact(db_conn, vid, "uses_sql", True, owner=OWNER)
    assert await _status(db_conn, vid, "connected.telemetry.sql") == "open"


async def test_a_volume_never_changes_role(db_conn: psycopg.AsyncConnection) -> None:
    async def put(private: str, outbox: str) -> Any:
        return await record.put_settings(
            db_conn, private_volume=private, outbox_volume=outbox, warehouse_id=None,
            updated_by=OWNER,
        )

    for bad in (
        "/Volumes/main/pf", "/Volumes/main/pf/x/", "/Volumes/main/pf/x/y", "/Volumes/main//x",
        "/Volumes/main/../x", "main/pf/x", "/Volumes/main/pf/x\n", "/Volumes/main/pf/\u212a",
    ):
        await _refused("bad_volume_path", put(bad, OUTBOX))
    await _refused("same_volume", put(PRIVATE, "/Volumes/Main/PF/Private"))
    saved = await put("/Volumes/Main/pf/Private", OUTBOX)
    assert (saved["private_volume"], saved["outbox_volume"]) == (PRIVATE, OUTBOX)

    vid = await _new(db_conn)
    await put(OUTBOX, PRIVATE)  # nothing was stored yet, so they may still swap
    await put(PRIVATE, OUTBOX)
    for other in (OUTBOX, "/Volumes/main/pf/elsewhere"):
        await _refused("not_private_volume", _upload(db_conn, vid, "f0", volume=other))
    await _upload(db_conn, vid, "f1")
    await record.remove_file(db_conn, vid, "f1", owner=OWNER)  # a removed file still counts
    await _refused("volume_role_conflict", put(OUTBOX, "/Volumes/MAIN/pf/private"))
    cycle_id = (await record.get_validation(db_conn, vid, owner=OWNER)).cycle["cycle_id"]
    await _insert(db_conn, "validation_packages", **{
        **GOOD["validation_packages"], "cycle_id": cycle_id, "outbox_path": f"{OUTBOX}/p.zip",
    })
    await _refused("volume_role_conflict", put(OUTBOX, "/Volumes/main/pf/third"))
    # A deploy's own volumes win over the saved ones, in any spelling
    deploy = "/Volumes/main/pf/Deploy"
    await record.receive_file(
        db_conn, vid, file_id="f2", kind="other", name="a.txt", media_type=None, size_bytes=1,
        sha256="d" * 64, volume_path=f"{deploy}/f2", private_override=deploy, owner=OWNER,
    )
    files = (await record.get_validation(db_conn, vid, owner=OWNER)).files
    assert files[-1]["volume_path"] == "/Volumes/main/pf/deploy/f2"
    # `private2` is another volume, not a file in `private`
    await record.check_volume_roles(db_conn, PRIVATE, "/Volumes/main/pf/private2")
    await record.check_volume_roles(db_conn, None, None)


async def test_answers_are_stored_once_and_the_list_shows_progress(
    db_conn: psycopg.AsyncConnection, pg_dsn: str
) -> None:
    async with AsyncConnectionPool(
        pg_dsn, min_size=2, max_size=4, open=False, kwargs={"autocommit": True}
    ) as pool:
        vid = await record.create_validation(
            pool, partner_name="Acme", product_name="Sync", launched_by=OWNER
        )
        await _new(db_conn, "Second")
        await record.create_validation(
            pool, partner_name="Acme", product_name="Theirs", launched_by="other@example.com"
        )
        await record.confirm_track(pool, vid, "mcpm", owner=OWNER)
        await _upload(db_conn, vid, "demo1")
        assert await _observe(db_conn, vid, "mcpm.demo", "demo", "demo1")
        assert not await _observe(db_conn, vid, "mcpm.demo", "demo", "demo1", "contradicts")
        await _refused("not_found", record.mark_file_checked(pool, "x", media_type="a/b"))
        await _refused("not_found", record.get_validation(pool, "nope", owner=OWNER))
        await _refused("duplicate_file", record.receive_file(
            pool, vid, file_id="again", kind="demo", name="d.mp4", media_type=None, size_bytes=1,
            sha256=(b"demo1".hex() * 64)[:64], volume_path=f"{PRIVATE}/{vid}/again", owner=OWNER,
        ))

        second, first = await record.list_validations(pool, owner=OWNER)
        assert (second.validation["product_name"], second.progress) == ("Second", (0, 0))
        assert (first.progress, first.score.total) == ((1, 11), 10)
        assert first.score == (await record.get_validation(pool, vid, owner=OWNER)).score

        # Two requests at once take turns: one new cycle each, never two open ones
        await asyncio.gather(*(record.open_resubmit(pool, vid, owner=OWNER) for _ in range(2)))
        assert (await record.get_validation(pool, vid, owner=OWNER)).cycle["number"] == 3


async def test_bad_input_is_refused_with_a_code(db_conn: psycopg.AsyncConnection) -> None:
    def create(partner: str = "Acme", product: str = "Sync") -> Awaitable[str]:
        return record.create_validation(
            db_conn, partner_name=partner, product_name=product, launched_by=OWNER
        )

    def upload(**change: Any) -> Awaitable[None]:
        return record.receive_file(db_conn, vid, owner=OWNER, **{
            "file_id": "f", "kind": "demo", "name": "d.mp4", "media_type": None, "size_bytes": 1,
            "sha256": SHA, "volume_path": f"{PRIVATE}/f", **change,
        })

    await _refused("partner_name_empty", create(partner=" "))
    await _refused("partner_name_too_long", create(partner="x" * 81))
    await _refused("product_name_too_long", create(product="x" * 121))
    await _refused("product_name_invalid", create(product="a\x00b"))
    vid = await create()
    await _refused("volumes_not_set", upload())
    await record.put_settings(
        db_conn, private_volume=PRIVATE, outbox_volume=OUTBOX, warehouse_id=None, updated_by=OWNER
    )
    for path in ("f", PRIVATE, f"{PRIVATE}/", f"{PRIVATE}/../outbox/f", f"{PRIVATE}/a\nb"):
        await _refused("bad_volume_path", upload(volume_path=path))
    await _refused("bad_file_kind", upload(kind="zip"))
    await _refused("file_name_too_long", upload(name="x" * 256))
    await record.confirm_track(db_conn, vid, "connected_isv", owner=OWNER)

    def point(**text: Any) -> Awaitable[str]:
        return record.add_point(db_conn, vid, owner=OWNER, **{"title": "t", **text})

    await _refused("title_empty", point(title=" "))
    await _refused("title_too_long", point(title="x" * 201))
    await _refused("detail_too_long", point(detail="x" * 2001))
    for start in (-1.0, float("nan"), float("inf")):
        await _refused("bad_start", point(start_s=start))
    pid = await point()
    await _refused("title_empty", record.update_point(
        db_conn, vid, pid, state="confirmed", title="", owner=OWNER
    ))
    await _refused("expectations_too_long", record.confirm_expectations(
        db_conn, vid, "x" * 8001, owner=OWNER
    ))
    await _refused("claim_too_long", record.add_claim(
        db_conn, vid, "connected.docs", "x" * 4001, owner=OWNER
    ))
    await _refused("reason_too_long", record.set_fact(
        db_conn, vid, "uses_sql", False, "x" * 1001, owner=OWNER
    ))


async def _deleted_with_everything(conn: psycopg.AsyncConnection) -> dict[str, Any]:
    """A validation of the owner that has one of each thing a request names, deleted (#605)."""
    vid = await _new(conn, "Gone")
    cycle_id = await record.confirm_track(conn, vid, "connected_isv", owner=OWNER)
    await _upload(conn, vid, "demo2")
    pid = await record.add_point(conn, vid, title="t", owner=OWNER)
    await record.raise_alert(conn, cycle_id, "lapsed")
    await _insert(conn, "validation_questions", question_id="q2", cycle_id=cycle_id,
                  checklist="connected_isv@1", words="Why?", after_check=1)
    began = datetime(2026, 12, 1, tzinfo=UTC)  # a write that never reached the outbox
    now = await record.get_validation(conn, vid, owner=OWNER)
    await record._insert(
        conn, "validation_packages", now.validation, package_id="p2", cycle_id=cycle_id,
        manifest=Jsonb({"score": 1}), manifest_sha256=SHA, state="approved", approved_at=began,
        written_at=began,
    )
    await record.delete_validation(conn, vid, owner=OWNER)
    return {
        "validation_id": vid, "cycle_id": cycle_id, "file_id": "demo2", "point_id": pid,
        "point_ids": [pid], "alert_id": now.alerts[0]["alert_id"], "question_id": "q2",
        "package_id": "p2", "began": began,
    }


async def test_every_request_is_scoped_to_its_owner(db_conn: psycopg.AsyncConnection) -> None:
    vid = await _new(db_conn)
    cycle_id = await record.confirm_track(db_conn, vid, "connected_isv", owner=OWNER)
    await _upload(db_conn, vid, "demo1")
    pid = await record.add_point(db_conn, vid, title="t", owner=OWNER)
    await record.raise_alert(db_conn, cycle_id, "lapsed")
    alert = (await record.get_validation(db_conn, vid, owner=OWNER)).alerts[0]["alert_id"]
    arguments: dict[str, Any] = {
        "validation_id": vid, "cycle_id": cycle_id, "file_id": "demo1", "point_id": pid,
        "point_ids": [pid],
        "alert_id": alert, "track": "mcpm", "text": "t", "product": "p", "fact_id": "uses_sql",
        "value": True, "item_id": "connected.docs", "words": "w", "title": "t", "kind": "demo",
        "name": "n", "media_type": None, "size_bytes": 1, "sha256": SHA, "state": "confirmed",
        "volume_path": f"{PRIVATE}/x", "repo": "a/b", "package_id": "p1", "began": None,
        "questions": [{"words": "Why?"}], "question_id": "q1", "answer": "Because",
        "check": 1, "told": True, "keys": [SHA], "before": SHA, "after": SHA, "verdict": "small",
        "listed": [], "left_out": [], "digest": "0",
        "partner_name": "A", "product_name": "B",
    }
    ids = {"validation_id", "cycle_id", "file_id", "work_id", "package_id"}
    now = await record.get_validation(db_conn, vid, owner=OWNER)
    await record._insert(
        db_conn, "validation_packages", now.validation, package_id="p1", cycle_id=cycle_id,
        manifest=Jsonb({"score": 60}), manifest_sha256=SHA,
    )
    # One the owner deleted is nobody's, with its own ids: without them this would prove nothing
    gone = await _deleted_with_everything(db_conn)
    scoped = set()
    for name, function in inspect.getmembers(record, inspect.iscoroutinefunction):
        parameters = inspect.signature(function).parameters
        if name.startswith("_") or function.__module__ != record.__name__ or not ids & set(
            parameters
        ):
            continue
        assert ("owner" in parameters) != (name in record.RUNNER_ONLY), name
        if name in record.RUNNER_ONLY:
            continue
        scoped.add(name)
        given = {k: v for k, v in arguments.items() if k in parameters}
        if name == "set_source":
            del given["file_id"]
        # A caller that lost its owner is refused too, never let through unscoped
        for stranger in ("other@example.com", None):
            await _refused("not_found", function(db_conn, **given, owner=stranger))
        given = {k: v for k, v in {**arguments, **gone}.items() if k in parameters}
        if name == "set_source":
            del given["file_id"]
        await _refused("not_found", function(db_conn, **given, owner=OWNER))
    assert len(scoped) == 33
    await _refused("not_found", record.snapshot_in(
        db_conn, gone["validation_id"], owner=OWNER, lock=False))
    assert await record.get_manifest(db_conn, "p1", owner=OWNER) == {"score": 60}
    assert len(await record.request_check(db_conn, vid, owner=OWNER)) == 1
    assert set(await _live(db_conn, vid)) == {("read_demo", "demo1"), ("match_evidence", "demo1")}


async def test_a_user_agent_set_after_the_track_starts_a_log_check(
    db_conn: psycopg.AsyncConnection,
) -> None:
    vid = await _new(db_conn)
    await record.set_user_agent(db_conn, vid, "Acme", owner=OWNER)
    assert await _live(db_conn, vid) == {}
    await record.confirm_track(db_conn, vid, "connected_isv", owner=OWNER)
    await _finish_work(db_conn)
    await record.set_user_agent(db_conn, vid, "Acme_Sync", owner=OWNER)
    live = await _live(db_conn, vid)
    assert set(live) == {("log_check", "Acme_Sync")}
    assert "connected.telemetry.sql" in live["log_check", "Acme_Sync"]


async def test_sharing_is_checked_in_the_logs_without_a_user_agent(
    db_conn: psycopg.AsyncConnection,
) -> None:
    vid = await _new(db_conn)
    await record.confirm_track(db_conn, vid, "delta_sharing", owner=OWNER)
    live = await _live(db_conn, vid)
    assert live == {("log_check", ""): [
        f"delta_sharing.{i}" for i in ("grant", "privileges", "recipient", "test_share")]}
    # Only items a query can decide: no log shows which connection is the partner's server
    other = await record.create_validation(
        db_conn, partner_name="Acme", product_name="Server", launched_by=OWNER)
    await record.set_user_agent(db_conn, other, "Acme_Sync", owner=OWNER)
    await record.confirm_track(db_conn, other, "mcpm", owner=OWNER)
    assert await _live(db_conn, other) == {}


async def test_check_ends_the_pause_after_an_error_but_not_the_wait_for_logs(
    db_conn: psycopg.AsyncConnection,
) -> None:
    vid = await _new(db_conn)
    await record.confirm_track(db_conn, vid, "connected_isv", owner=OWNER)
    await record.set_user_agent(db_conn, vid, "Acme_Sync", owner=OWNER)
    await _upload(db_conn, vid, "demo1", checked=False)
    await db_conn.execute(
        "UPDATE codaf.validation_work SET state = 'waiting', waiting_for = 'time', retries = 2,"
        " due_at = NOW() + INTERVAL '1 hour',"
        " error_code = CASE kind WHEN 'check_file' THEN 'http_503' END")
    assert await record.request_check(db_conn, vid, owner=OWNER) == []
    work = (await record.get_validation(db_conn, vid, owner=OWNER)).work
    assert {w["kind"]: (w["state"], w["retries"]) for w in work} == {
        "check_file": ("ready", 2), "log_check": ("waiting", 2)}
