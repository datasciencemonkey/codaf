"""TDD (#191): owner approvals of pf-guard denials (spec §9.5, §20 item 2).

The table and the app-side assessment. The worker loop end to end is
test_worker_approve_resume_191; the hook's own order (mandatory before the approved hash, exact
match only) is test_worker_bootstrap_guard_140.
"""

from __future__ import annotations

import hashlib

import psycopg
import pytest

from codaf.db.migrations import VERSIONED_MIGRATIONS, migration_block_owner

_INSERT = """
    INSERT INTO codaf.run_approval_requests
      (run_id, team_id, launched_by, factory_id, tool, command, command_sha256, approvable,
       status)
    VALUES ('r1', 't', 'u', 'f', 'Bash', %s, %s, %s, %s)
"""


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


async def test_the_database_only_stores_the_hash_of_the_stored_text(
    db_conn: psycopg.AsyncConnection,
) -> None:
    assert {v: name for v, name, _ in VERSIONED_MIGRATIONS}[172] == "run_approval_requests"
    assert migration_block_owner(172) == 7  # build-plan issue 7 (approvals and resume)
    command = "databricks jobs delete 1"
    await db_conn.execute(_INSERT, (command, _sha(command), True, "pending"))
    with pytest.raises(psycopg.errors.CheckViolation):
        await db_conn.execute(_INSERT, ("rm -rf /Workspace/x", _sha("echo hi"), True, "pending"))
    with pytest.raises(psycopg.errors.UniqueViolation):
        await db_conn.execute(_INSERT, (command, _sha(command), True, "pending"))


async def test_the_database_refuses_an_approved_never_approvable_row(
    db_conn: psycopg.AsyncConnection,
) -> None:
    command = "databricks apps list"
    with pytest.raises(psycopg.errors.CheckViolation):
        await db_conn.execute(_INSERT, (command, _sha(command), False, "approved"))
