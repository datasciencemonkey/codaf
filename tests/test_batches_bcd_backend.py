"""TDD tests for Batches B+C+D backend fixes from issue_list.mov walkthrough."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import httpx
import psycopg

from codaf.a2ui.engine import ALLOWED_ACTIONS
from codaf.app import create_main_app
from codaf.auth.middleware import issue_csrf_token
from codaf.config import load_settings
from codaf.genie.client import GenieOneClient, build_genie_a2ui_blocks
from codaf.github.vault import GitHubTokenVault
from codaf.llm.orchestrator import STATIC_ORCHESTRATOR_SYSTEM_PROMPT, AnthropicOrchestrator
from codaf.protocols import FakeCredentialBroker, InMemoryWebAuthnStore


async def test_me_returns_ws_ticket_required_matching_passkey_state() -> None:
    """C1: /api/me exposes ws_ticket_required=False when opt-in passkey has 0 enrolled keys."""
    cfg = load_settings(
        {
            "CODAF_DEV_MODE": "false",
            "CODAF_OWNER_USER": "owner-42",
            "CODAF_APP_HOST": "codaf.cloud.databricksapps.com",
            "CODAF_REQUIRE_WEBAUTHN": "false",
            "CODAF_ALLOW_IN_MEMORY_WEBAUTHN": "true",
            "CODAF_PEER_POLICY": "off",
        }
    )
    app = create_main_app(
        settings=cfg,
        webauthn_store=InMemoryWebAuthnStore(),
        broker=FakeCredentialBroker(),
    )
    transport = httpx.ASGITransport(app=app, client=("203.0.113.5", 44444))
    async with httpx.AsyncClient(
        transport=transport, base_url="https://codaf.cloud.databricksapps.com"
    ) as client:
        r = await client.get("/api/me", headers={"X-Forwarded-User": "owner-42"})
        assert r.status_code == 200
        data = r.json()
        assert data["webauthn_active"] is False
        assert data["ws_ticket_required"] is False


async def test_github_status_reports_unconfigured_and_start_fails_closed_503() -> None:
    """C4: Missing CODAF_GITHUB_CLIENT_ID reports configured=False and 503 with zero network."""
    called = {"net": 0}

    def fail_transport(req: httpx.Request) -> httpx.Response:
        called["net"] += 1
        return httpx.Response(404)

    vault = GitHubTokenVault(client_id="", transport=httpx.MockTransport(fail_transport))
    st = vault.status()
    assert st["configured"] is False
    assert st["authenticated"] is False

    cfg = load_settings({"CODAF_DEV_MODE": "true", "CODAF_OWNER_USER": "owner-42"})
    app = create_main_app(
        settings=cfg,
        webauthn_store=InMemoryWebAuthnStore(),
        broker=FakeCredentialBroker(),
    )
    app.state.github_vault = vault
    csrf = issue_csrf_token(cfg.csrf_secret, "owner-42")
    hdrs = {
        "X-Forwarded-User": "owner-42",
        "Origin": "http://localhost:8000",
        "X-CoDAF-CSRF": csrf,
    }
    transport = httpx.ASGITransport(app=app, client=("203.0.113.5", 44444))
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost:8000") as client:
        st_r = await client.get("/api/github/auth/status", headers=hdrs)
        assert st_r.status_code == 200
        assert st_r.json()["configured"] is False

        start_r = await client.post("/api/github/auth/start", headers=hdrs)
        assert start_r.status_code == 503
        assert "CODAF_GITHUB_CLIENT_ID" in start_r.text
        assert called["net"] == 0


def test_tool_manifest_marks_tmux_optional() -> None:
    """C6: tmux is unused (CoDAF uses pty.fork directly) so it must not be marked required."""
    manifest = json.loads(
        (Path(__file__).resolve().parents[1] / "backend" / "codaf" / "bootstrap" / "tools.json")
        .read_text(encoding="utf-8")
    )
    assert manifest["tools"]["tmux"]["required"] is False


def test_genie_followup_chips_are_contextual_not_hardcoded_for_non_sql_answers() -> None:
    """D8: Calendar/prose Genie answers must not get irrelevant 'Show sources & SQL' chips."""
    prose_res: dict[str, Any] = {
        "status": "completed",
        "conversation_id": "gc_cal",
        "response": {
            "final_answer": "You have 3 meetings today: Standup, Design Review, 1:1.",
        },
    }
    blocks = build_genie_a2ui_blocks(prose_res)
    raw = json.dumps(blocks)
    assert "Show sources & SQL" not in raw
    assert "Break down key drivers" not in raw

    # When Genie provides suggested_questions, render them as quick-reply chips
    suggested_res: dict[str, Any] = {
        "status": "completed",
        "conversation_id": "gc_cal2",
        "response": {
            "final_answer": "You have 3 meetings today.",
            "suggested_questions": ["Which meetings need prep?", "Show tomorrow's calendar"],
        },
    }
    blocks_s = build_genie_a2ui_blocks(suggested_res)
    raw_s = json.dumps(blocks_s)
    assert "Which meetings need prep?" in raw_s
    assert "Show tomorrow's calendar" in raw_s


async def test_genie_turn_persists_conversation_history_maps_genie_id_and_uses_info_progress(
    db_conn: psycopg.AsyncConnection,
) -> None:
    """B2/B3/D7: Direct Genie keeps conv_* ID, maps genie_conversation_id, & serves detail API."""
    seen_genie_convs: list[str | None] = []

    def handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content.decode())
        tname = body["params"]["name"]
        args = body["params"]["arguments"]
        if tname == "genie_ask":
            seen_genie_convs.append(args.get("conversation_id"))
            return httpx.Response(
                200,
                json={
                    "jsonrpc": "2.0",
                    "id": body["id"],
                    "result": {
                        "structuredContent": {
                            "conversation_id": "genie_remote_77",
                            "response_id": "resp_1",
                            "status": "COMPLETED",
                            "final_answer": "Your Q4 ARR is $10M.",
                        }
                    },
                },
            )
        return httpx.Response(404)

    genie = GenieOneClient(
        conn=db_conn,
        workspace_host="https://ws.cloud.databricks.com",
        transport=httpx.MockTransport(handler),
    )
    cfg = load_settings({"CODAF_DEV_MODE": "true", "CODAF_OWNER_USER": "owner-42"})
    app = create_main_app(
        settings=cfg,
        webauthn_store=InMemoryWebAuthnStore(),
        broker=FakeCredentialBroker(),
    )
    app.state.db_conn = db_conn
    app.state.genie_client = genie

    csrf = issue_csrf_token(cfg.csrf_secret, "owner-42")
    hdrs = {
        "X-Forwarded-User": "owner-42",
        "Origin": "http://localhost:8000",
        "X-CoDAF-CSRF": csrf,
        "Prefer": "respond-async",
        "X-Forwarded-Access-Token": "obo-tok-1",
    }
    transport = httpx.ASGITransport(app=app, client=("203.0.113.5", 44444))
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost:8000") as client:
        # Turn 1: Genie creates a persisted conv_* thread
        t1 = await client.post(
            "/api/a2ui/turn",
            json={"mode": "ask_genie", "prompt": "What is Q4 ARR?", "async_mode": True},
            headers=hdrs,
        )
        assert t1.status_code == 202
        conv_id = t1.json()["conversation_id"]
        assert conv_id.startswith("conv_")

        # Wait for background turn tasks to complete
        for task in list(getattr(app.state, "a2ui_turn_tasks", ())):
            await asyncio.wait_for(task, timeout=5.0)

        # Turn 2 in same conv_id: server MUST pass mapped genie_remote_77 to Genie!
        t2 = await client.post(
            "/api/a2ui/turn",
            json={
                "mode": "ask_genie",
                "prompt": "Break down by region",
                "conversation_id": conv_id,
                "async_mode": True,
            },
            headers=hdrs,
        )
        assert t2.status_code == 202
        assert t2.json()["conversation_id"] == conv_id
        for task in list(getattr(app.state, "a2ui_turn_tasks", ())):
            await asyncio.wait_for(task, timeout=5.0)

        assert seen_genie_convs == [None, "genie_remote_77"]

        # GET /api/a2ui/conversations lists the thread
        ls = await client.get("/api/a2ui/conversations", headers=hdrs)
        assert ls.status_code == 200
        convs = ls.json()["conversations"]
        assert any(c["conversation_id"] == conv_id for c in convs)

        # GET /api/a2ui/conversations/{conv_id} restores ordered turns with prompts & envelopes
        det = await client.get(f"/api/a2ui/conversations/{conv_id}", headers=hdrs)
        assert det.status_code == 200
        det_data = det.json()
        assert det_data["conversation_id"] == conv_id
        assert len(det_data["turns"]) == 2
        assert det_data["turns"][0]["prompt"] == "What is Q4 ARR?"
        assert det_data["turns"][1]["prompt"] == "Break down by region"
        assert det_data["turns"][0]["mode"] == "ask_genie"


def test_sandbox_capability_tool_and_open_factory_form_catalog_action(
    db_conn: psycopg.AsyncConnection,
) -> None:
    """D10: Catalog allows open_factory_form, orchestrator has list_sandboxes & accurate prompt."""
    assert "open_factory_form" in ALLOWED_ACTIONS
    assert "list_sandboxes" in STATIC_ORCHESTRATOR_SYSTEM_PROMPT
    assert "isolated Databricks Sandboxes" in STATIC_ORCHESTRATOR_SYSTEM_PROMPT

    from codaf.a2ui.engine import A2UIEngine

    orch = AnthropicOrchestrator(
        conn=db_conn,
        workspace_host="https://ws.cloud.databricks.com",
        a2ui_engine=A2UIEngine(workspace_host="ws.cloud.databricks.com", db=db_conn),
    )
    tools = orch._build_bounded_tools(
        owner_user="owner-42",
        team_id="default",
        factory_id=None,
        mode="plan_coding",
        obo_token="obo",
        emitted_envelopes=[],
    )
    tool_names = {t.name for t in tools}
    assert "list_sandboxes" in tool_names
