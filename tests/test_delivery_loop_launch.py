"""TDD tests for #95: shared idempotent run launch + atomic browser Approve & Launch."""

from __future__ import annotations

import httpx
import psycopg

from codaf.app import create_main_app
from codaf.auth.middleware import issue_csrf_token
from codaf.config import load_settings
from codaf.db.repos import FactoryConfig, FactoryRepo
from codaf.db.webauthn_store import PostgresWebAuthnStore
from codaf.protocols import FakeCredentialBroker
from codaf.worker.launch import ACTIVE_RUN_STATES, enqueue_approved_ticket_run

BASE_URL = "http://localhost:8000"


class _WakeSpy:
    paused = False

    def __init__(self) -> None:
        self.wakes = 0

    def wake(self) -> None:
        self.wakes += 1


async def _seed_factory(conn: psycopg.AsyncConnection, *, target: str = "in_app") -> None:
    await FactoryRepo(conn).upsert_factory(
        factory_id="f1",
        team_id="t1",
        launched_by="owner-42",
        owner="owner-42",
        name="Factory 1",
        config=FactoryConfig(intent="Ship CoDAF", repo="org/repo", execution_target=target),
    )


async def _seed_ticket(
    conn: psycopg.AsyncConnection,
    issue: int,
    *,
    approved: bool = False,
    body_hash: str = "hash-v1",
    approved_body_hash: str | None = None,
) -> None:
    await conn.execute(
        """
        INSERT INTO codaf.tickets
          (factory_id, issue_number, team_id, launched_by, title, body_hash,
           paths, depends_on, approved_by, approved_body_hash)
        VALUES ('f1', %s, 't1', 'owner-42', %s, %s, ARRAY['backend/**'], ARRAY[12], %s, %s)
        """,
        (
            issue,
            f"Ticket {issue}",
            body_hash,
            "owner-42" if approved else None,
            (approved_body_hash or body_hash) if approved else None,
        ),
    )


async def _run_rows(conn: psycopg.AsyncConnection, issue: int) -> list[tuple]:
    cur = await conn.execute(
        """
        SELECT run_id, state, attempt, target, base_sha, launched_by, team_id
        FROM codaf.runs WHERE factory_id = 'f1' AND issue_number = %s ORDER BY attempt
        """,
        (issue,),
    )
    return list(await cur.fetchall())


async def _set_state(conn: psycopg.AsyncConnection, run_id: str | None, state: str) -> None:
    await conn.execute("UPDATE codaf.runs SET state = %s WHERE run_id = %s", (state, run_id))


def test_active_run_states_match_partial_unique_index() -> None:
    assert ACTIVE_RUN_STATES == ("queued", "dispatched", "running", "publishing", "awaiting_input")


async def test_enqueue_rejects_unknown_unapproved_and_stale_approved_tickets(
    db_conn: psycopg.AsyncConnection,
) -> None:
    await _seed_factory(db_conn)
    await _seed_ticket(db_conn, 1)
    await _seed_ticket(db_conn, 2, approved=True, body_hash="hash-v2", approved_body_hash="old")

    missing = await enqueue_approved_ticket_run(
        db_conn, factory_id="f1", issue_number=99, launched_by="owner-42"
    )
    assert missing.status == "ticket_not_found"
    assert missing.run_id is None and missing.queued is False

    unapproved = await enqueue_approved_ticket_run(
        db_conn, factory_id="f1", issue_number=1, launched_by="owner-42"
    )
    assert unapproved.status == "needs_approval"
    assert unapproved.run_id is None

    stale = await enqueue_approved_ticket_run(
        db_conn, factory_id="f1", issue_number=2, launched_by="owner-42"
    )
    assert stale.status == "needs_approval"
    assert await _run_rows(db_conn, 1) == [] and await _run_rows(db_conn, 2) == []


async def test_enqueue_inserts_one_queued_run_and_is_idempotent_while_active(
    db_conn: psycopg.AsyncConnection,
) -> None:
    await _seed_factory(db_conn, target="in_app")
    await _seed_ticket(db_conn, 5, approved=True)

    first = await enqueue_approved_ticket_run(
        db_conn, factory_id="f1", issue_number=5, launched_by="owner-42"
    )
    assert first.status == "queued_for_gate"
    assert first.queued is True and first.already_active is False
    assert first.run_id is not None and first.run_id.startswith("run_")
    assert first.run_state == "queued"
    rows = await _run_rows(db_conn, 5)
    assert rows == [(first.run_id, "queued", 1, "in_app", "HEAD", "owner-42", "t1")]

    # Double-click / concurrent launch returns the SAME active run without duplicating
    await _set_state(db_conn, first.run_id, "running")
    again = await enqueue_approved_ticket_run(
        db_conn, factory_id="f1", issue_number=5, launched_by="owner-42"
    )
    assert again.status == "queued_for_gate"
    assert again.run_id == first.run_id
    assert again.already_active is True and again.queued is False
    assert again.run_state == "running"
    assert len(await _run_rows(db_conn, 5)) == 1

    # Once the run is terminal, a relaunch creates attempt 2
    await _set_state(db_conn, first.run_id, "failed")
    relaunch = await enqueue_approved_ticket_run(
        db_conn, factory_id="f1", issue_number=5, launched_by="owner-42"
    )
    assert relaunch.queued is True and relaunch.run_id != first.run_id
    assert [r[2] for r in await _run_rows(db_conn, 5)] == [1, 2]


async def test_enqueue_defaults_target_to_sandbox(db_conn: psycopg.AsyncConnection) -> None:
    await _seed_factory(db_conn, target="sandbox")
    await _seed_ticket(db_conn, 6, approved=True)
    res = await enqueue_approved_ticket_run(
        db_conn, factory_id="f1", issue_number=6, launched_by="owner-42"
    )
    assert (await _run_rows(db_conn, 6))[0][3] == "sandbox"
    assert res.to_dict() == {
        "status": "queued_for_gate",
        "run_id": res.run_id,
        "run_state": "queued",
        "already_active": False,
    }


def _tcp_client(
    db_conn: psycopg.AsyncConnection, worker: _WakeSpy
) -> tuple[httpx.AsyncClient, dict]:
    settings = load_settings({"CODAF_DEV_MODE": "true", "CODAF_OWNER_USER": "owner-42"})
    app = create_main_app(
        settings=settings,
        webauthn_store=PostgresWebAuthnStore(db_conn),
        broker=FakeCredentialBroker(),
    )
    app.state.db_conn = db_conn
    app.state.worker = worker
    csrf = issue_csrf_token(settings.csrf_secret, "owner-42")
    headers = {"X-Forwarded-User": "owner-42", "Origin": BASE_URL, "X-CoDAF-CSRF": csrf}
    client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, client=("203.0.113.5", 44444)),
        base_url=BASE_URL,
    )
    return client, headers


async def test_browser_approve_atomically_launches_a_queued_run(
    db_conn: psycopg.AsyncConnection,
) -> None:
    await _seed_factory(db_conn, target="in_app")
    await _seed_ticket(db_conn, 77)
    worker = _WakeSpy()
    client, headers = _tcp_client(db_conn, worker)
    body = {
        "expected_body_hash": "hash-v1",
        "expected_paths": ["backend/**"],
        "expected_depends_on": [12],
    }
    async with client:
        # TOCTOU mismatch (hash, paths or depends_on) approves nothing and launches NOTHING
        for stale in (
            {**body, "expected_body_hash": "hash-stale"},
            {**body, "expected_paths": ["other/**"]},
            {**body, "expected_depends_on": [13]},
        ):
            resp = await client.post("/api/tickets/f1/77/approve", json=stale, headers=headers)
            assert resp.status_code == 409
            assert "Ticket changed since review" in resp.json()["detail"]
        assert await _run_rows(db_conn, 77) == []
        cur = await db_conn.execute(
            "SELECT approved_by FROM codaf.tickets WHERE factory_id = 'f1' AND issue_number = 77"
        )
        assert (await cur.fetchone()) == (None,)
        assert worker.wakes == 0

        ok = await client.post("/api/tickets/f1/77/approve", json=body, headers=headers)
        assert ok.status_code == 200
        data = ok.json()
        # Backwards-compatible approval fields...
        assert data["factory_id"] == "f1" and data["issue_number"] == 77
        assert data["approved_by"] == "owner-42"
        assert data["approved_body_hash"] == "hash-v1"
        assert data["approved_paths"] == ["backend/**"]
        assert data["approved_depends_on"] == [12]
        # ...plus the launched run
        assert data["launch_status"] == "queued_for_gate"
        assert data["run_state"] == "queued" and data["already_active"] is False
        rows = await _run_rows(db_conn, 77)
        assert rows == [(data["run_id"], "queued", 1, "in_app", "HEAD", "owner-42", "t1")]
        assert worker.wakes == 1

        ev = await db_conn.execute(
            "SELECT type FROM codaf.events WHERE factory_id = 'f1' ORDER BY event_id"
        )
        assert [r[0] for r in await ev.fetchall()] == ["ticket_approved", "run_launched"]

        # The queued run shows up in /api/runs for the Factories & Runs view
        runs = await client.get("/api/runs", headers=headers)
        listed = {r["run_id"]: r["state"] for r in runs.json()["runs"]}
        assert listed[data["run_id"]] == "queued"

        # Re-approving the same reviewed ticket is idempotent: same active run, no duplicate
        again = await client.post("/api/tickets/f1/77/approve", json=body, headers=headers)
        assert again.status_code == 200
        assert again.json()["run_id"] == data["run_id"]
        assert again.json()["already_active"] is True
        assert len(await _run_rows(db_conn, 77)) == 1

        # 404 for an unknown ticket still launches nothing
        missing = await client.post("/api/tickets/f1/404/approve", json=body, headers=headers)
        assert missing.status_code == 404
        assert await _run_rows(db_conn, 404) == []


async def test_browser_approve_idempotency_key_replays_the_launched_run(
    db_conn: psycopg.AsyncConnection,
) -> None:
    await _seed_factory(db_conn)
    await _seed_ticket(db_conn, 8)
    client, headers = _tcp_client(db_conn, _WakeSpy())
    idem = {**headers, "Idempotency-Key": "idem-approve-launch-1"}
    async with client:
        first = await client.post(
            "/api/tickets/f1/8/approve", json={"expected_body_hash": "hash-v1"}, headers=idem
        )
        replay = await client.post(
            "/api/tickets/f1/8/approve", json={"expected_body_hash": "hash-v1"}, headers=idem
        )
    assert first.status_code == 200 and replay.status_code == 200
    assert replay.json() == first.json()
    assert len(await _run_rows(db_conn, 8)) == 1
