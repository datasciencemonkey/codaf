"""#182: the chat turn route drives the Agent Bricks main agent with the unchanged SSE envelope,
and the server's read routes sit behind the main app's owner boundary (never on Path A)."""

from __future__ import annotations

import json
from typing import Any

import httpx
import psycopg
import pytest
from tests.agentbricks_support import MODEL, FakeGateway, text, tool_call

from codaf.a2ui.engine import A2UIEngine
from codaf.agentbricks.agent import AgentBricksMainAgent
from codaf.agentbricks.store import AGENTBRICKS_SCHEMA, build_engine
from codaf.api.path_a_app import create_path_a_app
from codaf.app import create_main_app
from codaf.auth.middleware import issue_csrf_token
from codaf.config import load_settings
from codaf.llm.orchestrator import AnthropicOrchestrator
from codaf.memory.conversation import owner_conversation_id
from codaf.protocols import FakeCredentialBroker

BASE_URL = "http://localhost:8000"
WS = "https://ws.cloud.databricks.com"
OBO = "obo-route-secret-182"


async def _main_agent_app(
    db_conn: psycopg.AsyncConnection, pg_dsn: str, tmp_path: Any, gateway: FakeGateway
) -> tuple[Any, AgentBricksMainAgent, dict[str, str], Any]:
    await db_conn.execute(f"DROP SCHEMA IF EXISTS {AGENTBRICKS_SCHEMA} CASCADE")
    settings = load_settings(
        {
            "CODAF_DEV_MODE": "true",
            "CODAF_OWNER_USER": "owner-42",
            "CODAF_PATH_A_SOCKET": str(tmp_path / "a.sock"),
        }
    )
    app = create_main_app(
        settings=settings, broker=FakeCredentialBroker()
    )
    engine = A2UIEngine(workspace_host="localhost:8000", db=db_conn)
    orch = AnthropicOrchestrator(conn=db_conn, workspace_host=WS, a2ui_engine=engine)
    agent = AgentBricksMainAgent(
        conn=db_conn,
        orchestrator=orch,
        a2ui_engine=engine,
        workspace_host=WS,
        engine=build_engine(pg_dsn),
        model=MODEL,
        transport=gateway.transport,
    )
    app.state.db_conn = db_conn
    app.state.a2ui_engine = engine
    app.state.orchestrator = orch
    app.state.main_agent = agent
    csrf = issue_csrf_token(settings.csrf_secret, "owner-42")
    hdrs = {
        "X-Forwarded-User": "owner-42",
        "X-Forwarded-Access-Token": OBO,
        "Origin": BASE_URL,
        "X-CoDAF-CSRF": csrf,
    }
    return app, agent, hdrs, settings


async def test_chat_turn_streams_the_main_agents_cards_and_its_invocation_is_readable(
    db_conn: psycopg.AsyncConnection, pg_dsn: str, tmp_path: Any
) -> None:
    gateway = FakeGateway([tool_call("list_factories"), text("No factories yet.")])
    app, agent, hdrs, settings = await _main_agent_app(db_conn, pg_dsn, tmp_path, gateway)
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("203.0.113.5", 44444)),
            base_url=BASE_URL,
            timeout=15.0,
        ) as client:
            accepted = await client.post(
                "/api/a2ui/turn",
                json={"mode": "ask_genie", "prompt": "List my factories"},
                headers=hdrs,
            )
            assert accepted.status_code == 202
            body = accepted.json()
            async with client.stream("GET", body["stream_url"], headers=hdrs) as sse:
                stream = "".join([chunk async for chunk in sse.aiter_text()])
            assert "Inspecting factories" in stream  # the orchestrator's progress label
            assert "No factories yet." in stream and "event: end" in stream
            assert gateway.requests[0]["headers"]["authorization"] == f"Bearer {OBO}"

            # #206: a turn without a conversation_id (or with an old thread's) appends to the
            # owner's one conversation instead of minting conv_<hex>
            assert body["conversation_id"] == owner_conversation_id("owner-42")
            again = await client.post(
                "/api/a2ui/turn",
                json={"mode": "plan_coding", "prompt": "And now?", "conversation_id": "conv_x"},
                headers=hdrs,
            )
            async with client.stream("GET", again.json()["stream_url"], headers=hdrs) as sse:
                assert "event: end" in "".join([chunk async for chunk in sse.aiter_text()])
            assert again.json()["conversation_id"] == body["conversation_id"]

            detail = await client.get(
                f"/api/a2ui/conversations/{body['conversation_id']}", headers=hdrs
            )
            assert [t["prompt"] for t in detail.json()["turns"]] == [
                "List my factories", "And now?"]
            assert "No factories yet." in json.dumps(detail.json()["turns"])

            cur = await db_conn.execute("SELECT invocation_id FROM agentbricks.invocations")
            (invocation_id,) = await cur.fetchone()  # type: ignore[misc]
            status = await client.get(
                f"/api/agentbricks/invocations/{invocation_id}", headers=hdrs
            )
            assert status.json()["status"] == "completed"
            assert status.json()["output"]["text"] == "No factories yet."
            async with client.stream(
                "GET", f"/api/agentbricks/invocations/{invocation_id}/events", headers=hdrs
            ) as replay:
                events = "".join([chunk async for chunk in replay.aiter_text()])
            assert "event: tool_call" in events and OBO not in events + status.text

            intruder = await client.get(
                f"/api/agentbricks/invocations/{invocation_id}",
                headers={"X-Forwarded-User": "someone-else"},
            )
            assert intruder.status_code == 403
    finally:
        await agent.aclose()

    path_a = create_path_a_app(settings)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=path_a), base_url="http://path-a"
    ) as client:
        missing = await client.get(f"/api/agentbricks/invocations/{invocation_id}")
    assert missing.status_code == 404


class _StaleGenie:
    """Genie One failing (with ``status``) every call that continues a conversation."""

    def __init__(self, status: int) -> None:
        self.status = status
        self.continued: list[str | None] = []

    async def ask_and_poll(self, **kwargs: Any) -> dict[str, Any]:
        self.continued.append(kwargs["conversation_id"])
        if kwargs["conversation_id"]:
            raise RuntimeError(f"MCP JSON-RPC tools/call failed ({self.status}): nope")
        n = len(self.continued)
        return {"status": "COMPLETED", "conversation_id": f"g{n}", "text": f"answer {n}"}


@pytest.mark.parametrize("status", [404, 401])
async def test_genie_mode_keeps_one_genie_conversation_and_replaces_a_stale_one(
    db_conn: psycopg.AsyncConnection, pg_dsn: str, tmp_path: Any, status: int
) -> None:
    """#206: Genie-mode turns join the owner's one conversation and continue its Genie
    conversation. A stale one (400/404/410) is replaced once with a fresh Genie conversation;
    anything else (auth, rate limit, server error) is never asked twice."""
    app, agent, hdrs, _settings = await _main_agent_app(
        db_conn, pg_dsn, tmp_path, FakeGateway([text("unused")])
    )
    genie = _StaleGenie(status)
    app.state.genie_client = genie
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("203.0.113.5", 44444)),
            base_url=BASE_URL,
            timeout=15.0,
        ) as client:
            ids, streams = [], []
            for prompt in ("Q4 ARR?", "And Q3?"):
                accepted = await client.post(
                    "/api/a2ui/turn", json={"mode": "ask_genie", "prompt": prompt}, headers=hdrs
                )
                ids.append(accepted.json()["conversation_id"])
                async with client.stream(
                    "GET", accepted.json()["stream_url"], headers=hdrs
                ) as sse:
                    streams.append("".join([chunk async for chunk in sse.aiter_text()]))
    finally:
        await agent.aclose()
    assert ids == [owner_conversation_id("owner-42")] * 2
    cur = await db_conn.execute("SELECT genie_conversation_id FROM codaf.conversations")
    if status == 404:
        assert genie.continued == [None, "g1", None]
        assert all("Turn Failed" not in s for s in streams)
        assert await cur.fetchall() == [("g3",)]
    else:
        assert genie.continued == [None, "g1"]
        assert "Turn Failed" in streams[1] and "HTTP 401" in streams[1]
        assert await cur.fetchall() == [("g1",)]
