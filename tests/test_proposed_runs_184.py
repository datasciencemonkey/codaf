"""#184 item 2: `dispatch_run` proposals are shown, approved or dismissed in the Attention Queue.

A proposal is one `codaf.intake` row (`source='main_agent'`). It never launches by itself: the
worker does not claim it, and Approve runs the same hash-bound ticket approval as Approve &
Launch, so every run still waits for the 6-check Gate. `dispatch_run` itself (no Gate input
changes) is tested in `test_agentbricks_tools_182.py`.
"""

from __future__ import annotations

from typing import Any

import httpx
import psycopg
import pytest_asyncio

from codaf.agentbricks.tools import dispatch_run
from codaf.app import create_main_app
from codaf.auth.middleware import issue_csrf_token
from codaf.config import load_settings
from codaf.db.leader import WORKER_ADVISORY_LOCK_KEY, PostgresLeaderLease
from codaf.db.repos import FactoryConfig, FactoryRepo, IntakeRepo
from codaf.db.webauthn_store import PostgresWebAuthnStore
from codaf.protocols import FakeCredentialBroker
from codaf.worker.loop import FactoryWorker

OWNER = "owner-42"
FID = "codaf-live"
BASE_URL = "http://localhost:8000"


@pytest_asyncio.fixture
async def proposal(db_conn: psycopg.AsyncConnection) -> int:
    """Ticket 7 is already approved, ticket 8 is not; the agent proposes launching both."""
    await FactoryRepo(db_conn).upsert_factory(
        factory_id=FID,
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
            VALUES (%s, %s, 'default', %s, %s, %s, %s, %s, '{}', '{backend/}', 1.5)
            """,
            (
                FID,
                issue,
                OWNER,
                f"<b>Ticket {issue}</b>",
                f"h{issue}",
                OWNER if approved else None,
                f"h{issue}" if approved else None,
            ),
        )
    res = await dispatch_run(db_conn, owner_user=OWNER, factory_id=FID, issues=[7, 8])
    return int(res["intake_id"])


def _app(db_conn: psycopg.AsyncConnection) -> tuple[Any, dict[str, str]]:
    settings = load_settings({"CODAF_DEV_MODE": "true", "CODAF_OWNER_USER": OWNER})
    app = create_main_app(
        settings=settings,
        webauthn_store=PostgresWebAuthnStore(db_conn),
        broker=FakeCredentialBroker(),
    )
    app.state.db_conn = db_conn
    csrf = issue_csrf_token(settings.csrf_secret, OWNER)
    return app, {"X-Forwarded-User": OWNER, "Origin": BASE_URL, "X-CoDAF-CSRF": csrf}


async def _call(
    db_conn: psycopg.AsyncConnection, method: str, path: str, body: Any = None
) -> httpx.Response:
    app, hdrs = _app(db_conn)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, client=("203.0.113.5", 44444)),
        base_url=BASE_URL,
    ) as client:
        return await client.request(method, path, json=body, headers=hdrs)


async def _proposals(db_conn: psycopg.AsyncConnection) -> list[dict[str, Any]]:
    resp = await _call(db_conn, "GET", "/api/attention")
    assert resp.status_code == 200
    return [i for i in resp.json()["items"] if i["kind"] == "proposed_run"]


async def _intake_state(db_conn: psycopg.AsyncConnection, intake_id: int) -> str:
    cur = await db_conn.execute(
        "SELECT state FROM codaf.intake WHERE intake_id = %s", (intake_id,)
    )
    row = await cur.fetchone()
    assert row is not None
    return str(row[0])


async def _runs(db_conn: psycopg.AsyncConnection) -> list[tuple[int, str]]:
    cur = await db_conn.execute("SELECT issue_number, state FROM codaf.runs ORDER BY issue_number")
    return [(int(r[0]), str(r[1])) for r in await cur.fetchall()]


def _expected(
    *issues: int, stale: int | None = None, stale_paths: int | None = None
) -> dict[str, Any]:
    return {
        "tickets": [
            {
                "issue_number": n,
                "expected_body_hash": "stale" if n == stale else f"h{n}",
                "expected_paths": ["frontend/"] if n == stale_paths else ["backend/"],
                "expected_depends_on": [],
            }
            for n in issues
        ]
    }


async def test_the_worker_never_claims_or_launches_an_unapproved_proposal(
    pg_dsn: str, db_conn: psycopg.AsyncConnection, proposal: int
) -> None:
    chat = await IntakeRepo(db_conn).enqueue(
        team_id="default", launched_by=OWNER, factory_id=FID, source="chat", body="hello"
    )
    worker = FactoryWorker(
        conn=db_conn,
        lease=PostgresLeaderLease(pg_dsn),
        broker=FakeCredentialBroker(remaining_ttl_seconds=20000, state="RUNNING"),
        worker_id="w1",
    )
    await worker.start_leader(WORKER_ADVISORY_LOCK_KEY)
    try:
        for _ in range(2):
            await worker.tick()
    finally:
        await worker.stop()
    # Ticket 7 was already approved, and still nothing runs until the owner approves the proposal
    assert await _runs(db_conn) == []
    assert await _intake_state(db_conn, proposal) == "queued"
    assert await _intake_state(db_conn, chat) == "triaged"
    assert [p["intake_id"] for p in await _proposals(db_conn)] == [proposal]


async def test_the_queue_lists_the_proposal_and_its_tickets(
    db_conn: psycopg.AsyncConnection, proposal: int
) -> None:
    (card,) = await _proposals(db_conn)
    assert card["id"] == f"proposal:{proposal}"
    assert card["factory_id"] == FID
    assert card["unknown_issues"] == []
    assert [
        (t["issue_number"], t["title"], t["body_hash"], t["approved"]) for t in card["tickets"]
    ] == [(7, "<b>Ticket 7</b>", "h7", True), (8, "<b>Ticket 8</b>", "h8", False)]
    assert card["tickets"][0]["paths"] == ["backend/"]
    assert card["tickets"][0]["depends_on"] == []
    assert card["tickets"][0]["issue_url"].endswith("/datasciencemonkey/codaf/issues/7")


async def test_approve_runs_the_ticket_approval_and_queues_runs_for_the_gate(
    db_conn: psycopg.AsyncConnection, proposal: int
) -> None:
    resp = await _call(db_conn, "POST", f"/api/proposals/{proposal}/approve", _expected(7, 8))
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["state"] == "approved"
    assert [(t["issue_number"], t["launch_status"]) for t in body["tickets"]] == [
        (7, "queued_for_gate"),
        (8, "queued_for_gate"),
    ]
    # Queued, not dispatched: the worker's 6-check Gate decides when (and whether) each starts
    assert await _runs(db_conn) == [(7, "queued"), (8, "queued")]
    cur = await db_conn.execute(
        "SELECT approved_by, approved_body_hash FROM codaf.tickets WHERE issue_number = 8"
    )
    assert await cur.fetchone() == (OWNER, "h8")
    assert await _intake_state(db_conn, proposal) == "approved"
    cur = await db_conn.execute(
        "SELECT type, count(*) FROM codaf.events GROUP BY type ORDER BY type"
    )
    assert dict(await cur.fetchall()) == {
        "run_launched": 2,
        "run_proposal_approved": 1,
        "ticket_approved": 2,
    }
    assert await _proposals(db_conn) == []
    again = await _call(db_conn, "POST", f"/api/proposals/{proposal}/approve", _expected(7, 8))
    assert again.status_code == 404


async def test_a_stale_or_partial_approval_launches_nothing(
    db_conn: psycopg.AsyncConnection, proposal: int
) -> None:
    for body in (_expected(7, 8, stale=8), _expected(7, 8, stale_paths=8), _expected(7)):
        resp = await _call(db_conn, "POST", f"/api/proposals/{proposal}/approve", body)
        assert resp.status_code == 409, resp.text
    assert await _runs(db_conn) == []
    cur = await db_conn.execute("SELECT approved_by FROM codaf.tickets WHERE issue_number = 8")
    assert await cur.fetchone() == (None,)
    assert await _intake_state(db_conn, proposal) == "queued"


async def test_dismiss_rejects_the_proposal_and_it_can_no_longer_launch(
    db_conn: psycopg.AsyncConnection, proposal: int
) -> None:
    resp = await _call(db_conn, "POST", f"/api/proposals/{proposal}/dismiss")
    assert resp.status_code == 200
    assert resp.json() == {"intake_id": proposal, "state": "rejected"}
    assert await _intake_state(db_conn, proposal) == "rejected"
    assert await _proposals(db_conn) == []
    late = await _call(db_conn, "POST", f"/api/proposals/{proposal}/approve", _expected(7, 8))
    assert late.status_code == 404
    assert await _runs(db_conn) == []
    cur = await db_conn.execute(
        "SELECT count(*) FROM codaf.events WHERE type = 'run_proposal_dismissed'"
    )
    assert await cur.fetchone() == (1,)


async def test_the_intake_route_cannot_file_a_main_agent_proposal(
    db_conn: psycopg.AsyncConnection, proposal: int
) -> None:
    resp = await _call(
        db_conn,
        "POST",
        "/api/intake",
        {"factory_id": FID, "source": "main_agent", "body": '{"action": "launch", "issues": [8]}'},
    )
    assert resp.status_code == 422
    assert [p["intake_id"] for p in await _proposals(db_conn)] == [proposal]


async def test_dispatch_run_stops_filing_once_the_queue_holds_every_card_it_can_show(
    db_conn: psycopg.AsyncConnection, proposal: int, monkeypatch: Any
) -> None:
    """Review: a proposal past the Attention limit would be invisible and unresolvable."""
    import codaf.agentbricks.tools as tools
    from codaf.api.attention import PROPOSAL_LIMIT

    assert tools.MAX_PENDING_PROPOSALS == PROPOSAL_LIMIT
    monkeypatch.setattr(tools, "MAX_PENDING_PROPOSALS", 1)
    res = await dispatch_run(db_conn, owner_user=OWNER, factory_id=FID, issues=[8])
    assert res["status"] == "too_many_pending_proposals"
    cur = await db_conn.execute("SELECT count(*) FROM codaf.intake")
    assert await cur.fetchone() == (1,)
