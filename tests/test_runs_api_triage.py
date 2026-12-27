"""TDD tests for #101: self-explaining run triage fields on /api/runs (real pgserver Postgres)."""

from __future__ import annotations

import json
from datetime import datetime

import httpx
import psycopg

from codaf.app import create_main_app
from codaf.config import load_settings
from codaf.protocols import FakeCredentialBroker

BASE_URL = "http://localhost:8000"
OWNER = "owner-42"

LEGACY_LIST_FIELDS = {
    "run_id",
    "factory_id",
    "issue_number",
    "attempt",
    "target",
    "sandbox_name",
    "state",
    "pr_url",
    "report_json",
    "ssh_command",
}


async def _get(db_conn: psycopg.AsyncConnection, path: str) -> httpx.Response:
    settings = load_settings({"CODAF_DEV_MODE": "true", "CODAF_DEVELOPER_MODE": "true",
                              "CODAF_OWNER_USER": OWNER})
    app = create_main_app(
        settings=settings,
        broker=FakeCredentialBroker(),
    )
    app.state.db_conn = db_conn
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, client=("203.0.113.5", 44444)),
        base_url=BASE_URL,
    ) as client:
        return await client.get(path, headers={"X-Forwarded-User": OWNER})


async def _insert_run(
    db_conn: psycopg.AsyncConnection,
    run_id: str,
    *,
    factory_id: str = "f1",
    issue_number: int = 7,
    state: str = "running",
    summary: str | None = None,
    report: object | None = None,
    pr_url: str | None = None,
    sandbox_name: str | None = None,
    sandbox_id: str | None = None,
    started_offset: str = "0 minutes",
    last_event_offset: str = "0 minutes",
) -> None:
    await db_conn.execute(
        """
        INSERT INTO codaf.runs
          (run_id, team_id, launched_by, factory_id, issue_number, target, state,
           summary, report_json, pr_url, sandbox_name, sandbox_id, started_at, last_event_at)
        VALUES (%s, 't1', %s, %s, %s, 'sandbox', %s, %s, %s::jsonb, %s, %s, %s,
                NOW() - %s::interval, NOW() - %s::interval)
        """,
        (
            run_id,
            OWNER,
            factory_id,
            issue_number,
            state,
            summary,
            json.dumps(report) if report is not None else None,
            pr_url,
            sandbox_name,
            sandbox_id,
            started_offset,
            last_event_offset,
        ),
    )


async def _insert_ticket(
    db_conn: psycopg.AsyncConnection, factory_id: str, issue_number: int, title: str
) -> None:
    await db_conn.execute(
        """
        INSERT INTO codaf.tickets (factory_id, issue_number, team_id, launched_by, title, body_hash)
        VALUES (%s, %s, 't1', %s, %s, 'h')
        """,
        (factory_id, issue_number, OWNER, title),
    )


def _by_id(resp: httpx.Response) -> dict[str, dict]:
    assert resp.status_code == 200, resp.text
    return {r["run_id"]: r for r in resp.json()["runs"]}


async def test_list_runs_carries_title_summary_and_last_event_at(
    db_conn: psycopg.AsyncConnection,
) -> None:
    await _insert_ticket(db_conn, "f1", 7, "Add Lakebase health metric")
    await _insert_run(
        db_conn,
        "run-failed",
        state="failed",
        summary="Bundle checker rejected .github/workflows/ci.yml change",
        report={"status": "failed", "summary": "agent prose"},
    )

    run = _by_id(await _get(db_conn, "/api/runs"))["run-failed"]

    assert run["title"] == "Add Lakebase health metric"
    # The worker-observed summary wins over the untrusted agent report summary
    assert run["summary"] == "Bundle checker rejected .github/workflows/ci.yml change"
    parsed = datetime.fromisoformat(run["last_event_at"])
    assert parsed.tzinfo is not None


async def test_list_runs_keeps_every_legacy_field_unchanged(
    db_conn: psycopg.AsyncConnection,
) -> None:
    await _insert_run(
        db_conn,
        "run-review",
        state="in_review",
        pr_url="https://github.com/datasciencemonkey/codaf/pull/94",
        sandbox_name="codaf-sbx-7a",
        sandbox_id="sbx-7a1b2c3d",
        report={"status": "ok"},
    )

    run = _by_id(await _get(db_conn, "/api/runs"))["run-review"]

    assert LEGACY_LIST_FIELDS <= set(run)
    assert run["factory_id"] == "f1"
    assert run["issue_number"] == 7
    assert run["attempt"] == 1
    assert run["target"] == "sandbox"
    assert run["state"] == "in_review"
    assert run["pr_url"] == "https://github.com/datasciencemonkey/codaf/pull/94"
    assert run["report_json"] == {"status": "ok"}
    assert run["sandbox_name"] == "codaf-sbx-7a"
    # Deprecated (#359; nothing reads it): the id `databricks sandbox ssh` takes, not the name
    assert run["ssh_command"] == "databricks sandbox ssh sbx-7a1b2c3d"
    one = await _get(db_conn, "/api/runs/run-review")
    assert one.json()["ssh_command"] == "databricks sandbox ssh sbx-7a1b2c3d"


async def test_list_runs_title_is_null_without_a_ticket_and_never_crosses_factories(
    db_conn: psycopg.AsyncConnection,
) -> None:
    # Same issue number in another factory must not leak its title into this run
    await _insert_ticket(db_conn, "other-factory", 7, "Someone else's ticket")
    await _insert_run(db_conn, "run-orphan", factory_id="f1", issue_number=7)

    run = _by_id(await _get(db_conn, "/api/runs"))["run-orphan"]

    assert run["title"] is None
    assert run["summary"] is None


async def test_list_runs_falls_back_to_report_summary_when_worker_summary_is_empty(
    db_conn: psycopg.AsyncConnection,
) -> None:
    await _insert_run(
        db_conn,
        "run-null-summary",
        state="needs_human",
        report={"status": "failed", "summary": "Tests failed: 3 of 412"},
    )
    await _insert_run(
        db_conn,
        "run-blank-summary",
        issue_number=8,
        state="needs_human",
        summary="",
        report={"summary": "Gate check 4/6 failed"},
    )
    # Non-object reports never crash the listing
    await _insert_run(db_conn, "run-array-report", issue_number=9, report=["not", "an", "object"])
    await _insert_run(db_conn, "run-scalar-report", issue_number=10, report="just text")

    runs = _by_id(await _get(db_conn, "/api/runs"))

    assert runs["run-null-summary"]["summary"] == "Tests failed: 3 of 412"
    assert runs["run-blank-summary"]["summary"] == "Gate check 4/6 failed"
    assert runs["run-array-report"]["summary"] is None
    assert runs["run-scalar-report"]["summary"] is None


async def test_list_runs_last_event_at_tracks_the_newest_event(
    db_conn: psycopg.AsyncConnection,
) -> None:
    await _insert_run(db_conn, "run-quiet", last_event_offset="2 hours")
    await _insert_run(db_conn, "run-chatty", issue_number=8, last_event_offset="2 hours")
    # An owner answer logs an event without bumping runs.last_event_at
    await db_conn.execute(
        """
        INSERT INTO codaf.events (team_id, launched_by, factory_id, run_id, source, type, at)
        VALUES ('t1', %s, 'f1', 'run-chatty', 'human', 'owner_input_answered',
                NOW() - INTERVAL '5 minutes')
        """,
        (OWNER,),
    )
    cur = await db_conn.execute("SELECT NOW()")
    row = await cur.fetchone()
    assert row is not None
    now = row[0]

    runs = _by_id(await _get(db_conn, "/api/runs"))

    quiet_age = now - datetime.fromisoformat(runs["run-quiet"]["last_event_at"])
    chatty_age = now - datetime.fromisoformat(runs["run-chatty"]["last_event_at"])
    assert 7000 < quiet_age.total_seconds() < 7400
    assert 240 < chatty_age.total_seconds() < 360


async def test_list_runs_keeps_newest_first_ordering(db_conn: psycopg.AsyncConnection) -> None:
    await _insert_run(db_conn, "run-old", started_offset="3 hours")
    await _insert_run(db_conn, "run-new", issue_number=8, started_offset="1 minute")
    await _insert_run(db_conn, "run-mid", issue_number=9, started_offset="1 hour")

    resp = await _get(db_conn, "/api/runs")

    assert [r["run_id"] for r in resp.json()["runs"]] == ["run-new", "run-mid", "run-old"]


async def test_get_run_carries_title_summary_fallback_and_last_event_at(
    db_conn: psycopg.AsyncConnection,
) -> None:
    await _insert_ticket(db_conn, "f1", 7, "Wire pool min/max CU from env")
    await _insert_run(
        db_conn,
        "run-one",
        state="failed",
        report={"summary": "Agent gave up after 3 retries"},
    )

    resp = await _get(db_conn, "/api/runs/run-one")

    assert resp.status_code == 200
    run = resp.json()
    assert run["title"] == "Wire pool min/max CU from env"
    assert run["summary"] == "Agent gave up after 3 retries"
    assert datetime.fromisoformat(run["last_event_at"]).tzinfo is not None
    # Existing single-run fields stay intact
    assert run["usd_spent"] == 0.0
    assert run["exit_code"] is None
