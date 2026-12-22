"""TDD (#313): the open chat through the real app and real Postgres.

The worker side (closing, pushing) is ``test_worker_open_chat_313.py``; here the routes ask for
it, and the views and the run stream report it.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx
import psycopg
import pytest

from codaf.worker import chats
from test_floorplan_asks_220 import _frames
from test_floorplan_views_198 import (
    BASE_URL,
    OWNER,
    _app,
    _factory,
    _get,
    _json,
    _post,
    _run,
    _secure_code_broker,
)
from test_reusable_sandbox_routes_290 import BOX, _ready_box, _rig
from test_run_archive_266 import _delete

PR = "https://github.com/acme/conn/pull/4"


async def _chat(db: psycopg.AsyncConnection, run_id: str, *, sandbox_id: str = "sbx-1",
                **over: Any) -> None:
    cols = {"state": "open", "worker_busy": False, "pr_number": 4, "pr_url": PR,
            "push_held_reason": None, "follow_up_prs": "[]", **over}
    await db.execute(
        """
        INSERT INTO codaf.run_chats
          (run_id, team_id, launched_by, factory_id, state, sandbox_id, attempt_id, worker_pid,
           worker_branch, repo, base_branch, title, ticket_paths, allowed_paths, closes_at,
           head_branch, pr_number, pr_url, tree_base_sha, tree_base_worker_head, worker_busy,
           push_held_reason, follow_up_prs, last_push_at)
        VALUES (%s, 't1', %s, 'f1', %s, %s, 'a1', '4242', 'codaf/7-x', 'acme/conn', 'main',
                'Do it', ARRAY['**'], ARRAY['**'], NOW() + INTERVAL '20 hours',
                'codaf/7-x', %s, %s, %s, %s, %s, %s, %s::jsonb, NOW())
        """,
        (run_id, OWNER, cols["state"], sandbox_id, cols["pr_number"], cols["pr_url"], "b" * 40,
         "b" * 40, cols["worker_busy"], cols["push_held_reason"], cols["follow_up_prs"]),
    )


async def _update(db: psycopg.AsyncConnection, run_id: str, done: str,
                  matters: list[dict[str, str]] | None = None) -> None:
    await db.execute(
        """
        INSERT INTO codaf.events (team_id, launched_by, factory_id, run_id, source, type, data)
        VALUES ('t1', %s, 'f1', %s, 'worker', 'pr_updated', %s::jsonb)
        """,
        (OWNER, run_id, json.dumps({"pr": {"number": 4, "url": PR}, "update": {
            "at": "2026-12-22T10:00:00+00:00", "done": done, "you": None,
            "matters": matters or []}})),
    )


async def _close_state(db: psycopg.AsyncConnection, run_id: str) -> tuple[Any, ...]:
    cur = await db.execute(
        "SELECT state, close_reason FROM codaf.run_chats WHERE run_id = %s", (run_id,))
    row = await cur.fetchone()
    assert row is not None
    return tuple(row)


async def test_close_asks_the_worker_and_mid_reply_needs_the_owners_confirmation(
    db_conn: psycopg.AsyncConnection,
) -> None:
    await _factory(db_conn)
    await _run(db_conn, "run-a", state="in_review", pr_url=PR)
    await _chat(db_conn, "run-a", worker_busy=True)
    app = _app(db_conn)

    busy = await _post(app, "/api/runs/run-a/close", {})
    assert busy.status_code == 409 and "mid-reply" in busy.json()["detail"]
    assert await _close_state(db_conn, "run-a") == ("open", None)

    for _ in range(2):  # a repeat while it closes answers the same
        closing = await _post(app, "/api/runs/run-a/close", {"stop_turn": True})
        assert closing.status_code == 200, closing.text
        chat = closing.json()["chat"]
        assert (chat["state"], chat["can_close"], chat["worker_busy"]) == (
            "closing", False, None)
    assert await _close_state(db_conn, "run-a") == ("closing", chats.OWNER_CLOSED)
    # A closing chat takes no message (#314)
    assert (await _post(app, "/api/runs/run-a/messages", {"text": "hi"})).status_code == 409


async def test_a_no_changes_run_is_retried_only_once_its_chat_closed(
    db_conn: psycopg.AsyncConnection,
) -> None:
    await _factory(db_conn)
    await _run(db_conn, "run-a", state="needs_human", summary="No changes")
    await _chat(db_conn, "run-a", pr_number=None, pr_url=None)
    app = _app(db_conn)
    assert (await _json(app, "/api/floor/runs/run-a"))["can_retry"] is False
    refused = await _post(app, "/api/runs/run-a/retry")
    assert refused.status_code == 409 and "chat" in refused.json()["detail"]
    await db_conn.execute("UPDATE codaf.run_chats SET state = 'closed'")
    assert (await _post(app, "/api/runs/run-a/retry")).status_code == 200


async def test_the_run_shows_its_open_chat_its_updates_and_the_live_omni_link(
    db_conn: psycopg.AsyncConnection,
) -> None:
    await _factory(db_conn)
    await _run(db_conn, "run-a", state="in_review", pr_url=PR)
    await _chat(db_conn, "run-a", push_held_reason=chats.SIGN_IN_TO_KEEP,
                follow_up_prs=json.dumps([{"number": 9, "url": PR[:-1] + "9"}]))
    await db_conn.execute(
        """
        INSERT INTO codaf.sandbox_attempts
          (sandbox_id, sandbox_name, run_id, attempt_id, team_id, launched_by, factory_id, state,
           launched_at, result_at, omni_host_id, omni_session_id)
        VALUES ('sbx-1', 'pf-run-run-a', 'run-a', 'a1', 't1', %s, 'f1', 'result_ready', NOW(),
                NOW(), %s, '2191518998662205')
        """,
        (OWNER, "a" * 32),
    )
    await _update(db_conn, "run-a", "Opened it.")
    await _update(db_conn, "run-a", "Added retries.",
                  [{"kind": "dependency", "text": "Changes dependencies: uv.lock"}])
    # The sign-in has less than an hour left: the open chat warns before it stops
    app = _app(db_conn, broker=_secure_code_broker("RUNNING", 1200))

    run = await _json(app, "/api/floor/runs/run-a")
    chat = run["chat"]
    assert (chat["state"], chat["can_close"], chat["worker_busy"]) == ("open", True, False)
    assert chat["closes_at"] and chat["last_push_at"] and chat["closed_reason"] is None
    assert chat["push_held_reason"] == chats.SIGN_IN_TO_KEEP
    assert [p["number"] for p in chat["follow_up_prs"]] == [9]
    assert [u["done"] for u in run["updates"]] == ["Added retries.", "Opened it."]  # newest first
    assert run["updates"][0]["matters"][0]["kind"] == "dependency"
    assert run["omni_session"]["state"] == "live" and run["sandbox"]["state"] == "running"
    assert run["needs_you"]["reason"] == "sign_in"


async def test_the_run_stream_stays_open_while_the_chat_is_and_ends_after_chat_closed(
    db_conn: psycopg.AsyncConnection,
) -> None:
    await _factory(db_conn)
    await _run(db_conn, "run-a", state="in_review", pr_url=PR)
    await _chat(db_conn, "run-a")
    app = _app(db_conn)
    app.state.sse_poll_interval = 0.02

    async def later() -> None:
        await asyncio.sleep(0.3)  # the shipped run's stream is still open
        await _update(db_conn, "run-a", "Added retries.")
        await asyncio.sleep(0.2)
        await db_conn.execute(
            """
            WITH closed AS (
                UPDATE codaf.run_chats SET state = 'closed', close_reason = %s
                WHERE run_id = 'run-a' RETURNING run_id
            )
            INSERT INTO codaf.events (team_id, launched_by, factory_id, run_id, source, type, data)
            SELECT 't1', %s, 'f1', run_id, 'worker', 'chat_closed', %s::jsonb FROM closed
            """,
            (chats.OWNER_CLOSED, OWNER, json.dumps({"reason": chats.OWNER_CLOSED})),
        )

    writer = asyncio.create_task(later())
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, client=("203.0.113.5", 44444)),
        base_url=BASE_URL, timeout=10.0,
    ) as client, client.stream(
        "GET", "/api/floor/runs/run-a/stream", headers={"X-Forwarded-User": OWNER}
    ) as sse:
        frames = _frames("".join([chunk async for chunk in sse.aiter_text()]))
    await writer
    events = [event for event, _ in frames]
    assert events[-3:] == ["pr_updated", "chat_closed", "run_end"]
    pr_updated = dict(frames)["pr_updated"]
    assert (pr_updated["pr"]["number"], pr_updated["update"]["done"]) == (4, "Added retries.")
    assert dict(frames)["chat_closed"]["reason"] == chats.OWNER_CLOSED


@pytest.mark.parametrize("how", ["archive", "delete_sandbox"])
async def test_archiving_the_run_or_deleting_its_sandbox_closes_the_chat_first(
    db_conn: psycopg.AsyncConnection, how: str
) -> None:
    app, client = await _rig(db_conn)
    await _factory(db_conn)
    await _run(db_conn, "run-a", state="in_review", pr_url=PR)
    await _ready_box(db_conn, client)
    await _chat(db_conn, "run-a", sandbox_id=BOX)
    [box] = (await _json(app, "/api/agent"))["sandboxes"]["sandboxes"]
    assert (box["active_runs"], box["can_delete"]) == (1, True)  # the UI warns: 1 open chat
    assert box["capacity"] == 4  # #315: it takes runs while fewer than 4 are active

    if how == "archive":
        resp = await _post(app, "/api/runs/run-a/archive")
        reason = chats.ARCHIVED
    else:
        resp = await _delete(app, f"/api/sandboxes/{BOX}")
        reason = chats.SANDBOX_DELETED
    assert resp.status_code == 200, resp.text
    assert await _close_state(db_conn, "run-a") == ("closing", reason)
    assert (await _get(app, "/api/floor/runs/run-a")).json()["chat"]["state"] == "closing"
