"""A validation deleted from the list (#605): migration 221, the view and the record.

A deleted validation stays in every table. Only ``record.list_attempts`` still shows it; every other
read, lock and update of a validation goes through the view, so it is ``not_found`` there, as
somebody else's is. The owner's scope test of ``test_validation_record_w2.py`` has it as a stranger.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import psycopg
import pytest

from codaf.db import migrations
from codaf.db.migrations import VERSIONED_MIGRATIONS, run_migrations
from codaf.validation import record, runner
from test_validation_record_w2 import OUTBOX, OWNER, SHA, _insert, _new

BACKEND = Path(__file__).resolve().parent.parent / "backend" / "codaf"
async def _sent(conn: psycopg.AsyncConnection, vid: str, package_id: str = "sent1") -> str:
    """Its first check sent, as ``package.send`` leaves it. Returns that check."""
    cycle = await record.confirm_track(conn, vid, "connected_isv", owner=OWNER)
    await _insert(
        conn, "validation_packages", package_id=package_id, cycle_id=cycle, state="written",
        manifest='{"items": []}', manifest_sha256=SHA, zip_sha256=SHA, approved_at="2026-12-01",
        written_at="2026-12-01", outbox_path=f"{OUTBOX}/{package_id}.zip",
    )
    assert await record.mark_sent(conn, cycle, owner=OWNER)
    return cycle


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
