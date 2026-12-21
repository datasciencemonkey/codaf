"""TDD (#303): New conversation, an optional fresh start; earlier conversations stay read-only.

Real app, real pgserver Postgres. The agent's own fresh start (its session, summary and the
owner's preferences) is in ``test_agentbricks_main_agent_182.py``.
"""

from __future__ import annotations

import asyncio

import psycopg
import pytest
from tests.agentbricks_support import FakeGateway, text, tool_call

from codaf.a2ui.engine import A2UIEngine
from codaf.agentbricks.store import conversation_session_id, owner_session_id
from codaf.db.migrations import VERSIONED_MIGRATIONS
from codaf.github.public_repo import PublicRepo
from codaf.interfaces.main_agent import MainAgentResult, MainAgentTurn
from codaf.memory.conversation import ConversationSummaryStore, owner_conversation_id
from test_floorplan_asks_220 import _agent_app, _client, _frames, _turns
from test_floorplan_views_198 import OWNER, _app, _conversation, _get, _json, _post, _surface


async def test_migration_187_allows_one_current_conversation_per_owner(
    db_conn: psycopg.AsyncConnection,
) -> None:
    # Block 181-189 is build-plan issue 8's (the main agent); numbering: test_migration_blocks_137
    assert (187, "conversations_per_owner") in {(v, n) for v, n, _ in VERSIONED_MIGRATIONS}
    started = """
        INSERT INTO codaf.conversations (conversation_id, team_id, launched_by, mode, started_at)
        VALUES (%s, 't1', %s, 'plan_coding', NOW())
    """
    await db_conn.execute(started, ("conv_a", OWNER))
    await db_conn.execute(started, ("conv_b", "someone-else"))
    with pytest.raises(psycopg.errors.UniqueViolation):
        await db_conn.execute(started, ("conv_c", OWNER))


async def test_the_timeline_before_the_first_new_conversation_reads_back_as_one_earlier_one(
    db_conn: psycopg.AsyncConnection,
) -> None:
    app = _app(db_conn)
    legacy = owner_conversation_id(OWNER)
    await _conversation(db_conn, "c-old", OWNER, 60)  # a thread from before #206
    await _conversation(db_conn, legacy, OWNER, 30)
    await _conversation(db_conn, "c-other", "someone-else", 0)
    await _surface(db_conn, "c-old", "surf_0", "older thread", 50)
    await _surface(db_conn, legacy, "surf_1", "validate acme/conn", 5)
    await _surface(db_conn, "c-other", "surf_x", "not mine", 1, owner="someone-else")
    assert await _json(app, "/api/conversation/earlier") == {"conversations": [], "total": 0}

    started = await _post(app, "/api/conversation/new")

    assert started.status_code == 200, started.text
    fresh = started.json()
    assert fresh["conversation_id"] not in {None, legacy} and fresh["turns"] == []
    assert await _json(app, "/api/conversation") == fresh
    # Nothing said in it yet, so another click starts nothing new
    assert (await _post(app, "/api/conversation/new")).json() == fresh
    listing = await _json(app, "/api/conversation/earlier")
    [earlier] = listing["conversations"]
    assert listing["total"] == 1
    assert (earlier["conversation_id"], earlier["turn_count"], earlier["title"]) == (
        legacy, 2, "older thread")
    assert earlier["started_at"] < earlier["ended_at"]
    view = await _json(app, f"/api/conversation/earlier/{legacy}")
    assert [t["turn_id"] for t in view["turns"]] == [
        "surf_0:owner", "surf_0", "surf_1:owner", "surf_1"]
    assert (view["conversation_id"], view["in_flight_turn_id"]) == (legacy, None)
    # Only the owner's earlier conversations read here: not the current one, not a thread
    # inside the old timeline, not another owner's
    for other in (fresh["conversation_id"], "c-old", "c-other", "nope"):
        assert (await _get(app, f"/api/conversation/earlier/{other}")).status_code == 404


async def test_each_new_conversation_files_the_last_one_newest_first(
    db_conn: psycopg.AsyncConnection,
) -> None:
    app = _app(db_conn)
    legacy = owner_conversation_id(OWNER)
    await _conversation(db_conn, legacy, OWNER, 30)
    await _surface(db_conn, legacy, "surf_1", "first chat", 20)
    first = (await _post(app, "/api/conversation/new")).json()["conversation_id"]
    await _surface(db_conn, first, "surf_2", "second chat", 0)
    second = (await _post(app, "/api/conversation/new")).json()["conversation_id"]

    listing = await _json(app, "/api/conversation/earlier")
    assert [(c["conversation_id"], c["turn_count"], c["title"])
            for c in listing["conversations"]] == [(first, 1, "second chat"),
                                                   (legacy, 1, "first chat")]
    turns = (await _json(app, f"/api/conversation/earlier/{first}"))["turns"]
    assert [t["turn_id"] for t in turns] == ["surf_2:owner", "surf_2"]
    assert (await _json(app, "/api/conversation"))["conversation_id"] == second
    # The old memory reset, kept for the API, empties the current conversation's summary
    store = ConversationSummaryStore(db_conn)
    await _turns(db_conn, second, OWNER, pairs=1)
    for conv in (first, second):
        await store.save(owner=OWNER, team_id="default", factory_id=None, conversation_id=conv,
                         summary="notes", through_seq=1, model="m")
    assert (await _post(app, "/api/conversation/memory/reset")).status_code == 204
    assert (await store.load(owner=OWNER, conversation_id=second)).text == ""
    assert (await store.load(owner=OWNER, conversation_id=first)).text == "notes"


async def test_a_reply_in_flight_holds_the_new_conversation_and_old_turns_still_resolve(
    db_conn: psycopg.AsyncConnection, pg_dsn: str
) -> None:
    ask = {"repo": "acme/conn", "intent": "add farewell(name) with a test"}
    gateway = FakeGateway([tool_call("dispatch_run", ask), text("Proposed."), text("Hello.")])
    release = asyncio.Event()

    async def held(slug: str) -> PublicRepo:
        await release.wait()
        return PublicRepo("found", slug, "main")

    app, agent, headers = await _agent_app(db_conn, pg_dsn, gateway, lookup=held)
    try:
        async with _client(app) as client:
            accepted = (await client.post("/api/a2ui/turn", headers=headers, json={
                "prompt": "validate acme/conn: add farewell(name)"})).json()
            busy = await client.post("/api/conversation/new", headers=headers)
            assert busy.status_code == 409
            assert busy.json()["detail"] == (
                "Wait for the agent's reply to finish, then start a new conversation.")
            release.set()
            async with client.stream("GET", accepted["stream_url"], headers=headers) as sse:
                assert _frames("".join([c async for c in sse.aiter_text()]))[-1][0] == "end"

            fresh = (await client.post("/api/conversation/new", headers=headers)).json()
            second = (await client.post(
                "/api/a2ui/turn", headers=headers, json={"prompt": "hello"})).json()
            async with client.stream("GET", second["stream_url"], headers=headers) as sse:
                "".join([c async for c in sse.aiter_text()])
            current = (await client.get("/api/conversation", headers=headers)).json()

            # The earlier turn's proposal is still approvable, and its receipt and run resolve
            [proposal] = [a for a in (await client.get("/api/approvals", headers=headers)).json()
                          if a["kind"] == "run_proposal"]
            [ticket] = proposal["proposal"]["runs"]
            approved = await client.post(
                f"/api/proposals/{proposal['approval_id'].split(':')[1]}/approve",
                json={"tickets": [{
                    "issue_number": ticket["issue_number"],
                    "expected_body_hash": ticket["body_hash"],
                    "expected_paths": ticket["paths"],
                    "expected_depends_on": ticket["depends_on"],
                }]},
                headers=headers,
            )
            assert approved.status_code == 200, approved.text
            [run_id] = [t["run_id"] for t in approved.json()["tickets"]]
            receipt = (await client.get(
                f"/api/approvals/{proposal['approval_id']}", headers=headers)).json()
            earlier = (await client.get(
                f"/api/conversation/earlier/{accepted['conversation_id']}", headers=headers
            )).json()
    finally:
        await agent.aclose()

    assert accepted["conversation_id"] == owner_conversation_id(OWNER)
    assert second["conversation_id"] == current["conversation_id"] == fresh["conversation_id"]
    assert [t["turn_id"] for t in current["turns"]] == [
        f"{second['surface_id']}:owner", second["surface_id"]]
    assert (receipt["status"], receipt["receipt"]) == ("approved", "Approved")
    old_turn = earlier["turns"][-1]
    assert old_turn["turn_id"] == accepted["surface_id"]
    assert (old_turn["approval_ids"], old_turn["run_ids"]) == ([proposal["approval_id"]], [run_id])
    cur = await db_conn.execute("SELECT session_id FROM agentbricks.agent_sessions")
    assert {r[0] for r in await cur.fetchall()} == {
        owner_session_id(OWNER), conversation_session_id(OWNER, fresh["conversation_id"])}


class _HeldAgent:
    """A main agent whose turn waits for the test (the follow-up event runs it inline)."""

    def __init__(self) -> None:
        self.started, self.release = asyncio.Event(), asyncio.Event()

    async def run_turn(self, turn: MainAgentTurn) -> MainAgentResult:
        self.started.set()
        await self.release.wait()
        return MainAgentResult(conversation_id="c", text="ok", surface=None)


async def test_a_follow_up_turn_holds_the_new_conversation_too(
    db_conn: psycopg.AsyncConnection,
) -> None:
    app = _app(db_conn)
    app.state.a2ui_engine = engine = A2UIEngine(workspace_host="localhost:8000", db=db_conn)
    app.state.main_agent = agent = _HeldAgent()
    card = engine.create_turn_surface(mode="ask_genie", prompt="q", answer_text="a")
    follow_up = asyncio.create_task(_post(app, "/api/a2ui/event", {
        "surface_id": card["surface_id"], "expected_seq": 1, "action": "run_genie_followup",
        "payload": {"prompt": "drill down"}}))
    await asyncio.wait_for(agent.started.wait(), 10)

    assert (await _post(app, "/api/conversation/new")).status_code == 409
    agent.release.set()
    assert (await follow_up).status_code == 200
    assert (await _post(app, "/api/conversation/new")).status_code == 200
