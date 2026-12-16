"""TDD tests for #102: a truthful Attention Queue (worker offline, failed runs, first-run card)."""

from __future__ import annotations

from typing import Any

import httpx
import psycopg

from codaf.app import create_main_app
from codaf.auth.middleware import issue_csrf_token
from codaf.config import load_settings
from codaf.db.webauthn_store import PostgresWebAuthnStore
from codaf.github.vault import GitHubTokenVault
from codaf.protocols import FakeCredentialBroker

BASE_URL = "http://localhost:8000"


async def _attention(
    db_conn: psycopg.AsyncConnection, *, vault: GitHubTokenVault | None = None
) -> list[dict[str, Any]]:
    settings = load_settings({"CODAF_DEV_MODE": "true", "CODAF_OWNER_USER": "owner-42"})
    app = create_main_app(
        settings=settings,
        webauthn_store=PostgresWebAuthnStore(db_conn),
        broker=FakeCredentialBroker(),
    )
    app.state.db_conn = db_conn
    if vault is not None:
        app.state.github_vault = vault
    csrf = issue_csrf_token(settings.csrf_secret, "owner-42")
    headers = {"X-Forwarded-User": "owner-42", "Origin": BASE_URL, "X-CoDAF-CSRF": csrf}
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, client=("203.0.113.5", 44444)),
        base_url=BASE_URL,
    ) as client:
        resp = await client.get("/api/attention", headers=headers)
    assert resp.status_code == 200
    return list(resp.json()["items"])


def _of_kind(items: list[dict[str, Any]], kind: str) -> list[dict[str, Any]]:
    return [i for i in items if i["kind"] == kind]


async def _seed_factory(db_conn: psycopg.AsyncConnection, factory_id: str = "f1") -> None:
    await db_conn.execute(
        """
        INSERT INTO codaf.factories (factory_id, team_id, launched_by, owner, name, config)
        VALUES (%s, 't1', 'owner-42', 'owner-42', %s, '{"intent": "x", "repo": "org/repo"}')
        """,
        (factory_id, factory_id),
    )


async def _seed_run(
    db_conn: psycopg.AsyncConnection,
    run_id: str,
    *,
    factory_id: str = "f1",
    issue_number: int = 1,
    attempt: int = 1,
    state: str = "failed",
    summary: str | None = None,
    age: str = "5 minutes",
) -> None:
    await db_conn.execute(
        """
        INSERT INTO codaf.runs
          (run_id, team_id, launched_by, factory_id, issue_number, attempt, target, base_sha,
           state, summary, last_event_at, started_at)
        VALUES (%s, 't1', 'owner-42', %s, %s, %s, 'in_app', 'abc123', %s, %s,
                NOW() - %s::interval, NOW() - %s::interval)
        """,
        (run_id, factory_id, issue_number, attempt, state, summary, age, age),
    )


async def _seed_heartbeat(db_conn: psycopg.AsyncConnection, age: str) -> None:
    await db_conn.execute(
        """
        INSERT INTO codaf.heartbeat (worker_id, fencing_epoch, at, auth_state)
        VALUES ('worker-qa', 3, NOW() - %s::interval, 'RUNNING')
        """,
        (age,),
    )


# --- stale_heartbeat: say plainly that the worker is offline -------------------------------


async def test_stale_heartbeat_explains_the_offline_worker_in_plain_english(
    db_conn: psycopg.AsyncConnection,
) -> None:
    await _seed_factory(db_conn)
    await _seed_heartbeat(db_conn, "10 minutes")

    [hb] = _of_kind(await _attention(db_conn), "stale_heartbeat")

    assert isinstance(hb["age_seconds"], int)
    assert 600 <= hb["age_seconds"] < 660
    assert hb["summary"] == "Factory worker heartbeat is 10 min old — queued runs will not start"
    # Existing fields stay intact for the UI and the readiness probes
    assert hb["worker_id"] == "worker-qa"
    assert hb["fencing_epoch"] == 3
    assert hb["last_seen"]


async def test_stale_heartbeat_summary_scales_to_hours_and_days(
    db_conn: psycopg.AsyncConnection,
) -> None:
    await _seed_factory(db_conn)
    await _seed_heartbeat(db_conn, "5 hours 3 minutes")
    [hb] = _of_kind(await _attention(db_conn), "stale_heartbeat")
    assert hb["summary"] == "Factory worker heartbeat is 5 h old — queued runs will not start"

    await db_conn.execute("UPDATE codaf.heartbeat SET at = NOW() - INTERVAL '3 days 2 hours'")
    [hb] = _of_kind(await _attention(db_conn), "stale_heartbeat")
    assert hb["summary"] == "Factory worker heartbeat is 3 days old — queued runs will not start"


async def test_worker_offline_leads_the_queue_because_it_blocks_every_queued_run(
    db_conn: psycopg.AsyncConnection,
) -> None:
    await _seed_factory(db_conn)
    await _seed_run(db_conn, "run-failed", issue_number=1)
    await _seed_run(db_conn, "run-human", issue_number=2, state="needs_human")
    await db_conn.execute(
        """
        INSERT INTO codaf.tickets (factory_id, issue_number, team_id, launched_by, title, body_hash)
        VALUES ('f1', 3, 't1', 'owner-42', 'Pending ticket', 'h')
        """
    )
    await _seed_heartbeat(db_conn, "10 minutes")

    items = await _attention(db_conn)

    assert items[0]["kind"] == "stale_heartbeat"
    assert {i["kind"] for i in items[1:]} == {"needs_human", "ticket_approval", "failed"}


async def test_fresh_heartbeat_raises_no_worker_offline_item(
    db_conn: psycopg.AsyncConnection,
) -> None:
    await _seed_factory(db_conn)
    await _seed_heartbeat(db_conn, "30 seconds")
    assert _of_kind(await _attention(db_conn), "stale_heartbeat") == []


# --- failed: surface the latest un-superseded failed attempt -------------------------------


async def test_failed_run_surfaces_with_run_identity_attempt_and_summary(
    db_conn: psycopg.AsyncConnection,
) -> None:
    await _seed_factory(db_conn)
    await _seed_run(
        db_conn,
        "run-failed-1",
        issue_number=6,
        summary="Bundle checker rejected .github/workflows/ci.yml change",
    )

    [failed] = _of_kind(await _attention(db_conn), "failed")

    assert failed == {
        "id": "run-failed-1",
        "kind": "failed",
        "run_id": "run-failed-1",
        "factory_id": "f1",
        "issue_number": 6,
        "attempt": 1,
        "summary": "Bundle checker rejected .github/workflows/ci.yml change",
    }


async def test_only_the_latest_failed_attempt_per_ticket_is_surfaced(
    db_conn: psycopg.AsyncConnection,
) -> None:
    await _seed_factory(db_conn)
    await _seed_factory(db_conn, "f2")
    # Ticket f1#1 failed twice: only attempt 2 is actionable
    await _seed_run(db_conn, "run-a1", issue_number=1, attempt=1, age="2 hours")
    await _seed_run(db_conn, "run-a2", issue_number=1, attempt=2, age="1 hour")
    # The same issue number in another factory is a different ticket
    await _seed_run(db_conn, "run-f2-a1", factory_id="f2", issue_number=1, attempt=1)

    failed = _of_kind(await _attention(db_conn), "failed")

    assert sorted((i["run_id"], i["attempt"]) for i in failed) == [
        ("run-a2", 2),
        ("run-f2-a1", 1),
    ]


async def test_failed_runs_superseded_by_a_newer_attempt_are_hidden(
    db_conn: psycopg.AsyncConnection,
) -> None:
    await _seed_factory(db_conn)
    # Retried and now running, done, or needing a human: the failure is no longer the news
    for issue, newer_state in ((1, "running"), (2, "done"), (3, "needs_human"), (4, "queued")):
        await _seed_run(db_conn, f"run-old-{issue}", issue_number=issue, attempt=1)
        await _seed_run(
            db_conn, f"run-new-{issue}", issue_number=issue, attempt=2, state=newer_state
        )

    items = await _attention(db_conn)

    assert _of_kind(items, "failed") == []
    # The needs_human retry still surfaces exactly once under its own kind
    assert [i["run_id"] for i in _of_kind(items, "needs_human")] == ["run-new-3"]


async def test_failed_runs_older_than_seven_days_stay_out_of_the_queue(
    db_conn: psycopg.AsyncConnection,
) -> None:
    await _seed_factory(db_conn)
    await _seed_run(db_conn, "run-ancient", issue_number=1, age="8 days")
    await _seed_run(db_conn, "run-recent", issue_number=2, age="6 days")

    failed = _of_kind(await _attention(db_conn), "failed")

    assert [i["run_id"] for i in failed] == ["run-recent"]


async def test_failed_runs_are_capped_and_newest_first(
    db_conn: psycopg.AsyncConnection,
) -> None:
    await _seed_factory(db_conn)
    for n in range(1, 61):
        await _seed_run(db_conn, f"run-{n:02d}", issue_number=n, age=f"{n} minutes")

    failed = _of_kind(await _attention(db_conn), "failed")

    assert len(failed) == 50
    assert failed[0]["run_id"] == "run-01"
    assert failed[-1]["run_id"] == "run-50"


async def test_failed_run_without_summary_carries_an_empty_string(
    db_conn: psycopg.AsyncConnection,
) -> None:
    await _seed_factory(db_conn)
    await _seed_run(db_conn, "run-quiet", summary=None)
    [failed] = _of_kind(await _attention(db_conn), "failed")
    assert failed["summary"] == ""


# --- getting_started: a brand-new workstation is never a dead end ---------------------------


async def test_empty_workstation_gets_exactly_one_getting_started_item(
    db_conn: psycopg.AsyncConnection,
) -> None:
    items = await _attention(db_conn)

    [card] = _of_kind(items, "getting_started")
    assert len(items) == 1
    assert card["id"] == "getting_started"
    assert card["github_signed_in"] is False
    assert "factory" in card["summary"].lower()


async def test_getting_started_reports_github_sign_in_from_the_in_memory_vault(
    db_conn: psycopg.AsyncConnection,
) -> None:
    signed_out = GitHubTokenVault(client_id="Iv1.test")
    [card] = _of_kind(await _attention(db_conn, vault=signed_out), "getting_started")
    assert card["github_signed_in"] is False

    signed_in = GitHubTokenVault(client_id="Iv1.test")
    signed_in.set_token_for_testing("gho_mem_tok")
    [card] = _of_kind(await _attention(db_conn, vault=signed_in), "getting_started")
    assert card["github_signed_in"] is True
    # The token itself never leaves process memory
    assert "gho_mem_tok" not in repr(card)


async def test_getting_started_disappears_once_a_factory_is_registered(
    db_conn: psycopg.AsyncConnection,
) -> None:
    await _seed_factory(db_conn)
    assert _of_kind(await _attention(db_conn), "getting_started") == []
