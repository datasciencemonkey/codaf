"""TDD tests for Anthropic SDK Tool Runner Orchestrator (#29) on real Postgres 16.2."""

from __future__ import annotations

import json

import httpx2
import psycopg

from codaf.a2ui.engine import A2UIEngine
from codaf.db.repos import FactoryConfig, FactoryRepo
from codaf.llm.orchestrator import (
    BOUNDED_TOOL_NAMES,
    DEFAULT_ORCHESTRATOR_MODEL,
    AnthropicOrchestrator,
)
from codaf.memory.preferences import PreferenceStore
from codaf.protocols import FakeCredentialBroker


async def test_anthropic_orchestrator_tool_runner_executes_bounded_tools_and_adaptive_thinking(
    db_conn: psycopg.AsyncConnection,
) -> None:
    await FactoryRepo(db_conn).upsert_factory(
        factory_id="codaf-live",
        team_id="t1",
        launched_by="owner-42",
        owner="owner-42",
        name="CoDAF Live",
        config=FactoryConfig(
            intent="Ship Databricks Apps",
            repo="datasciencemonkey/codaf",
            engine="omc-autopilot",
        ),
    )
    pref = await PreferenceStore(db_conn).suggest_quarantined(
        principal="owner_browser",
        team_id="t1",
        owner="owner-42",
        factory_id="codaf-live",
        pref_key="briefness",
        value_text="Keep answers concise",
        raw_signal="be brief",
        source_type="human_prefer",
    )
    await PreferenceStore(db_conn).activate(
        pref_id=pref["pref_id"], owner="owner-42", principal="owner_browser"
    )

    seen_requests: list[dict] = []

    def mock_handler(request: httpx2.Request) -> httpx2.Response:
        body = json.loads(request.content.decode("utf-8"))
        seen_requests.append(
            {
                "url": str(request.url),
                "model": body["model"],
                "thinking": body.get("thinking"),
                "output_config": body.get("output_config"),
                "cache_control": body.get("cache_control"),
                "system": body.get("system"),
                "tool_names": [t["name"] for t in body.get("tools", [])],
                "messages": body["messages"],
            }
        )
        if len(seen_requests) == 1:
            # Turn 1: model invokes bounded read-only list_factories tool
            return httpx2.Response(
                200,
                json={
                    "id": "msg_1",
                    "type": "message",
                    "role": "assistant",
                    "model": DEFAULT_ORCHESTRATOR_MODEL,
                    "content": [
                        {
                            "type": "tool_use",
                            "id": "toolu_1",
                            "name": "list_factories",
                            "input": {},
                        }
                    ],
                    "stop_reason": "tool_use",
                    "stop_sequence": None,
                    "usage": {
                        "input_tokens": 120,
                        "output_tokens": 40,
                        "cache_read_input_tokens": 80,
                    },
                },
            )
        # Turn 2: model sees Postgres tool_result and returns final response
        return httpx2.Response(
            200,
            json={
                "id": "msg_2",
                "type": "message",
                "role": "assistant",
                "model": DEFAULT_ORCHESTRATOR_MODEL,
                "content": [
                    {
                        "type": "text",
                        "text": "Found 1 factory: CoDAF Live (engine=omc-autopilot).",
                    }
                ],
                "stop_reason": "end_turn",
                "stop_sequence": None,
                "usage": {"input_tokens": 200, "output_tokens": 30, "cache_read_input_tokens": 120},
            },
        )

    orch = AnthropicOrchestrator(
        conn=db_conn,
        workspace_host="https://ws.cloud.databricks.com",
        a2ui_engine=A2UIEngine(workspace_host="ws.cloud.databricks.com"),
        broker=FakeCredentialBroker(token="broker-tok"),
        transport=httpx2.MockTransport(mock_handler),
    )

    res = await orch.run_turn(
        owner_user="owner-42",
        mode="ask_genie",
        prompt="List my factories",
        factory_id="codaf-live",
        obo_token="obo-fresh",
    )

    assert len(seen_requests) == 2
    first = seen_requests[0]
    assert first["url"] == "https://ws.cloud.databricks.com/ai-gateway/anthropic/v1/messages"
    assert first["model"] == "claude-opus-5-5"
    assert first["thinking"] == {"type": "adaptive"}
    assert first["output_config"] == {"effort": "high"}
    assert first["cache_control"] == {"type": "ephemeral"}
    assert "Keep answers concise" in str(first["system"])
    # Strictly bounded tool set — ZERO Bash/Read/Write/Edit tools in the privileged app!
    assert set(first["tool_names"]) == BOUNDED_TOOL_NAMES
    assert not ({"bash", "edit", "write", "read", "shell"} & set(first["tool_names"]))

    # Turn 2 received real Postgres factory row in tool_result!
    tool_result_msg = json.dumps(seen_requests[1]["messages"])
    assert "codaf-live" in tool_result_msg
    assert "omc-autopilot" in tool_result_msg

    assert res.refused is False
    assert "CoDAF Live" in res.text
    assert res.envelope["envelope_seq"] == 1
    assert res.cache_read_input_tokens == 120


async def test_anthropic_orchestrator_handles_refusal_stop_reason_safely(
    db_conn: psycopg.AsyncConnection,
) -> None:
    def refusal_handler(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(
            200,
            json={
                "id": "msg_refusal",
                "type": "message",
                "role": "assistant",
                "model": DEFAULT_ORCHESTRATOR_MODEL,
                "content": [],
                "stop_reason": "refusal",
                "stop_details": {"type": "refusal", "category": "cyber", "explanation": "blocked"},
                "stop_sequence": None,
                "usage": {"input_tokens": 50, "output_tokens": 5},
            },
        )

    orch = AnthropicOrchestrator(
        conn=db_conn,
        workspace_host="https://ws.cloud.databricks.com",
        a2ui_engine=A2UIEngine(workspace_host="ws.cloud.databricks.com"),
        broker=FakeCredentialBroker(),
        transport=httpx2.MockTransport(refusal_handler),
    )
    res = await orch.run_turn(
        owner_user="owner-42",
        mode="ask_genie",
        prompt="bad prompt",
        obo_token="obo-fresh",
    )
    assert res.refused is True
    assert res.stop_reason == "refusal"
    assert "cyber" in res.text
