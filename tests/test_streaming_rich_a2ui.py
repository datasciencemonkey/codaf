"""TDD tests for Cycle 9: streaming A2UI surfaces, structured Genie One blocks & live SSE."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from codaf.a2ui.engine import A2UIEngine
from codaf.genie.client import GenieOneClient, build_genie_a2ui_blocks


def test_build_genie_a2ui_blocks_renders_table_sql_metrics_and_deep_link() -> None:
    """Genie One response with SQL + Databricks statement rows becomes rich A2UI blocks."""
    genie_res: dict[str, Any] = {
        "status": "completed",
        "conversation_id": "gconv_1",
        "response": {
            "final_answer": (
                "Total Q4 revenue is **$4.2M** across 2 regions. "
                "See [Q4 Doc](https://docs.databricks.com/q4)."
            ),
            "deep_link": "https://fevm-serverless-9cefok.cloud.databricks.com/one?c=gconv_1",
            "items": [
                {"sql": "SELECT region, revenue_usd FROM prod.finance.q4_rev ORDER BY 2 DESC"},
            ],
        },
        "query_result": {
            "manifest": {
                "schema": {
                    "columns": [
                        {"name": "region", "type_name": "STRING"},
                        {"name": "revenue_usd", "type_name": "DOUBLE"},
                    ]
                }
            },
            "result": {
                "data_array": [
                    ["North America", "2800000"],
                    ["EMEA", "1400000"],
                ]
            },
        },
    }

    blocks = build_genie_a2ui_blocks(genie_res)
    comp_types = [b["component"] for b in blocks]
    assert "Markdown" in comp_types
    assert "Table" in comp_types
    assert "CodeBlock" in comp_types
    assert "Row" in comp_types  # Quick-reply follow-up chips

    md_block = next(b for b in blocks if b["component"] == "Markdown")
    assert "https://docs.databricks.com/q4" in md_block["props"]["text"]
    assert "Open full thread in Genie One" in md_block["props"]["text"]

    tbl_block = next(b for b in blocks if b["component"] == "Table")
    assert tbl_block["props"]["columns"] == ["region", "revenue_usd"]
    assert tbl_block["props"]["rows"] == [["North America", "2800000"], ["EMEA", "1400000"]]

    sql_block = next(b for b in blocks if b["component"] == "CodeBlock")
    assert sql_block["props"]["language"] == "sql"
    assert "SELECT region, revenue_usd" in sql_block["props"]["code"]

    # Must strictly validate through A2UIEngine custom catalog!
    engine = A2UIEngine(workspace_host="fevm-serverless-9cefok.cloud.databricks.com")
    env = engine.create_structured_surface(title="Genie One", mode="ask_genie", blocks=blocks)
    assert env["message"]["version"] == "1.0"


def test_build_genie_a2ui_blocks_emits_metric_row_for_single_row_kpi() -> None:
    """Single-row tabular Genie result renders KPI Metric cards in addition to Table."""
    genie_res: dict[str, Any] = {
        "status": "completed",
        "response": {"final_answer": "Active factories summary."},
        "query_result": {
            "columns": ["Active Factories", "Success Rate"],
            "rows": [["4", "96.5%"]],
        },
    }
    blocks = build_genie_a2ui_blocks(genie_res)
    metric_rows = [
        b
        for b in blocks
        if b["component"] == "Row"
        and any(c.get("component") == "Metric" for c in (b.get("children") or []))
    ]
    assert len(metric_rows) == 1
    metrics = metric_rows[0]["children"]
    assert [m["props"]["label"] for m in metrics] == ["Active Factories", "Success Rate"]
    assert [m["props"]["value"] for m in metrics] == ["4", "96.5%"]


@pytest.mark.asyncio
async def test_genie_ask_and_poll_emits_progress_callbacks(db_conn: Any) -> None:
    """ask_and_poll calls on_progress during polling so the UI never looks stalled."""
    calls = {"poll": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode())
        method = body["method"]
        if method == "tools/call":
            tname = body["params"]["name"]
            if tname == "genie_ask":
                return httpx.Response(
                    200,
                    json={
                        "jsonrpc": "2.0",
                        "id": body["id"],
                        "result": {
                            "structuredContent": {
                                "conversation_id": "gc_99",
                                "response_id": "resp_99",
                                "status": "IN_PROGRESS",
                            }
                        },
                    },
                )
            if tname == "genie_poll_response":
                calls["poll"] += 1
                st = "IN_PROGRESS" if calls["poll"] == 1 else "COMPLETED"
                return httpx.Response(
                    200,
                    json={
                        "jsonrpc": "2.0",
                        "id": body["id"],
                        "result": {
                            "structuredContent": {
                                "conversation_id": "gc_99",
                                "response_id": "resp_99",
                                "status": st,
                                "final_answer": "Done!",
                            }
                        },
                    },
                )
        return httpx.Response(404)

    client = GenieOneClient(
        conn=db_conn,
        workspace_host="https://ws.cloud.databricks.com",
        transport=httpx.MockTransport(handler),
    )
    progress_events: list[str] = []

    async def on_progress(msg: str) -> None:
        progress_events.append(msg)

    res = await client.ask_and_poll(
        question="How many pipelines ran?",
        team_id="default",
        owner_user="owner@example.com",
        factory_id=None,
        obo_token="tok_obo",
        max_polls=5,
        poll_interval_seconds=0.0,
        on_progress=on_progress,
    )
    assert res["status"] == "completed"
    assert len(progress_events) >= 2
    assert any("Genie One" in p for p in progress_events)


class _FakeAsyncStream:
    """Minimal AsyncAnthropic messages.stream() context manager stub."""

    def __init__(self, chunks: list[str], final_msg: Any) -> None:
        self._chunks = chunks
        self._final_msg = final_msg

    async def __aenter__(self) -> _FakeAsyncStream:
        return self

    async def __aexit__(self, *args: Any) -> None:
        return None

    @property
    def text_stream(self) -> Any:
        async def _iter() -> Any:
            for ch in self._chunks:
                yield ch

        return _iter()

    async def get_final_message(self) -> Any:
        return self._final_msg


def test_no_tool_final_title_uses_human_planner_name_without_raw_mode_badge() -> None:
    """D5 regression: turn surface uses 'CoDAF Planner' (not 'CoDAF (plan_coding)') & no raw tag."""
    engine = A2UIEngine(workspace_host="ws.cloud.databricks.com")
    env = engine.create_turn_surface(
        mode="plan_coding",
        prompt="Plan feature",
        answer_text="Here is the plan.",
    )
    root = env["message"]["updateComponents"]["components"][0]
    assert root["props"]["title"] == "CoDAF Planner"
    assert "plan_coding" not in json.dumps(root)

