"""A validation deleted from the list (#605): migration 221, the view and the record.

A deleted validation stays in every table. Only ``record.list_attempts`` still shows it; every other
read, lock and update of a validation goes through the view, so it is ``not_found`` there, as
somebody else's is. The owner's scope test of ``test_validation_record_w2.py`` has it as a stranger.
"""

from __future__ import annotations

import ast
import asyncio
import json
import logging
import re
from pathlib import Path

import psycopg
import pytest

from codaf.db import migrations
from codaf.db.migrations import VERSIONED_MIGRATIONS, run_migrations
from codaf.validation import record, runner
from codaf.validation.runner import Store, Work, WorkEnded
from test_validation_record_w2 import OUTBOX, OWNER, SHA, _insert, _new, _refused, _upload
from test_validation_runner_w9 import Rig, answer, rig  # noqa: F401 - rig is a fixture

BACKEND = Path(__file__).resolve().parent.parent / "backend" / "codaf"
# What a delete changes, and nothing else: the two columns, the date, and the work that stops
CHANGED = {
    "validations": {"deleted_at", "deleted_by", "next_check_at"},
    "validation_work": {"state", "waiting_for", "due_at", "leader_epoch", "updated_at"},
}


async def _tables(
    conn: psycopg.AsyncConnection, leave_out: dict[str, set[str]] | None = None
) -> dict[str, list[str]]:
    """Every row of every table, without the columns ``leave_out`` names for its table."""
    cur = await conn.execute(
        "SELECT table_name FROM information_schema.tables"
        " WHERE table_schema = 'codaf' AND table_type = 'BASE TABLE' ORDER BY 1"
    )
    found = {}
    for (table,) in await cur.fetchall():
        rows = await (
            await conn.execute(f'SELECT to_jsonb(t) FROM codaf."{table}" t')  # noqa: S608
        ).fetchall()
        skip = (leave_out or {}).get(table, set())
        found[table] = sorted(
            json.dumps({k: v for k, v in row.items() if k not in skip}, sort_keys=True)
            for (row,) in rows
        )
    return found


async def _sent(
    conn: psycopg.AsyncConnection, vid: str, package_id: str = "sent1", *, marked: bool = True
) -> str:
    """Its first check sent, as ``package.send`` leaves it. Returns that check. ``marked``: its
    check has ``sent_at`` too, as it always has: the send records both in one change."""
    cycle = await record.confirm_track(conn, vid, "connected_isv", owner=OWNER)
    await _insert(
        conn, "validation_packages", package_id=package_id, cycle_id=cycle, state="written",
        manifest='{"items": []}', manifest_sha256=SHA, zip_sha256=SHA, approved_at="2026-12-01",
        written_at="2026-12-01", outbox_path=f"{OUTBOX}/{package_id}.zip",
    )
    if marked:
        assert await record.mark_sent(conn, cycle, owner=OWNER)
    return cycle


async def _deleted(vid: str, conn: psycopg.AsyncConnection) -> bool:
    """Whether it is still in the table, and off the view."""
    cur = await conn.execute(
        "SELECT deleted_at IS NOT NULL, (SELECT count(*) FROM codaf.live_validations"
        " WHERE validation_id = %s) FROM codaf.validations WHERE validation_id = %s", (vid, vid))
    row = await cur.fetchone()
    assert row is not None, "the row itself was removed"
    return bool(row[0]) and row[1] == 0


# --- Migration 221 and the view ------------------------------------------------------------------


async def test_migration_221_applies_to_a_database_at_the_newest_before_it_and_twice(
    db_conn: psycopg.AsyncConnection, monkeypatch: pytest.MonkeyPatch
) -> None:
    await db_conn.execute("DROP SCHEMA codaf CASCADE")
    monkeypatch.setattr(
        migrations, "VERSIONED_MIGRATIONS", tuple(m for m in VERSIONED_MIGRATIONS if m[0] < 221))
    await run_migrations(db_conn)
    monkeypatch.undo()
    await _insert(db_conn, "validations", validation_id="v1", partner_name="Acme",
                  product_name="Sync")
    # Both ways it can run again: recorded (skipped), and with its record lost (applied again)
    for _ in range(2):
        await run_migrations(db_conn)
        await db_conn.execute("DELETE FROM codaf.schema_migrations WHERE version = 221")
    await run_migrations(db_conn)

    cur = await db_conn.execute("SELECT validation_id FROM codaf.live_validations")
    assert await cur.fetchall() == [("v1",)]  # a row from before is on the list
    with pytest.raises(psycopg.errors.UniqueViolation):  # and still one of its kind
        await _insert(db_conn, "validations", validation_id="v2", partner_name="Acme",
                      product_name="Sync")
    await db_conn.execute(
        "UPDATE codaf.validations SET deleted_at = NOW(), deleted_by = %s", (OWNER,))
    await _insert(db_conn, "validations", validation_id="v2", partner_name="Acme",
                  product_name="Sync")


async def test_the_view_has_every_column_of_the_table(db_conn: psycopg.AsyncConnection) -> None:
    cur = await db_conn.execute(
        "SELECT table_name::text, array_agg(column_name::text ORDER BY ordinal_position)"
        " FROM information_schema.columns WHERE table_schema = 'codaf'"
        " AND table_name IN ('validations', 'live_validations') GROUP BY 1"
    )
    found = dict(await cur.fetchall())
    assert found["live_validations"] == found["validations"], (
        "codaf.live_validations lists the columns that codaf.validations had when the view was"
        " made. In the migration that changes a column of codaf.validations, drop the view"
        " (DROP VIEW codaf.live_validations) and make it again as in migration 221"
    )


# Where the table itself may be named: everywhere else a validation is read through the view
_TABLE = re.compile(r"codaf\.validations\b")
_ALLOWED = {"create_validation", "delete_validation", "list_attempts"}


class _Uses(ast.NodeVisitor):
    """Every string that names the table, and every call given the bare name ``"validations"``
    (``record._insert``), with the function it is in."""

    def __init__(self) -> None:
        self.where: list[str] = []
        self.found: list[tuple[int, str | None]] = []

    def visit_FunctionDef(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        self.where.append(node.name)
        self.generic_visit(node)
        self.where.pop()

    visit_AsyncFunctionDef = visit_FunctionDef  # type: ignore[assignment]

    def visit_Expr(self, node: ast.Expr) -> None:
        if not (isinstance(node.value, ast.Constant) and isinstance(node.value.value, str)):
            self.generic_visit(node)  # a docstring runs nothing

    def visit_Constant(self, node: ast.Constant) -> None:
        if isinstance(node.value, str) and _TABLE.search(node.value):
            self.found.append((node.lineno, self.where[-1] if self.where else None))

    def visit_Call(self, node: ast.Call) -> None:
        given = [*node.args, *(k.value for k in node.keywords)]
        if any(isinstance(a, ast.Constant) and a.value == "validations" for a in given):
            self.found.append((node.lineno, self.where[-1] if self.where else None))
        self.generic_visit(node)


def test_only_three_functions_read_the_table_itself() -> None:
    wrong = []
    for path in sorted(BACKEND.rglob("*.py")):
        name = path.relative_to(BACKEND).as_posix()
        if name == "db/migrations.py":
            continue
        uses = _Uses()
        uses.visit(ast.parse(path.read_text(encoding="utf-8")))
        wrong += [f"{name}:{line} ({function})" for line, function in uses.found
                  if name != "validation/record.py" or function not in _ALLOWED]
    assert wrong == [], (
        "Read, lock and change a validation through codaf.live_validations, which leaves out"
        f" the deleted ones. Only {sorted(_ALLOWED)} in record.py see them: {wrong}"
    )


async def test_a_lapse_locks_its_validation_through_the_view(
    db_conn: psycopg.AsyncConnection, pg_dsn: str
) -> None:
    vid = await _new(db_conn)
    await _sent(db_conn, vid)
    await db_conn.execute("UPDATE codaf.validations SET valid_until = NOW()")
    async with db_conn.transaction():
        await runner._lapse(db_conn, vid)
        async with await psycopg.AsyncConnection.connect(pg_dsn, autocommit=True) as other:
            with pytest.raises(psycopg.errors.LockNotAvailable):  # a send waits for it
                await other.execute(
                    "SELECT 1 FROM codaf.validations WHERE validation_id = %s"
                    " FOR NO KEY UPDATE NOWAIT", (vid,))
    cur = await db_conn.execute("SELECT kind FROM codaf.validation_alerts")
    assert await cur.fetchall() == [("lapsed",)]


# --- What a delete does ---------------------------------------------------------------------------


@pytest.mark.parametrize("then", [
    "nothing", "a new check", "the yearly check", "a question from Databricks",
    "only its package written"])
async def test_a_sent_validation_cannot_be_deleted(
    db_conn: psycopg.AsyncConnection, then: str
) -> None:
    vid = await _new(db_conn)
    await _sent(db_conn, vid, marked=then != "only its package written")
    if then == "a new check":
        await record.open_resubmit(db_conn, vid, owner=OWNER)
    elif then == "the yearly check":
        await db_conn.execute("UPDATE codaf.validations SET next_check_at = NOW()")
        assert await record.open_renewal(db_conn, vid)
    elif then == "a question from Databricks":
        await record.add_questions(db_conn, vid, [{"words": "Why?"}], owner=OWNER)
    before = await _tables(db_conn)
    await _refused("validation_sent", record.delete_validation(db_conn, vid, owner=OWNER))
    assert await _tables(db_conn) == before


async def test_a_package_maybe_in_the_outbox_holds_it(db_conn: psycopg.AsyncConnection) -> None:
    vid = await _new(db_conn)
    cycle = await record.confirm_track(db_conn, vid, "connected_isv", owner=OWNER)
    left = f"{OUTBOX}/p1.zip"  # a send that did not finish, or may still be writing
    await _insert(
        db_conn, "validation_packages", package_id="p1", cycle_id=cycle, state="approved",
        manifest="{}", manifest_sha256=SHA, approved_at="2026-12-01", written_at="2026-12-01",
        outbox_path=left, zip_sha256=SHA,
    )
    before = await _tables(db_conn)
    await _refused("package_in_outbox", record.delete_validation(db_conn, vid, owner=OWNER))
    assert await _tables(db_conn) == before
    await record.mark_package_removed(db_conn, left)
    await record.delete_validation(db_conn, vid, owner=OWNER)
    assert await _deleted(vid, db_conn)


async def test_nothing_is_removed(db_conn: psycopg.AsyncConnection) -> None:
    vid = await _new(db_conn)
    cycle = await record.confirm_track(db_conn, vid, "connected_isv", owner=OWNER)
    await record.confirm_expectations(db_conn, vid, "Syncs tables", owner=OWNER)
    await record.set_user_agent(db_conn, vid, "Acme_Sync", owner=OWNER)
    await _upload(db_conn, vid, "demo1")
    await record.add_point(db_conn, vid, title="Reads a table", owner=OWNER)
    await record.set_fact(db_conn, vid, "touches_data", True, owner=OWNER)
    await record.add_claim(db_conn, vid, "connected.docs", "It is in the docs", owner=OWNER)
    await record.raise_alert(db_conn, cycle, "lapsed")
    await _insert(  # approved, and it never went to the outbox
        db_conn, "validation_packages", package_id="p1", cycle_id=cycle, state="approved",
        manifest='{"score": 1}', manifest_sha256=SHA, approved_at="2026-12-01",
    )
    for target, state in (("t1", "running"), ("t2", "waiting"), ("t3", "done")):
        await _insert(
            db_conn, "validation_work", work_id=target, cycle_id=cycle, kind="repo_review",
            state=state, input=json.dumps({"target": target}),
            leader_epoch=1 if state == "running" else None,
            waiting_for="time" if state == "waiting" else None,
            due_at="2100-01-01" if state == "waiting" else None,
        )
    states = "SELECT state, count(*) FROM codaf.validation_work GROUP BY 1 ORDER BY 1"
    live = sum(n for state, n in await (await db_conn.execute(states)).fetchall()
               if state in ("waiting", "ready", "running"))
    assert live >= 3  # the readers of the demo and the logs are ready too
    # One that can be deleted was never sent, so it has no date. Were there one, it goes too
    await db_conn.execute("UPDATE codaf.validations SET next_check_at = NOW() + INTERVAL '1 day'")
    before = await _tables(db_conn, CHANGED)
    done_before = dict(await (await db_conn.execute(states)).fetchall())

    await record.delete_validation(db_conn, vid, owner=OWNER)
    assert await _tables(db_conn, CHANGED) == before
    assert await _deleted(vid, db_conn)
    cur = await db_conn.execute("SELECT deleted_by, next_check_at FROM codaf.validations")
    assert await cur.fetchall() == [(OWNER, None)]
    assert dict(await (await db_conn.execute(states)).fetchall()) == {
        "cancelled": done_before.get("cancelled", 0) + live, "done": done_before["done"]}
    cur = await db_conn.execute(
        "SELECT count(*) FROM codaf.validation_work WHERE leader_epoch IS NOT NULL"
        " OR due_at IS NOT NULL OR waiting_for IS NOT NULL")
    assert await cur.fetchone() == (0,)  # nothing left that a runner would wake


async def test_the_product_can_be_started_again(db_conn: psycopg.AsyncConnection) -> None:
    first = await _new(db_conn)
    await record.confirm_track(db_conn, first, "connected_isv", owner=OWNER)
    await record.delete_validation(db_conn, first, owner=OWNER)
    again = await _new(db_conn)  # the same names, at once
    await _refused("validation_exists", _new(db_conn))  # still one that is on the list
    await record.confirm_track(db_conn, again, "connected_isv", owner=OWNER)  # the same type
    await record.delete_validation(db_conn, again, owner=OWNER)
    cur = await db_conn.execute(
        "SELECT count(*) FROM codaf.validations WHERE partner_name = 'Acme'"
        " AND product_name = 'Sync' AND track = 'connected_isv' AND deleted_at IS NOT NULL")
    assert await cur.fetchone() == (2,)


async def test_attempts_lists_every_one_newest_first(db_conn: psycopg.AsyncConnection) -> None:
    old = await _new(db_conn, "Old")
    await _sent(db_conn, old)
    await record.open_resubmit(db_conn, old, owner=OWNER)  # its newest check is not sent
    gone = await _new(db_conn, "Gone")
    cycle = await record.confirm_track(db_conn, gone, "connected_isv", owner=OWNER)
    await record.add_claim(db_conn, gone, "connected.docs", "It is in the docs", owner=OWNER)
    await _insert(
        db_conn, "validation_packages", package_id="p1", cycle_id=cycle, state="approved",
        manifest='{"score": 60}', manifest_sha256=SHA, approved_at="2026-12-01",
    )
    await record.delete_validation(db_conn, gone, owner=OWNER)
    new = await _new(db_conn, "New")
    theirs = await record.create_validation(
        db_conn, partner_name="Acme", product_name="Theirs", launched_by="other@example.com")
    for day, vid in enumerate((old, gone, new, theirs), start=1):
        await db_conn.execute(
            "UPDATE codaf.validations SET created_at = %s WHERE validation_id = %s",
            (f"2026-12-0{day}", vid))
    cur = await db_conn.execute(
        "SELECT sent_at FROM codaf.validation_cycles WHERE validation_id = %s AND number = 1",
        (old,))
    (sent_at,) = await cur.fetchone() or (None,)

    found = await record.list_attempts(db_conn, owner=OWNER)
    assert [(a.now.validation["validation_id"], a.deleted_at is not None, a.sent_at)
            for a in found] == [(new, False, None), (gone, True, None), (old, False, sent_at)]
    assert [a.now.validation["created_at"].day for a in found] == [3, 2, 1]
    # What the stage of an approved one needs, with no second read: it is not_found elsewhere
    assert [a.approved for a in found] == [None, {"score": 60}, None]
    claim = found[1].now.observations[0]["evidence"]
    assert claim["words"] == "It is in the docs"  # with what each observation cites
    await _refused("not_found", record.get_manifest(db_conn, "p1", owner=OWNER))
    assert await record.list_attempts(db_conn, owner="nobody@example.com") == []


# --- The runner -----------------------------------------------------------------------------------


async def test_the_runner_stores_nothing_for_it(rig: Rig) -> None:  # noqa: F811
    vid = await record.create_validation(
        rig.pool, partner_name="Acme", product_name="Sync", launched_by=OWNER)
    cycle = (await record.get_validation(rig.pool, vid, owner=OWNER)).cycle["cycle_id"]
    # Both places taken (``runner.AT_ONCE``), so a third row stays ready, and one waits its time
    for work_id in ("w1", "w2", "w3"):
        await rig.work(work_id, cycle_id=cycle)
    await rig.work("w4", cycle_id=cycle, state="waiting", waiting_for="time", due_at="2100-01-01")
    started: list[str] = []
    deleted = asyncio.Event()
    ended: list[str] = []

    async def do(work: Work, token: str, store: Store) -> None:
        started.append(work.work_id)
        await deleted.wait()
        try:
            await answer(store, "a")
        except WorkEnded:
            ended.append(work.work_id)
            raise

    await rig.make(do).start()
    await rig.until(lambda: len(started) == 2)
    await record.delete_validation(rig.pool, vid, owner=OWNER)
    deleted.set()
    await rig.settled(1)
    assert sorted(ended) == ["w1", "w2"]  # each at its next write

    # Nothing brings them back: a kick, a time that has come, a restart with a new epoch
    await rig.make_due()
    rig.runners[0].kick("test")
    await rig.settled(2)
    await rig.runners[0].stop()
    await rig.make(do).start()
    await rig.settled(3)
    assert sorted(w.work_id for w in rig.runs) == ["w1", "w2"]
    assert [(await rig.row(w))["state"] for w in ("w1", "w2", "w3", "w4")] == ["cancelled"] * 4
    assert await rig.scalar("SELECT count(*) FROM codaf.validation_observations") == 0


async def test_the_runner_keeps_no_date_for_it(
    rig: Rig, caplog: pytest.LogCaptureFixture  # noqa: F811
) -> None:
    """A validation that can be deleted was never sent, so it has no date. Even one that has
    them is left alone: no yearly check, no lapse, no comparison, no alert, no timer."""
    vid = await record.create_validation(
        rig.pool, partner_name="Acme", product_name="Sync", launched_by=OWNER)
    cycle = (await record.get_validation(rig.pool, vid, owner=OWNER)).cycle["cycle_id"]
    await record.delete_validation(rig.pool, vid, owner=OWNER)
    await rig.conn.execute(
        "UPDATE codaf.validations SET track = 'connected_isv', track_confirmed_at = NOW(),"
        " next_check_at = NOW(), valid_until = NOW()")
    await rig.conn.execute("UPDATE codaf.validation_cycles SET sent_at = NOW()")
    await rig.insert(
        "validation_packages", package_id="p1", cycle_id=cycle, state="written",
        manifest='{"items": []}', manifest_sha256=SHA, zip_sha256=SHA, approved_at="2026-12-01",
        written_at="2026-12-01", outbox_path=f"{OUTBOX}/p1.zip", team_id="default",
        launched_by=OWNER)
    await rig.insert(
        "validation_cycles", cycle_id="renewal", validation_id=vid, number=2, origin="renewal",
        team_id="default", launched_by=OWNER)

    with caplog.at_level(logging.ERROR, logger=runner.__name__):
        await rig.make().start()
        await rig.settled(1)
    assert [r.getMessage() for r in caplog.records] == []
    assert rig.clock.pending == []
    assert await rig.scalar("SELECT count(*) FROM codaf.validation_alerts") == 0
    assert await rig.scalar("SELECT count(*) FROM codaf.validation_cycles") == 2
    await _refused("not_found", record.open_renewal(rig.pool, vid))
