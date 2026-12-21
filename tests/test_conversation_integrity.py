"""Issue #100: chat thread integrity on real pgserver Postgres.

- An async `plan_coding` turn persists exactly ONE surface per prompt (the live stream's
  surface), keeping the structured planner card, prompt and mode.
- A synchronous orchestrator turn (no live sink) still persists exactly one surface.
- `codaf.conversations.mode` follows the latest turn for Genie -> Plan and Plan -> Genie.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx
import httpx2
import psycopg
import pytest
from fastapi import FastAPI

from codaf.a2ui.engine import A2UIEngine
from codaf.app import create_main_app
from codaf.auth.middleware import issue_csrf_token
from codaf.config import load_settings
from codaf.genie.client import GenieOneClient
from codaf.llm.orchestrator import DEFAULT_ORCHESTRATOR_MODEL, AnthropicOrchestrator
from codaf.protocols import FakeCredentialBroker

OWNER = "owner-42"
BASE_URL = "http://localhost:8000"
PLAN_CARD_TITLE = "Plan: webhook alerts"


def _anthropic_message(content: list[dict[str, Any]], stop_reason: str) -> dict[str, Any]:
    return {
        "id": "msg_integrity",
        "type": "message",
        "role": "assistant",
        "model": DEFAULT_ORCHESTRATOR_MODEL,
        "content": content,
        "stop_reason": stop_reason,
        "stop_sequence": None,
        "usage": {"input_tokens": 50, "output_tokens": 20},
    }


def _planner_handler(request: httpx2.Request) -> httpx2.Response:
    """Each prompt: call `render_surface` with a planner card, then close with narration."""
    body = json.loads(request.content.decode("utf-8"))
    last = body["messages"][-1]
    answered_tool = isinstance(last.get("content"), list) and any(
        isinstance(b, dict) and b.get("type") == "tool_result" for b in last["content"]
    )
    if answered_tool:
        return httpx2.Response(
            200,
            json=_anthropic_message(
                [{"type": "text", "text": "Pick a scope below to continue planning."}],
                "end_turn",
            ),
        )
    blocks = [
        {"id": "plan-md", "component": "Markdown", "props": {"text": "Two ways to scope this."}},
        {
            "id": "plan-btn",
            "component": "Button",
            "props": {
                "label": "API only",
                "onClick": {
                    "@call": "invoke_codaf_action",
                    "action": "run_genie_followup",
                    "payload": {"prompt": "API only", "mode": "plan_coding"},
                },
            },
        },
    ]
    return httpx2.Response(
        200,
        json=_anthropic_message(
            [
                {
                    "type": "tool_use",
                    "id": "toolu_render",
                    "name": "render_surface",
                    "input": {"title": PLAN_CARD_TITLE, "blocks_json": json.dumps(blocks)},
                }
            ],
            "tool_use",
        ),
    )


def _genie_handler(req: httpx.Request) -> httpx.Response:
    body = json.loads(req.content.decode())
    if body["params"]["name"] != "genie_ask":
        return httpx.Response(404)
    return httpx.Response(
        200,
        json={
            "jsonrpc": "2.0",
            "id": body["id"],
            "result": {
                "structuredContent": {
                    "conversation_id": "genie_remote_100",
                    "response_id": "resp_100",
                    "status": "COMPLETED",
                    "final_answer": "Q4 ARR is $10M.",
                }
            },
        },
    )


def _build_app(db_conn: psycopg.AsyncConnection) -> tuple[FastAPI, AnthropicOrchestrator]:
    settings = load_settings({"CODAF_DEV_MODE": "true", "CODAF_OWNER_USER": OWNER})
    app = create_main_app(
        settings=settings,
        broker=FakeCredentialBroker(),
    )
    engine = A2UIEngine(workspace_host="ws.cloud.databricks.com", db=db_conn)
    orch = AnthropicOrchestrator(
        conn=db_conn,
        workspace_host="https://ws.cloud.databricks.com",
        a2ui_engine=engine,
        broker=FakeCredentialBroker(),
        transport=httpx2.MockTransport(_planner_handler),
    )
    app.state.db_conn = db_conn
    app.state.a2ui_engine = engine
    app.state.orchestrator = orch
    app.state.genie_client = GenieOneClient(
        conn=db_conn,
        workspace_host="https://ws.cloud.databricks.com",
        transport=httpx.MockTransport(_genie_handler),
    )
    return app, orch


def _headers(app: FastAPI) -> dict[str, str]:
    csrf = issue_csrf_token(app.state.settings.csrf_secret, OWNER)
    return {
        "X-Forwarded-User": OWNER,
        "Origin": BASE_URL,
        "X-CoDAF-CSRF": csrf,
        "X-Forwarded-Access-Token": "obo-tok-100",
    }


async def _turn(
    client: httpx.AsyncClient,
    app: FastAPI,
    *,
    mode: str,
    prompt: str,
    conversation_id: str | None = None,
) -> dict[str, Any]:
    resp = await client.post(
        "/api/a2ui/turn",
        json={
            "mode": mode,
            "prompt": prompt,
            "conversation_id": conversation_id,
            "async_mode": True,
        },
        headers=_headers(app),
    )
    assert resp.status_code == 202, resp.text
    for task in list(getattr(app.state, "a2ui_turn_tasks", ())):
        await asyncio.wait_for(task, timeout=5.0)
    return resp.json()


async def _surface_ids(db_conn: psycopg.AsyncConnection, conv_id: str) -> list[str]:
    cur = await db_conn.execute(
        "SELECT DISTINCT surface_id FROM codaf.a2ui_surfaces WHERE conversation_id = %s",
        (conv_id,),
    )
    return sorted(str(r[0]) for r in await cur.fetchall())


async def _conversation_mode(client: httpx.AsyncClient, app: FastAPI, conv_id: str) -> tuple:
    listed = (await client.get("/api/a2ui/conversations", headers=_headers(app))).json()
    list_mode = next(
        c["mode"] for c in listed["conversations"] if c["conversation_id"] == conv_id
    )
    detail = (
        await client.get(f"/api/a2ui/conversations/{conv_id}", headers=_headers(app))
    ).json()
    return list_mode, detail["mode"]


async def test_async_plan_coding_turns_persist_exactly_one_surface_per_prompt(
    db_conn: psycopg.AsyncConnection,
) -> None:
    app, _orch = _build_app(db_conn)
    transport = httpx.ASGITransport(app=app, client=("203.0.113.5", 44444))
    async with httpx.AsyncClient(transport=transport, base_url=BASE_URL) as client:
        first = await _turn(client, app, mode="plan_coding", prompt="Add webhook alerts")
        conv_id = first["conversation_id"]
        second = await _turn(
            client, app, mode="plan_coding", prompt="Only the API side", conversation_id=conv_id
        )

        # Exactly one persisted surface per prompt: the one the live stream rendered
        assert await _surface_ids(db_conn, conv_id) == sorted(
            [first["surface_id"], second["surface_id"]]
        )

        det = await client.get(f"/api/a2ui/conversations/{conv_id}", headers=_headers(app))
        assert det.status_code == 200
        turns = det.json()["turns"]
        assert [t["prompt"] for t in turns] == ["Add webhook alerts", "Only the API side"]
        assert [t["surface_id"] for t in turns] == [first["surface_id"], second["surface_id"]]
        assert [t["mode"] for t in turns] == ["plan_coding", "plan_coding"]
        for turn in turns:
            root = turn["envelope"]["message"]["updateComponents"]["components"][0]
            raw = json.dumps(turn["envelope"])
            # The final structured planner card survives (title + quick reply + narration)
            assert root["props"]["title"] == PLAN_CARD_TITLE
            assert "API only" in raw
            assert "Pick a scope below to continue planning." in raw
            assert turn["envelope"]["surface_id"] == turn["surface_id"]


async def test_synchronous_orchestrator_turn_persists_exactly_one_surface(
    db_conn: psycopg.AsyncConnection,
) -> None:
    app, orch = _build_app(db_conn)
    res = await orch.run_turn(
        owner_user=OWNER,
        mode="plan_coding",
        prompt="Plan a retry button",
        obo_token="obo-tok-100",
    )
    assert res.outcome == "ok"
    assert await _surface_ids(db_conn, res.conversation_id) == [res.envelope["surface_id"]]

    transport = httpx.ASGITransport(app=app, client=("203.0.113.5", 44444))
    async with httpx.AsyncClient(transport=transport, base_url=BASE_URL) as client:
        det = await client.get(
            f"/api/a2ui/conversations/{res.conversation_id}", headers=_headers(app)
        )
    turns = det.json()["turns"]
    assert len(turns) == 1
    assert turns[0]["prompt"] == "Plan a retry button"
    assert turns[0]["mode"] == "plan_coding"
    root = turns[0]["envelope"]["message"]["updateComponents"]["components"][0]
    assert root["props"]["title"] == PLAN_CARD_TITLE


async def test_synchronous_auth_failure_persists_its_alert_exactly_once(
    db_conn: psycopg.AsyncConnection,
) -> None:
    engine = A2UIEngine(workspace_host="ws.cloud.databricks.com", db=db_conn)
    orch = AnthropicOrchestrator(
        conn=db_conn, workspace_host="https://ws.cloud.databricks.com", a2ui_engine=engine
    )
    # No OBO token and no broker: the turn ends with an auth alert
    res = await orch.run_turn(owner_user=OWNER, mode="plan_coding", prompt="Plan a retry button")
    assert res.outcome == "auth_required"
    assert await _surface_ids(db_conn, res.conversation_id) == [res.envelope["surface_id"]]

    sunk: list[dict[str, Any]] = []

    async def _sink(env: dict[str, Any]) -> None:
        sunk.append(env)

    live = await orch.run_turn(
        owner_user=OWNER, mode="plan_coding", prompt="Plan it again", on_envelope=_sink
    )
    # With a live sink the sink owns persistence: nothing extra is written here
    assert [e["surface_id"] for e in sunk] == [live.envelope["surface_id"]]
    assert await _surface_ids(db_conn, live.conversation_id) == []


async def test_conversation_mode_follows_latest_turn_genie_to_plan_and_back(
    db_conn: psycopg.AsyncConnection, monkeypatch: pytest.MonkeyPatch
) -> None:
    app, _orch = _build_app(db_conn)
    transport = httpx.ASGITransport(app=app, client=("203.0.113.5", 44444))
    async with httpx.AsyncClient(transport=transport, base_url=BASE_URL) as client:
        genie = await _turn(client, app, mode="ask_genie", prompt="What is Q4 ARR?")
        conv_id = genie["conversation_id"]
        assert await _conversation_mode(client, app, conv_id) == ("ask_genie", "ask_genie")

        await _turn(
            client, app, mode="plan_coding", prompt="Plan an ARR alert", conversation_id=conv_id
        )
        assert await _conversation_mode(client, app, conv_id) == ("plan_coding", "plan_coding")

        await _turn(
            client, app, mode="ask_genie", prompt="And Q3 ARR?", conversation_id=conv_id
        )
        assert await _conversation_mode(client, app, conv_id) == ("ask_genie", "ask_genie")

        det = (
            await client.get(f"/api/a2ui/conversations/{conv_id}", headers=_headers(app))
        ).json()
        # 3 prompts -> 3 turns, each tagged with the mode it was sent in
        assert [(t["prompt"], t["mode"]) for t in det["turns"]] == [
            ("What is Q4 ARR?", "ask_genie"),
            ("Plan an ARR alert", "plan_coding"),
            ("And Q3 ARR?", "ask_genie"),
        ]

        # #206: one conversation grows forever, so the legacy detail returns its newest turns
        monkeypatch.setattr("codaf.api.a2ui.LEGACY_DETAIL_SURFACES", 2)
        det = (
            await client.get(f"/api/a2ui/conversations/{conv_id}", headers=_headers(app))
        ).json()
        assert [t["prompt"] for t in det["turns"]] == ["Plan an ARR alert", "And Q3 ARR?"]
