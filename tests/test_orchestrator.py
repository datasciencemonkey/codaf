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
    assert first["output_config"] == {"effort": "medium"}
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
    assert res.cache_read_input_tokens == 200  # 80 (iter 1) + 120 (iter 2)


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


async def test_orchestrator_multi_turn_preserves_thinking_blocks_and_persists_a2ui_surfaces(
    db_conn: psycopg.AsyncConnection,
) -> None:
    """#64 & #68: Multi-turn replays verbatim thinking blocks & surfaces survive engine restart."""
    seen_payloads: list[dict] = []

    def two_turn_handler(request: httpx2.Request) -> httpx2.Response:
        body = json.loads(request.content.decode("utf-8"))
        seen_payloads.append(body)
        if len(seen_payloads) == 1:
            return httpx2.Response(
                200,
                json={
                    "id": "msg_t1",
                    "type": "message",
                    "role": "assistant",
                    "model": DEFAULT_ORCHESTRATOR_MODEL,
                    "content": [
                        {
                            "type": "thinking",
                            "thinking": "Verify revenue > 1000 AND cost < 500.",
                            "signature": "sig_exact_opaque_123",
                        },
                        {
                            "type": "text",
                            "text": "SQL filter verified: revenue > 1000 AND cost < 500.",
                        },
                    ],
                    "stop_reason": "end_turn",
                    "stop_sequence": None,
                    "usage": {"input_tokens": 100, "output_tokens": 25},
                },
            )
        return httpx2.Response(
            200,
            json={
                "id": "msg_t2",
                "type": "message",
                "role": "assistant",
                "model": DEFAULT_ORCHESTRATOR_MODEL,
                "content": [
                    {
                        "type": "text",
                        "text": "Follow-up answered using turn 1 context.",
                    }
                ],
                "stop_reason": "end_turn",
                "stop_sequence": None,
                "usage": {"input_tokens": 160, "output_tokens": 20},
            },
        )

    engine_before_restart = A2UIEngine(workspace_host="ws.cloud.databricks.com", db=db_conn)
    orch1 = AnthropicOrchestrator(
        conn=db_conn,
        workspace_host="https://ws.cloud.databricks.com",
        a2ui_engine=engine_before_restart,
        broker=FakeCredentialBroker(),
        transport=httpx2.MockTransport(two_turn_handler),
    )

    turn1 = await orch1.run_turn(
        owner_user="owner-42",
        mode="ask_genie",
        prompt="Check revenue > 1000 AND cost < 500",
        obo_token="obo-1",
    )
    assert turn1.conversation_id.startswith("conv_")
    # SQL operators `<` and `>` preserved cleanly (not stripped!)
    children = turn1.envelope["message"]["updateComponents"]["components"][0]["children"]
    md_text = next(c for c in children if c["component"] == "Markdown")["props"]["text"]
    assert "revenue > 1000 AND cost < 500" in md_text

    # Simulate process restart: brand new A2UIEngine + AnthropicOrchestrator instance!
    engine_after_restart = A2UIEngine(workspace_host="ws.cloud.databricks.com", db=db_conn)
    recovered = await engine_after_restart.get_surface_async(turn1.envelope["surface_id"])
    assert recovered is not None
    assert recovered.current_seq == 1

    orch2 = AnthropicOrchestrator(
        conn=db_conn,
        workspace_host="https://ws.cloud.databricks.com",
        a2ui_engine=engine_after_restart,
        broker=FakeCredentialBroker(),
        transport=httpx2.MockTransport(two_turn_handler),
    )
    turn2 = await orch2.run_turn(
        owner_user="owner-42",
        mode="ask_genie",
        prompt="Break down by region",
        conversation_id=turn1.conversation_id,
        obo_token="obo-1",
    )
    assert turn2.conversation_id == turn1.conversation_id
    # Turn 2 replayed Turn 1's verbatim assistant thinking + signature block byte-identically!
    replayed_msgs = seen_payloads[1]["messages"]
    assert len(replayed_msgs) == 3
    assert replayed_msgs[1]["role"] == "assistant"
    assert replayed_msgs[1]["content"][0] == {
        "type": "thinking",
        "thinking": "Verify revenue > 1000 AND cost < 500.",
        "signature": "sig_exact_opaque_123",
    }


async def test_grounded_structured_draft_tickets_and_render_surface_repair(
    db_conn: psycopg.AsyncConnection,
) -> None:
    """#67 & #68: Grounded draft_tickets rejects out-of-scope paths; render_surface validates."""
    import pytest

    await FactoryRepo(db_conn).upsert_factory(
        factory_id="f-scoped",
        team_id="t1",
        launched_by="owner-42",
        owner="owner-42",
        name="Scoped Factory",
        config=FactoryConfig(
            intent="Only touch backend/codaf/**",
            repo="datasciencemonkey/codaf",
            allowed_paths=["backend/codaf/**"],
        ),
    )
    await db_conn.execute(
        """
        INSERT INTO codaf.tickets
          (factory_id, issue_number, team_id, launched_by, title, body_hash, paths, depends_on)
        VALUES ('f-scoped', 10, 't1', 'owner-42', 'Existing prereq', 'h10',
                ARRAY['backend/codaf/app.py'], '{}')
        """
    )

    draft_responses: list[dict] = [
        {
            "tickets": [
                {
                    "title": "Add metrics endpoint",
                    "goal": "Expose Prometheus counters",
                    "acceptance_criteria": ["Returns 200"],
                    "declared_paths": ["backend/codaf/api/metrics.py"],
                    "depends_on": [10],
                }
            ]
        },
        {
            "tickets": [
                {
                    "title": "Sneaky workflow edit",
                    "goal": "Escape scope",
                    "acceptance_criteria": ["Bad"],
                    "declared_paths": [".github/workflows/ci.yml"],
                    "depends_on": [],
                }
            ]
        },
    ]
    seen_draft_reqs: list[dict] = []

    def draft_handler(request: httpx2.Request) -> httpx2.Response:
        body = json.loads(request.content.decode("utf-8"))
        seen_draft_reqs.append(body)
        payload = draft_responses.pop(0)
        return httpx2.Response(
            200,
            json={
                "id": "msg_draft",
                "type": "message",
                "role": "assistant",
                "model": DEFAULT_ORCHESTRATOR_MODEL,
                "content": [{"type": "text", "text": json.dumps(payload)}],
                "stop_reason": "end_turn",
                "stop_sequence": None,
                "usage": {"input_tokens": 90, "output_tokens": 50},
            },
        )

    engine = A2UIEngine(workspace_host="ws.cloud.databricks.com", db=db_conn)
    orch = AnthropicOrchestrator(
        conn=db_conn,
        workspace_host="https://ws.cloud.databricks.com",
        a2ui_engine=engine,
        broker=FakeCredentialBroker(),
        transport=httpx2.MockTransport(draft_handler),
    )

    # 1. Valid grounded draft succeeds with output_config.format JSON schema & no temperature
    drafts = await orch.draft_structured_tickets(
        owner_user="owner-42",
        factory_id="f-scoped",
        user_request="Add metrics endpoint",
        obo_token="obo-1",
    )
    assert len(drafts) == 1
    assert drafts[0]["declared_paths"] == ["backend/codaf/api/metrics.py"]
    assert drafts[0]["depends_on"] == [10]
    assert "temperature" not in seen_draft_reqs[0]
    assert seen_draft_reqs[0]["output_config"]["format"]["type"] == "json_schema"

    # 2. Out-of-scope / denied path in drafted ticket is REJECTED before preview!
    with pytest.raises(ValueError, match="denied path"):
        await orch.draft_structured_tickets(
            owner_user="owner-42",
            factory_id="f-scoped",
            user_request="Modify CI",
            obo_token="obo-1",
        )

    # 3. Structured surface with updateDataModel + @path validates cleanly
    env = engine.create_structured_surface(
        title="Genie Revenue Table",
        mode="ask_genie",
        blocks=[
            {
                "component": "Table",
                "props": {
                    "columns": {"@path": "/table/columns"},
                    "rows": {"@path": "/table/rows"},
                },
            }
        ],
        data_model={"table": {"columns": ["Region", "ARR"], "rows": [["NA", "$1.2M"]]}},
    )
    assert env["message"]["updateComponents"]["components"][0]["props"]["title"] == (
        "Genie Revenue Table"
    )
    assert env["message"]["updateDataModel"]["table"]["rows"] == [["NA", "$1.2M"]]
