"""#182: the MainAgent's new tools. ``dispatch_run`` can never skip the Gate (spec §5.1)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import psycopg
import pytest
import pytest_asyncio

from codaf.agentbricks.tools import dispatch_run, read_evidence, run_status
from codaf.db.repos import FactoryConfig, FactoryRepo
from codaf.worker.launch import enqueue_approved_ticket_run

OWNER = "owner-42"

# Every table the 6-check Gate and the worker launch path read or write.
_GATE_INPUTS = (
    "SELECT * FROM codaf.tickets ORDER BY issue_number",
    "SELECT * FROM codaf.runs ORDER BY run_id",
    "SELECT factory_id, config, config_version FROM codaf.factories ORDER BY factory_id",
    "SELECT * FROM codaf.events ORDER BY 1",
    "SELECT * FROM codaf.leader",
)


@pytest_asyncio.fixture
async def factory(db_conn: psycopg.AsyncConnection) -> psycopg.AsyncConnection:
    await FactoryRepo(db_conn).upsert_factory(
        factory_id="codaf-live",
        team_id="default",
        launched_by=OWNER,
        owner=OWNER,
        name="CoDAF Live",
        config=FactoryConfig(intent="Ship apps", repo="datasciencemonkey/codaf"),
    )
    for issue, approved in ((7, True), (8, False)):
        await db_conn.execute(
            """
            INSERT INTO codaf.tickets
              (factory_id, issue_number, team_id, launched_by, title, body_hash,
               approved_by, approved_body_hash, depends_on, paths, est_usd)
            VALUES ('codaf-live', %s, 'default', %s, %s, 'h', %s, %s, '{}', '{backend/}', 1.0)
            """,
            (issue, OWNER, f"Ticket {issue}", OWNER if approved else None,
             "h" if approved else None),
        )
    return db_conn


async def _snapshot(conn: psycopg.AsyncConnection) -> list[Any]:
    out: list[Any] = []
    for sql in _GATE_INPUTS:
        cur = await conn.execute(sql)
        out.append(await cur.fetchall())
    return out


async def test_dispatch_run_records_a_pending_launch_and_changes_no_gate_input(
    factory: psycopg.AsyncConnection,
) -> None:
    before = await _snapshot(factory)

    first = await dispatch_run(factory, owner_user=OWNER, factory_id="codaf-live", issues=[8, 7])
    again = await dispatch_run(factory, owner_user=OWNER, factory_id="codaf-live", issues=[7, 8])

    # Even the already-approved ticket is not launched: no run row, no approval, no config edit.
    assert await _snapshot(factory) == before
    assert first["status"] == "pending_owner_approval"
    assert again["intake_id"] == first["intake_id"]
    assert first["tickets"] == [
        {"issue": 7, "approval": "approved"},
        {"issue": 8, "approval": "needs_owner_approval"},
    ]
    cur = await factory.execute(
        "SELECT source, state, body, launched_by FROM codaf.intake ORDER BY intake_id"
    )
    rows = await cur.fetchall()
    assert rows == [("main_agent", "queued", json.dumps({"action": "launch", "issues": [7, 8]}),
                     OWNER)]

    # The owner's own approval path still works afterwards and is the only way a run is queued.
    launch = await enqueue_approved_ticket_run(
        factory, factory_id="codaf-live", issue_number=7, launched_by=OWNER
    )
    assert launch.queued


async def test_dispatch_run_records_nothing_for_unknown_factories_or_tickets(
    factory: psycopg.AsyncConnection,
) -> None:
    missing_factory = await dispatch_run(factory, owner_user=OWNER, factory_id="nope", issues=[7])
    missing_tickets = await dispatch_run(
        factory, owner_user=OWNER, factory_id="codaf-live", issues=[99]
    )
    assert missing_factory["status"] == "factory_not_found"
    assert missing_tickets["status"] == "tickets_not_found"
    cur = await factory.execute("SELECT count(*) FROM codaf.intake")
    assert await cur.fetchone() == (0,)


async def test_dispatch_run_takes_only_real_issue_numbers(
    factory: psycopg.AsyncConnection,
) -> None:
    """#184 review: "7" or True is not silently coerced into an issue number."""
    for issues in (["7"], [True], "78"):
        with pytest.raises(ValueError, match="issues"):
            await dispatch_run(factory, owner_user=OWNER, factory_id="codaf-live", issues=issues)


async def test_run_status_is_read_only(
    factory: psycopg.AsyncConnection,
) -> None:
    launch = await enqueue_approved_ticket_run(
        factory, factory_id="codaf-live", issue_number=7, launched_by=OWNER
    )
    status = await run_status(factory, run_id=launch.run_id or "")
    assert (status["state"], status["issue_number"], status["attempt"]) == ("queued", 7, 1)
    assert "error" in await run_status(factory, run_id="run_missing")


async def test_read_evidence_returns_the_stored_summary_without_contents(
    db_conn: psycopg.AsyncConnection, tmp_path: Path
) -> None:
    """#187: the #183 stub now reads ``load_evidence_summary`` (summary only, no file bytes)."""
    from test_runs_evidence_api_181 import _event, _pack_data

    assert (await read_evidence(db_conn, run_id="r_ev"))["status"] == "not_found"
    data, _files = _pack_data(tmp_path)
    await _event(db_conn, data)
    result = await read_evidence(db_conn, run_id=" r_ev ")
    assert result["status"] == "built" and result["run_id"] == "r_ev"
    assert result["pwaf"]["overall"] == "PASS"
    assert "contents" not in json.dumps(result)
