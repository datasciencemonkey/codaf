"""TDD (#314): Message the worker, through the real app and real Postgres.

``POST /api/runs/{run_id}/messages`` posts the owner's text to that run's own Omni session, on
the owner's credential, and records it (``codaf.worker_messages``, a ``worker_message`` event).
The worker side (delivered, the latest reply, Omni's reach) is ``test_worker_messages_314.py``.
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import httpx
import psycopg
import pytest

from codaf.auth.middleware import issue_csrf_token
from codaf.execution import omni
from codaf.execution.codaf_wrapper import message_event
from codaf.interfaces.credentials import BrokerCredentialProvider
from codaf.protocols import FakeCredentialBroker
from codaf.worker import messaging
from test_floorplan_asks_220 import _frames
from test_floorplan_views_198 import BASE_URL, OWNER, _app, _factory, _json, _run
from test_open_chat_routes_313 import PR, _chat

WSID = "7474645105283837"
HOST_A, HOST_B = "a" * 32, "b" * 32
SESSION_A, SESSION_B = "2191518998662205", "2191518998662206"
WS = "https://ws-314.cloud.databricks.com"


class _Omni:
    """The workspace Omnigent API as the owner sees it: each session's status, and its events."""

    def __init__(self) -> None:
        self.seen: list[httpx.Request] = []
        self.status: dict[str, Any] = {"status": "idle", "runner_online": True,
                                       "host_online": True}
        self.post_answer = 202

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.seen.append(request)
        path = request.url.path.removeprefix("/api/2.0/omnigent")
        host = request.headers["X-Databricks-Omnigent-Slice-Key"]
        if request.method == "GET" and path.startswith("/v1/sessions/"):
            return httpx.Response(200, json={**self.status, "host_id": host})
        if request.method == "POST" and path.endswith("/events"):
            return httpx.Response(self.post_answer, json={"queued": True})
        raise AssertionError(f"unexpected Omnigent call {request.method} {path}")

    def posts(self) -> list[tuple[str, str, Any]]:
        return [(r.url.path.rsplit("/", 2)[-2], r.headers["X-Databricks-Omnigent-Slice-Key"],
                 json.loads(r.content)) for r in self.seen if r.method == "POST"]


def _messaging_app(db: psycopg.AsyncConnection, api: _Omni) -> Any:
    app = _app(db)
    provider = BrokerCredentialProvider(FakeCredentialBroker(token="owner-token"))
    sessions = omni.OmniSessions(WS, WSID, provider, transport=httpx.MockTransport(api.handler))
    app.state.worker = SimpleNamespace(
        _target_resolver=SimpleNamespace(omni_sessions=sessions), wake=lambda: None)
    return app


async def _attempt(db: psycopg.AsyncConnection, run_id: str, *, sandbox_id: str = "sbx-1",
                   state: str = "result_ready", host_id: str | None = HOST_A,
                   session_id: str | None = SESSION_A) -> None:
    await db.execute(
        """
        INSERT INTO codaf.sandbox_attempts
          (sandbox_id, sandbox_name, run_id, attempt_id, team_id, launched_by, factory_id, state,
           launched_at, omni_host_id, omni_session_id)
        VALUES (%s, %s, %s, 'a1', 't1', %s, 'f1', %s, NOW(), %s, %s)
        """,
        (sandbox_id, f"pf-run-{run_id}", run_id, OWNER, state, host_id, session_id),
    )


async def _open_chat(db: psycopg.AsyncConnection, run_id: str = "run-a", **attempt: Any) -> None:
    await _run(db, run_id, state="in_review", pr_url=PR,
               issue_number=7 if run_id == "run-a" else 8)
    await _chat(db, run_id, sandbox_id=attempt.get("sandbox_id", "sbx-1"))
    await _attempt(db, run_id, **attempt)


async def _send(app: Any, run_id: str, text: str, key: str | None = None) -> httpx.Response:
    headers = {
        "X-Forwarded-User": OWNER,
        "Origin": BASE_URL,
        "X-CoDAF-CSRF": issue_csrf_token(app.state.settings.csrf_secret, OWNER),
        **({"Idempotency-Key": key} if key else {}),
    }
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, client=("203.0.113.5", 44444)), base_url=BASE_URL
    ) as client:
        return await client.post(f"/api/runs/{run_id}/messages", headers=headers,
                                 json={"text": text})


async def _rows(db: psycopg.AsyncConnection) -> list[dict[str, Any]]:
    cur = await db.execute("SELECT * FROM codaf.worker_messages ORDER BY sent_at")
    assert cur.description is not None
    names = [d.name for d in cur.description]
    return [dict(zip(names, r, strict=True)) for r in await cur.fetchall()]


async def _message_events(db: psycopg.AsyncConnection) -> list[tuple[str, Any]]:
    cur = await db.execute(
        "SELECT source, data FROM codaf.events WHERE type = 'worker_message' ORDER BY event_id")
    return [(str(r[0]), r[1]) for r in await cur.fetchall()]


async def test_a_message_goes_to_the_runs_own_session_as_the_owner_and_is_recorded(
    db_conn: psycopg.AsyncConnection,
) -> None:
    await _factory(db_conn)
    await _open_chat(db_conn)
    await _open_chat(db_conn, "run-b", sandbox_id="sbx-2", host_id=HOST_B, session_id=SESSION_B)
    api = _Omni()
    app = _messaging_app(db_conn, api)

    resp = await _send(app, "run-a", "Add a retry too", key="k-1")

    assert resp.status_code == 200, resp.text
    view = resp.json()
    assert (view["run_id"], view["text"], view["state"], view["reason"]) == (
        "run-a", "Add a retry too", "sent", None)
    assert (view["via"], view["mcp_client"]) == ("app", None)  # #346: sent from PartyFact
    assert messaging.MESSAGE_ID_RE.fullmatch(view["message_id"])
    # Only run-a's own session, on its own host, in the wrapper's message shape
    assert api.posts() == [(SESSION_A, HOST_A, message_event("Add a retry too"))]
    [row] = await _rows(db_conn)
    assert (row["sent_by"], row["run_id"], row["text"], row["state"], row["accepted"]) == (
        OWNER, "run-a", "Add a retry too", "sent", True)
    assert (row["omni_session_id"], row["sent_at"].isoformat()) == (SESSION_A, view["sent_at"])
    assert await _message_events(db_conn) == [("human", view)]
    chat = (await _json(app, "/api/floor/runs/run-a"))["chat"]
    assert (chat["can_message"], chat["message_blocked_reason"]) == (True, None)
    assert (chat["latest_message"], chat["latest_reply"]) == (view, None)
    # A repeat with the same key is the same message: nothing is posted again
    again = await _send(app, "run-a", "Add a retry too", key="k-1")
    assert again.json() == view and len(api.posts()) == 1
    assert (await _send(app, "run-a", "Something else", key="k-1")).status_code == 422


@pytest.mark.parametrize(
    ("status", "post_answer", "reason", "accepted"),
    [
        ({}, 403, messaging.SIGN_IN, False),  # the owner's sign-in ran out (live, #311)
        ({"runner_online": False, "host_online": False}, 202, messaging.WORKER_OFFLINE, False),
        # parked on a terminal prompt: a message would answer it unseen
        ({"status": "running", "blocked_on": {"kind": "prompt"}}, 202,
         messaging.WORKER_PROMPTED, False),
        # Omni did not answer the post: it may have queued it, so the transcript decides
        ({}, 503, messaging.UNSURE, None),
    ],
)
async def test_a_message_that_cannot_reach_the_worker_is_recorded_failed_with_the_reason(
    db_conn: psycopg.AsyncConnection, status: dict[str, Any], post_answer: int, reason: str,
    accepted: bool | None,
) -> None:
    await _factory(db_conn)
    await _open_chat(db_conn)
    api = _Omni()
    api.status.update(status)
    api.post_answer = post_answer
    app = _messaging_app(db_conn, api)

    resp = await _send(app, "run-a", "Add a retry too")

    assert resp.status_code == 200, resp.text
    assert (resp.json()["state"], resp.json()["reason"]) == ("failed", reason)
    [row] = await _rows(db_conn)
    assert (row["state"], row["reason"], row["accepted"]) == ("failed", reason, accepted)
    assert [data["state"] for _, data in await _message_events(db_conn)] == ["failed"]


async def test_a_working_run_takes_messages_while_its_task_runs(
    db_conn: psycopg.AsyncConnection,
) -> None:
    await _factory(db_conn)
    await _run(db_conn, "run-a", state="running")
    await _attempt(db_conn, "run-a", state="launched")
    api = _Omni()
    app = _messaging_app(db_conn, api)

    api.status["status"] = "running"
    assert (await _send(app, "run-a", "Use httpx, not requests")).json()["state"] == "sent"
    api.status["status"] = "idle"  # the task has not started yet, or has just ended
    idle = (await _send(app, "run-a", "And add tests")).json()
    assert (idle["state"], idle["reason"]) == ("failed", messaging.BETWEEN_TURNS)
    assert [text for _, _, text in api.posts()] == [message_event("Use httpx, not requests")]


async def _starting(db: psycopg.AsyncConnection) -> None:
    await _run(db, "run-a", state="running")
    await _attempt(db, "run-a", state="prepared", session_id=None)


async def _headless(db: psycopg.AsyncConnection) -> None:
    await _run(db, "run-a", state="running")
    await _attempt(db, "run-a", state="launched", host_id=None, session_id=None)


async def _closing(db: psycopg.AsyncConnection) -> None:
    await _open_chat(db)
    await db.execute("UPDATE codaf.run_chats SET state = 'closing'")


async def _closed(db: psycopg.AsyncConnection) -> None:
    await _open_chat(db)
    await db.execute("UPDATE codaf.run_chats SET state = 'closed'")


async def _stopped(db: psycopg.AsyncConnection) -> None:
    await _run(db, "run-a", state="failed")
    await _attempt(db, "run-a", state="failed")


async def _shared_session(db: psycopg.AsyncConnection) -> None:
    # Another run's attempt claims the same session id: the app sends nothing to either
    await _open_chat(db)
    await _run(db, "run-b", state="failed", issue_number=8)
    await _attempt(db, "run-b", sandbox_id="sbx-2", state="failed")


@pytest.mark.parametrize(
    ("setup", "reason"),
    [
        (_starting, messaging.STARTING),
        (_headless, messaging.HEADLESS),
        (_closing, messaging.CHAT_CLOSING),
        (_closed, messaging.CHAT_CLOSED),
        (_stopped, messaging.STOPPED),
        (_shared_session, messaging.UNKNOWN_SESSION),
    ],
)
async def test_a_worker_that_is_not_reachable_takes_no_message_and_says_why(
    db_conn: psycopg.AsyncConnection, setup: Any, reason: str
) -> None:
    await _factory(db_conn)
    await setup(db_conn)
    api = _Omni()
    app = _messaging_app(db_conn, api)

    chat = (await _json(app, "/api/floor/runs/run-a"))["chat"]
    assert (chat["can_message"], chat["message_blocked_reason"]) == (False, reason)
    refused = await _send(app, "run-a", "Add a retry too")
    assert refused.status_code == 409 and refused.json()["detail"] == reason
    assert api.seen == [] and await _rows(db_conn) == []
    assert (await _send(app, "run-gone", "hi")).status_code == 404


def test_a_message_that_claude_would_read_as_a_command_reaches_it_as_text() -> None:
    for text in ("/clear", "  !rm -rf build", "# remember this"):
        assert messaging.posted_text(text) == messaging.OWNER_PREFIX + text.strip()
    assert messaging.posted_text("Add a retry too") == "Add a retry too"
    # Omnigent takes a pasted message of at most 8,000 characters, prefix included
    assert messaging.fits_omni("x" * 8000) and not messaging.fits_omni("/" + "x" * 7999)


async def test_messages_and_replies_are_frames_on_the_run_stream_and_show_on_the_run(
    db_conn: psycopg.AsyncConnection,
) -> None:
    await _factory(db_conn)
    await _run(db_conn, "run-a", state="running")
    await _attempt(db_conn, "run-a", state="launched")
    api = _Omni()
    api.status["status"] = "running"
    app = _messaging_app(db_conn, api)
    app.state.sse_poll_interval = 0.02
    sent = (await _send(app, "run-a", "Add a retry too")).json()
    at = "2026-12-22T10:00:05+00:00"
    for source, kind, data in (
        ("worker", "worker_message", {**sent, "state": "delivered"}),
        # agent-written: kept as untrusted text, folded and clipped for the bubble
        ("worker", "worker_reply", {"text": "Done: retries\n\nadded.", "at": at,
                                    "untrusted": True}),
    ):
        await db_conn.execute(
            """
            INSERT INTO codaf.events (team_id, launched_by, factory_id, run_id, source, type, data)
            VALUES ('t1', %s, 'f1', 'run-a', %s, %s, %s::jsonb)
            """,
            (OWNER, source, kind, json.dumps(data)),
        )
    reply = {"run_id": "run-a", "text": "Done: retries added.", "at": at}
    assert (await _json(app, "/api/floor/runs/run-a"))["chat"]["latest_reply"] == reply

    await db_conn.execute("UPDATE codaf.runs SET state = 'failed'")  # the stream then ends
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, client=("203.0.113.5", 44444)),
        base_url=BASE_URL, timeout=10.0,
    ) as client, client.stream(
        "GET", "/api/floor/runs/run-a/stream", headers={"X-Forwarded-User": OWNER}
    ) as sse:
        frames = _frames("".join([chunk async for chunk in sse.aiter_text()]))
    assert [(e, d) for e, d in frames if e.startswith("worker_")] == [
        ("worker_message", sent), ("worker_message", {**sent, "state": "delivered"}),
        ("worker_reply", reply)]
