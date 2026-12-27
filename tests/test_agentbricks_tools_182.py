"""#182: the MainAgent's new read-only tools. ``dispatch_run`` (#221) is tested in
``test_one_input_221.py``."""

from __future__ import annotations

import json
from pathlib import Path

import psycopg
import pytest
import pytest_asyncio

from codaf.db.repos import FactoryConfig, FactoryRepo
from codaf.developer.agent.tools import read_evidence, run_status
from codaf.worker.launch import enqueue_approved_ticket_run

OWNER = "owner-42"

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


@pytest.mark.parametrize(("track", "status"), [(None, "not_checked"), ("mcpm", "not_found")])
async def test_read_evidence_never_suggests_a_check_ran_on_a_run_without_a_track(
    factory: psycopg.AsyncConnection, track: str | None, status: str
) -> None:
    """#334: a run with no track (most runs started from chat) gets the Dev-Kit but no evidence
    pack, so validate_pwaf never ran on it. A tracked run's pack may still come."""
    await factory.execute(
        "UPDATE codaf.factories SET config = jsonb_set(config, '{track}', %s::jsonb)",
        (json.dumps(track),),
    )
    launch = await enqueue_approved_ticket_run(
        factory, factory_id="codaf-live", issue_number=7, launched_by=OWNER
    )
    result = await read_evidence(factory, run_id=launch.run_id or "")
    assert result["status"] == status
    assert ("validate_pwaf" in result["reason"]) == (track is None)
