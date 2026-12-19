"""TDD tests for #107: one truthful worker signal in /api/worker/status and /api/attention."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import httpx
import psycopg
import pytest

from codaf.api import attention as attention_api
from codaf.app import create_main_app
from codaf.auth.middleware import issue_csrf_token
from codaf.config import load_settings
from codaf.db.webauthn_store import PostgresWebAuthnStore
from codaf.protocols import FakeCredentialBroker

BASE_URL = "http://localhost:8000"


class _StubWorker:
    paused = False
    is_leader = True
    epoch = 7


async def _get(
    db_conn: psycopg.AsyncConnection, path: str, *, worker: Any | None = None
) -> dict[str, Any]:
    settings = load_settings({"CODAF_DEV_MODE": "true", "CODAF_OWNER_USER": "owner-42"})
    app = create_main_app(
        settings=settings,
        webauthn_store=PostgresWebAuthnStore(db_conn),
        broker=FakeCredentialBroker(),
    )
    app.state.db_conn = db_conn
    if worker is not None:
        app.state.worker = worker
    csrf = issue_csrf_token(settings.csrf_secret, "owner-42")
    headers = {"X-Forwarded-User": "owner-42", "Origin": BASE_URL, "X-CoDAF-CSRF": csrf}
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, client=("203.0.113.5", 44444)),
        base_url=BASE_URL,
    ) as client:
        resp = await client.get(path, headers=headers)
    assert resp.status_code == 200
    return dict(resp.json())


async def _status(db_conn: psycopg.AsyncConnection, *, worker: Any | None = None) -> dict[str, Any]:
    return await _get(db_conn, "/api/worker/status", worker=worker)


async def _stale_items(db_conn: psycopg.AsyncConnection) -> list[dict[str, Any]]:
    items = (await _get(db_conn, "/api/attention"))["items"]
    return [i for i in items if i["kind"] == "stale_heartbeat"]


async def _seed_heartbeat(
    db_conn: psycopg.AsyncConnection, age: str, *, worker_id: str = "worker-qa"
) -> None:
    await db_conn.execute(
        """
        INSERT INTO codaf.heartbeat (worker_id, fencing_epoch, at, auth_state)
        VALUES (%s, 3, NOW() - %s::interval, 'RUNNING')
        """,
        (worker_id, age),
    )


# --- /api/worker/status reports heartbeat age and online ------------------------------------


async def test_no_heartbeat_row_is_unknown_not_a_false_offline_alarm(
    db_conn: psycopg.AsyncConnection,
) -> None:
    # A fresh install whose worker has never written a heartbeat
    status = await _status(db_conn)

    assert status["online"] is None
    assert status["heartbeat_age_seconds"] is None
    assert await _stale_items(db_conn) == []


async def test_existing_worker_fields_are_unchanged(db_conn: psycopg.AsyncConnection) -> None:
    await _seed_heartbeat(db_conn, "9 minutes")
    worker = _StubWorker()
    worker.paused = True

    status = await _status(db_conn, worker=worker)

    assert status["paused"] is True
    assert status["is_leader"] is True
    assert status["epoch"] == 7
    # Paused and offline are reported independently; the UI decides which one leads
    assert status["online"] is False

    bare = await _status(db_conn)
    assert (bare["paused"], bare["is_leader"], bare["epoch"]) == (False, False, None)


async def test_newest_heartbeat_wins_when_an_old_worker_id_lingers(
    db_conn: psycopg.AsyncConnection,
) -> None:
    await _seed_heartbeat(db_conn, "2 days", worker_id="codaf-worker-old")
    await _seed_heartbeat(db_conn, "15 seconds", worker_id="codaf-worker-1")

    status = await _status(db_conn)

    assert status["online"] is True
    assert status["heartbeat_age_seconds"] < 60
    assert await _stale_items(db_conn) == []


# --- one threshold, one helper: /api/worker/status agrees with /api/attention ---------------


def test_the_stale_threshold_is_three_whole_minutes() -> None:
    # The one place the threshold value and its edge are asserted (lowest layer). Whole seconds,
    # so the reported age and the online verdict can never disagree at the edge.
    assert attention_api.STALE_HEARTBEAT_SECONDS == 180
    assert isinstance(attention_api.STALE_HEARTBEAT_SECONDS, int)

    def beat(age: int) -> attention_api.WorkerHeartbeat:
        return attention_api.WorkerHeartbeat("w", 1, datetime.now(UTC), age_seconds=age)

    assert beat(180).online is True
    assert beat(181).online is False


@pytest.mark.parametrize(
    ("age", "online", "low", "high"),
    [("20 seconds", True, 20, 40), ("9 minutes", False, 540, 560)],
)
async def test_worker_status_matches_the_attention_stale_heartbeat_item(
    db_conn: psycopg.AsyncConnection, age: str, online: bool, low: int, high: int
) -> None:
    await _seed_heartbeat(db_conn, age)

    status = await _status(db_conn)
    stale = await _stale_items(db_conn)

    assert isinstance(status["heartbeat_age_seconds"], int)
    assert low <= status["heartbeat_age_seconds"] < high
    assert status["online"] is online
    assert bool(stale) is (not online)
    if stale:
        assert abs(stale[0]["age_seconds"] - status["heartbeat_age_seconds"]) <= 1


async def test_both_endpoints_read_the_same_threshold(
    db_conn: psycopg.AsyncConnection, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _seed_heartbeat(db_conn, "60 seconds")
    assert (await _status(db_conn))["online"] is True
    assert await _stale_items(db_conn) == []

    # Tightening the one shared threshold flips both surfaces together
    monkeypatch.setattr(attention_api, "STALE_HEARTBEAT_SECONDS", 30)

    assert (await _status(db_conn))["online"] is False
    [item] = await _stale_items(db_conn)
    assert item["age_seconds"] >= 60
