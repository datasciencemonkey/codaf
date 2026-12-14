"""TDD tests for Issue #69: live SSE streaming envelopes & all stop_reason / gateway errors."""

from __future__ import annotations

import json
from typing import Any

import httpx
import httpx2
import psycopg

from codaf.a2ui.engine import A2UIEngine
from codaf.app import create_main_app
from codaf.auth.middleware import issue_csrf_token
from codaf.config import load_settings
from codaf.db.migrations import run_migrations
from codaf.llm.orchestrator import DEFAULT_ORCHESTRATOR_MODEL, AnthropicOrchestrator
from codaf.protocols import FakeCredentialBroker, InMemoryWebAuthnStore

BASE_URL = "http://localhost:8000"


def _find_alert_components(envelope: dict[str, Any]) -> list[dict[str, Any]]:
    comps = envelope.get("message", {}).get("updateComponents", {}).get("components", [])
    found: list[dict[str, Any]] = []

    def _walk(nodes: list[dict[str, Any]]) -> None:
        for n in nodes:
            if n.get("component") == "Alert":
                found.append(n)
            _walk(n.get("children") or [])

    _walk(comps)
    return found


async def test_orchestrator_maps_every_stop_reason_and_gateway_error_to_structured_alert(
    db_conn: psycopg.AsyncConnection,
    monkeypatch,
) -> None:
    await run_migrations(db_conn)
    engine = A2UIEngine(workspace_host="ws.cloud.databricks.com", db=db_conn)

    # B1 regression: enabling CODAF_ENABLE_OTEL_TRACING=true MUST NOT break error handling!
    monkeypatch.setenv("CODAF_ENABLE_OTEL_TRACING", "true")

    # 1. max_tokens & model_context_window_exceeded -> outcome="truncated" with tone="warning"
    for stop_r in ("max_tokens", "model_context_window_exceeded"):

        def _make_trunc(sr: str = stop_r):
            def _fn(req: httpx2.Request) -> httpx2.Response:
                return httpx2.Response(
                    200,
                    json={
                        "id": f"m_{sr}",
                        "type": "message",
                        "role": "assistant",
                        "model": DEFAULT_ORCHESTRATOR_MODEL,
                        "content": [{"type": "text", "text": "Partial answer cut off..."}],
                        "stop_reason": sr,
                        "stop_sequence": None,
                        "usage": {"input_tokens": 100, "output_tokens": 16000},
                    },
                )

            return _fn

        orch_t = AnthropicOrchestrator(
            conn=db_conn,
            workspace_host="https://ws.cloud.databricks.com",
            a2ui_engine=engine,
            broker=FakeCredentialBroker(),
            transport=httpx2.MockTransport(_make_trunc()),
        )
        r_trunc = await orch_t.run_turn(
            owner_user="owner-42", mode="ask_genie", prompt="Long essay", obo_token="obo-1"
        )
        assert r_trunc.outcome == "truncated"
        alerts = _find_alert_components(r_trunc.envelope)
        assert len(alerts) >= 1
        assert alerts[0]["props"]["tone"] == "warning"  # B2: catalog prop is `tone`, not `severity`
        assert "Retry Turn" in json.dumps(r_trunc.envelope)  # B2: includes retry button
        await orch_t.aclose()

    orch_trunc = AnthropicOrchestrator(
        conn=db_conn,
        workspace_host="https://ws.cloud.databricks.com",
        a2ui_engine=engine,
        broker=FakeCredentialBroker(),
        transport=httpx2.MockTransport(
            lambda _r: httpx2.Response(
                200,
                json={
                    "id": "m_noop",
                    "type": "message",
                    "role": "assistant",
                    "model": DEFAULT_ORCHESTRATOR_MODEL,
                    "content": [{"type": "text", "text": "ok"}],
                    "stop_reason": "end_turn",
                    "stop_sequence": None,
                    "usage": {"input_tokens": 10, "output_tokens": 5},
                },
            )
        ),
    )

    # 2. Iteration cap exhaustion (max_iterations=1 with tool_use) -> outcome="iteration_cap"
    def _loop_tool(req: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(
            200,
            json={
                "id": "m_loop",
                "type": "message",
                "role": "assistant",
                "model": DEFAULT_ORCHESTRATOR_MODEL,
                "content": [
                    {"type": "tool_use", "id": "tu_loop", "name": "list_factories", "input": {}}
                ],
                "stop_reason": "tool_use",
                "stop_sequence": None,
                "usage": {"input_tokens": 50, "output_tokens": 20},
            },
        )

    orch_cap = AnthropicOrchestrator(
        conn=db_conn,
        workspace_host="https://ws.cloud.databricks.com",
        a2ui_engine=engine,
        broker=FakeCredentialBroker(),
        max_iterations=1,
        transport=httpx2.MockTransport(_loop_tool),
    )
    r_cap = await orch_cap.run_turn(
        owner_user="owner-42", mode="ask_genie", prompt="Keep calling tools", obo_token="obo-1"
    )
    assert r_cap.outcome == "iteration_cap"
    assert len(_find_alert_components(r_cap.envelope)) >= 1

    # 3. 429 RateLimitError -> outcome="rate_limited" Alert (NEVER 500!)
    def _rate_limited(req: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(
            429,
            json={"type": "error", "error": {"type": "rate_limit_error", "message": "slow down"}},
        )

    orch_429 = AnthropicOrchestrator(
        conn=db_conn,
        workspace_host="https://ws.cloud.databricks.com",
        a2ui_engine=engine,
        broker=FakeCredentialBroker(),
        transport=httpx2.MockTransport(_rate_limited),
    )
    r_429 = await orch_429.run_turn(
        owner_user="owner-42", mode="ask_genie", prompt="Rate limit me", obo_token="obo-1"
    )
    assert r_429.outcome == "rate_limited"
    assert len(_find_alert_components(r_429.envelope)) >= 1

    # 4. 502 APIStatusError -> outcome="upstream_error" Alert (NEVER 500!)
    def _upstream_502(req: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(
            502,
            json={"type": "error", "error": {"type": "api_error", "message": "gateway down"}},
        )

    orch_502 = AnthropicOrchestrator(
        conn=db_conn,
        workspace_host="https://ws.cloud.databricks.com",
        a2ui_engine=engine,
        broker=FakeCredentialBroker(),
        transport=httpx2.MockTransport(_upstream_502),
    )
    r_502 = await orch_502.run_turn(
        owner_user="owner-42", mode="ask_genie", prompt="Upstream fail", obo_token="obo-1"
    )
    assert r_502.outcome == "upstream_error"
    assert len(_find_alert_components(r_502.envelope)) >= 1

    # 5. 401 AuthenticationError -> outcome="auth_required" Alert
    def _auth_401(req: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(
            401,
            json={
                "type": "error",
                "error": {"type": "authentication_error", "message": "expired token"},
            },
        )

    orch_401 = AnthropicOrchestrator(
        conn=db_conn,
        workspace_host="https://ws.cloud.databricks.com",
        a2ui_engine=engine,
        broker=FakeCredentialBroker(),
        transport=httpx2.MockTransport(_auth_401),
    )
    r_401 = await orch_401.run_turn(
        owner_user="owner-42", mode="ask_genie", prompt="Auth fail", obo_token="obo-1"
    )
    assert r_401.outcome == "auth_required"
    assert len(_find_alert_components(r_401.envelope)) >= 1

    # 6. Refusal with optional refusal_fallback_model succeeds on fallback!
    seen_models: list[str] = []

    def _refusal_then_fallback(req: httpx2.Request) -> httpx2.Response:
        body = json.loads(req.content.decode("utf-8"))
        seen_models.append(body["model"])
        if len(seen_models) == 1:
            return httpx2.Response(
                200,
                json={
                    "id": "m_ref",
                    "type": "message",
                    "role": "assistant",
                    "model": body["model"],
                    "content": [],
                    "stop_reason": "refusal",
                    "stop_sequence": None,
                    "usage": {"input_tokens": 30, "output_tokens": 5},
                },
            )
        return httpx2.Response(
            200,
            json={
                "id": "m_fb",
                "type": "message",
                "role": "assistant",
                "model": body["model"],
                "content": [{"type": "text", "text": "Answered safely via fallback model."}],
                "stop_reason": "end_turn",
                "stop_sequence": None,
                "usage": {"input_tokens": 40, "output_tokens": 15},
            },
        )

    orch_fb = AnthropicOrchestrator(
        conn=db_conn,
        workspace_host="https://ws.cloud.databricks.com",
        a2ui_engine=engine,
        broker=FakeCredentialBroker(),
        refusal_fallback_model="claude-sonnet-5-5",
        transport=httpx2.MockTransport(_refusal_then_fallback),
    )
    r_fb = await orch_fb.run_turn(
        owner_user="owner-42", mode="ask_genie", prompt="Benign security audit", obo_token="obo-1"
    )
    assert r_fb.outcome == "ok" and r_fb.refused is False
    assert seen_models == [DEFAULT_ORCHESTRATOR_MODEL, "claude-sonnet-5-5"]

    for o in (orch_trunc, orch_cap, orch_429, orch_502, orch_401, orch_fb):
        await o.aclose()


async def test_a2ui_turn_returns_conversation_id_and_surface_id_and_streams_intermediate_envelopes(
    db_conn: psycopg.AsyncConnection,
) -> None:
    await run_migrations(db_conn)
    engine = A2UIEngine(workspace_host="localhost", db=db_conn)

    step = 0

    def _multi_step(req: httpx2.Request) -> httpx2.Response:
        nonlocal step
        step += 1
        if step == 1:
            return httpx2.Response(
                200,
                json={
                    "id": "m_s1",
                    "type": "message",
                    "role": "assistant",
                    "model": DEFAULT_ORCHESTRATOR_MODEL,
                    "content": [
                        {
                            "type": "tool_use",
                            "id": "tu_s1",
                            "name": "list_factories",
                            "input": {},
                        }
                    ],
                    "stop_reason": "tool_use",
                    "stop_sequence": None,
                    "usage": {"input_tokens": 80, "output_tokens": 25},
                },
            )
        return httpx2.Response(
            200,
            json={
                "id": "m_s2",
                "type": "message",
                "role": "assistant",
                "model": DEFAULT_ORCHESTRATOR_MODEL,
                "content": [{"type": "text", "text": "All factories checked."}],
                "stop_reason": "end_turn",
                "stop_sequence": None,
                "usage": {"input_tokens": 110, "output_tokens": 20},
            },
        )

    orch = AnthropicOrchestrator(
        conn=db_conn,
        workspace_host="https://ws.cloud.databricks.com",
        a2ui_engine=engine,
        broker=FakeCredentialBroker(),
        transport=httpx2.MockTransport(_multi_step),
    )
    settings = load_settings({"CODAF_DEV_MODE": "true", "CODAF_OWNER_USER": "owner-42"})
    app = create_main_app(
        settings=settings,
        webauthn_store=InMemoryWebAuthnStore(),
        broker=FakeCredentialBroker(),
    )
    app.state.db_conn = db_conn
    app.state.a2ui_engine = engine
    app.state.orchestrator = orch
    csrf = issue_csrf_token(settings.csrf_secret, "owner-42")
    hdrs = {"X-Forwarded-User": "owner-42", "Origin": BASE_URL, "X-CoDAF-CSRF": csrf}

    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("203.0.113.5", 44444)),
            base_url=BASE_URL,
            timeout=5.0,
        ) as client:
            r = await client.post(
                "/api/a2ui/turn",
                json={"mode": "ask_genie", "prompt": "Check factories", "factory_id": "f1"},
                headers=hdrs,
            )
            assert r.status_code == 202
            data = r.json()
            assert data["conversation_id"].startswith("conv_")
            assert data["surface_id"].startswith("surf_")
            assert data["stream_url"] == f"/api/a2ui/stream/{data['surface_id']}"

            chunks: list[str] = []
            async with client.stream("GET", data["stream_url"], headers=hdrs) as sresp:
                assert sresp.status_code == 200
                async for txt in sresp.aiter_text():
                    chunks.append(txt)
            full = "".join(chunks)
            assert "event: a2ui" in full
            assert "All factories checked." in full
            assert "event: end" in full
    finally:
        await orch.aclose()
