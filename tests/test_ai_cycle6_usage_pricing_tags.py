"""TDD tests for Issue #70: per-iteration usage, codaf.llm_calls, Gateway tags & spend rollup."""

from __future__ import annotations

import json

import httpx2
import psycopg

from codaf.a2ui.engine import A2UIEngine
from codaf.db.migrations import run_migrations
from codaf.db.repos import FactoryConfig, FactoryRepo, RunEventRepo
from codaf.llm.orchestrator import DEFAULT_ORCHESTRATOR_MODEL, AnthropicOrchestrator
from codaf.llm.pricing import (
    build_gateway_request_tags,
    compute_usd_cost,
    query_daily_llm_spend,
)
from codaf.protocols import FakeCredentialBroker


def test_pricing_table_and_gateway_request_tags() -> None:
    cost = compute_usd_cost(
        model="claude-opus-5-5",
        input_tokens=100_000,
        output_tokens=10_000,
        cache_read_tokens=50_000,
        cache_write_tokens=20_000,
    )
    assert cost > 0.0
    sonnet_cost = compute_usd_cost(
        model="claude-sonnet-5-5",
        input_tokens=100_000,
        output_tokens=10_000,
    )
    assert sonnet_cost > 0.0 and sonnet_cost < cost

    tags_raw = build_gateway_request_tags(factory_id="f1", mode="plan_coding", run_id="r-9")
    tags = json.loads(tags_raw)
    assert tags["factory_id"] == "f1"
    assert tags["mode"] == "plan_coding"
    assert tags["run_id"] == "r-9"


async def test_orchestrator_sums_all_iterations_records_llm_calls_sends_tags_and_rolls_up_spend(
    db_conn: psycopg.AsyncConnection,
) -> None:
    await run_migrations(db_conn)
    await FactoryRepo(db_conn).upsert_factory(
        factory_id="f-spend",
        team_id="t1",
        launched_by="owner-42",
        owner="owner-42",
        name="Spend Factory",
        config=FactoryConfig(intent="Track spend", repo="org/repo"),
    )
    await RunEventRepo(db_conn).create_run(
        run_id="run-spend-1",
        team_id="t1",
        launched_by="owner-42",
        factory_id="f-spend",
        issue_number=1,
        target="sandbox",
        base_sha="abc",
    )

    seen_headers: list[dict[str, str]] = []
    call_idx = 0

    def handler(req: httpx2.Request) -> httpx2.Response:
        nonlocal call_idx
        call_idx += 1
        seen_headers.append({k.lower(): v for k, v in req.headers.items()})
        if call_idx == 1:
            return httpx2.Response(
                200,
                headers={"request-id": "req_iter_1"},
                json={
                    "id": "msg_iter_1",
                    "type": "message",
                    "role": "assistant",
                    "model": DEFAULT_ORCHESTRATOR_MODEL,
                    "content": [
                        {"type": "tool_use", "id": "tu_1", "name": "list_factories", "input": {}}
                    ],
                    "stop_reason": "tool_use",
                    "stop_sequence": None,
                    "usage": {
                        "input_tokens": 1000,
                        "output_tokens": 200,
                        "cache_read_input_tokens": 300,
                        "cache_creation_input_tokens": 150,
                    },
                },
            )
        return httpx2.Response(
            200,
            headers={"request-id": "req_iter_2"},
            json={
                "id": "msg_iter_2",
                "type": "message",
                "role": "assistant",
                "model": DEFAULT_ORCHESTRATOR_MODEL,
                "content": [{"type": "text", "text": "Spend tracked across both iterations."}],
                "stop_reason": "end_turn",
                "stop_sequence": None,
                "usage": {
                    "input_tokens": 1500,
                    "output_tokens": 300,
                    "cache_read_input_tokens": 800,
                    "cache_creation_input_tokens": 0,
                },
            },
        )

    orch = AnthropicOrchestrator(
        conn=db_conn,
        workspace_host="https://ws.cloud.databricks.com",
        a2ui_engine=A2UIEngine(workspace_host="ws.cloud.databricks.com", db=db_conn),
        broker=FakeCredentialBroker(),
        transport=httpx2.MockTransport(handler),
    )
    res = await orch.run_turn(
        owner_user="owner-42",
        mode="ask_genie",
        prompt="List factories and summarize",
        factory_id="f-spend",
        run_id="run-spend-1",
        obo_token="obo-1",
    )

    # Summed across BOTH iterations (1000+1500=2500 input, 200+300=500 output, 300+800=1100 cache)
    assert res.input_tokens == 2500
    assert res.output_tokens == 500
    assert res.cache_read_input_tokens == 1100
    assert res.cache_write_input_tokens == 150
    assert res.usd_cost > 0.0

    # Databricks-Ai-Gateway-Request-Tags header sent on every call
    assert len(seen_headers) == 2
    for hdrs in seen_headers:
        tag_hdr = hdrs.get("databricks-ai-gateway-request-tags")
        assert tag_hdr is not None
        parsed = json.loads(tag_hdr)
        assert parsed["factory_id"] == "f-spend"
        assert parsed["mode"] == "ask_genie"
        assert parsed["run_id"] == "run-spend-1"

    # Two codaf.llm_calls rows persisted with request_id & tool_calls count
    cur = await db_conn.execute(
        "SELECT iteration, request_id, input_tokens, output_tokens, tool_calls, usd_cost "
        "FROM codaf.llm_calls WHERE factory_id = 'f-spend' ORDER BY iteration ASC"
    )
    rows = await cur.fetchall()
    assert len(rows) == 2
    assert int(rows[0][0]) == 1 and rows[0][1] == "req_iter_1" and int(rows[0][4]) == 1
    assert int(rows[1][0]) == 2 and rows[1][1] == "req_iter_2" and int(rows[1][4]) == 0

    # Rolled up into codaf.runs.usd_spent AND query_daily_llm_spend()
    r_cur = await db_conn.execute(
        "SELECT usd_spent FROM codaf.runs WHERE run_id = 'run-spend-1'"
    )
    r_row = await r_cur.fetchone()
    assert r_row is not None and float(r_row[0]) > 0.0

    fac_spend, ind_spend = await query_daily_llm_spend(db_conn, factory_id="f-spend")
    assert fac_spend > 0.0 and ind_spend >= fac_spend
    await orch.aclose()
