"""TDD tests for GenieOneClient (read-only allowlist + hash-bound OBO writes) & A2UI v1.0 engine."""

from __future__ import annotations

import httpx
import psycopg
import pytest

from codaf.a2ui.engine import A2UIEngine, A2UIValidationError, validate_a2ui_message
from codaf.app import create_main_app
from codaf.auth.middleware import issue_csrf_token
from codaf.config import load_settings
from codaf.db.webauthn_store import PostgresWebAuthnStore
from codaf.genie.client import (
    GenieAuthRequiredError,
    GenieOneClient,
    canonical_tool_hash,
)
from codaf.protocols import FakeCredentialBroker


def test_a2ui_validator_enforces_custom_catalog_markdown_url_depth_and_action_safety() -> None:
    ws_host = "ws.cloud.databricks.com"

    # 1. Valid custom-catalog v1.0 createSurface + updateComponents passes
    good_msg = {
        "version": "1.0",
        "updateComponents": {
            "surfaceId": "s1",
            "components": [
                {
                    "id": "root",
                    "component": "Card",
                    "props": {"title": "Genie Answer"},
                    "children": [
                        {
                            "id": "md1",
                            "component": "Markdown",
                            "props": {"text": "## Summary\nAll metrics healthy."},
                        },
                        {
                            "id": "btn1",
                            "component": "Button",
                            "props": {
                                "label": "View PR",
                                "onClick": {
                                    "@call": "openUrl",
                                    "url": "https://github.com/datasciencemonkey/codaf/pull/17",
                                },
                            },
                        },
                    ],
                }
            ],
        },
    }
    validate_a2ui_message(good_msg, workspace_host=ws_host)

    # 2. Stock basicCatalog remote-loading Image rejected
    bad_img = {
        "version": "1.0",
        "updateComponents": {
            "surfaceId": "s1",
            "components": [
                {"id": "i1", "component": "Image", "props": {"src": "https://evil/p.png"}}
            ],
        },
    }
    with pytest.raises(A2UIValidationError, match="not in custom catalog"):
        validate_a2ui_message(bad_img, workspace_host=ws_host)

    # 3. Markdown image syntax (tracking pixel) & raw HTML rejected
    bad_md_img = {
        "version": "1.0",
        "updateComponents": {
            "surfaceId": "s1",
            "components": [
                {
                    "id": "m1",
                    "component": "Markdown",
                    "props": {"text": "![track](https://evil/t.gif)"},
                }
            ],
        },
    }
    with pytest.raises(A2UIValidationError, match="image"):
        validate_a2ui_message(bad_md_img, workspace_host=ws_host)

    bad_md_html = {
        "version": "1.0",
        "updateComponents": {
            "surfaceId": "s1",
            "components": [
                {
                    "id": "m2",
                    "component": "Markdown",
                    "props": {"text": "<script>alert(1)</script>"},
                }
            ],
        },
    }
    with pytest.raises(A2UIValidationError, match="HTML"):
        validate_a2ui_message(bad_md_html, workspace_host=ws_host)

    # 4. Disallowed openUrl host / scheme rejected
    bad_url = {
        "version": "1.0",
        "updateComponents": {
            "surfaceId": "s1",
            "components": [
                {
                    "id": "b1",
                    "component": "Button",
                    "props": {"onClick": {"@call": "openUrl", "url": "https://evil.example/phish"}},
                }
            ],
        },
    }
    with pytest.raises(A2UIValidationError, match="allowlist"):
        validate_a2ui_message(bad_url, workspace_host=ws_host)

    # 5. Privileged invoke_codaf_action rejected
    bad_action = {
        "version": "1.0",
        "updateComponents": {
            "surfaceId": "s1",
            "components": [
                {
                    "id": "b2",
                    "component": "Button",
                    "props": {
                        "onClick": {"@call": "invoke_codaf_action", "action": "approve_ticket"}
                    },
                }
            ],
        },
    }
    with pytest.raises(A2UIValidationError, match="privileged"):
        validate_a2ui_message(bad_action, workspace_host=ws_host)

    # 6. Depth > 12 bomb rejected
    node: dict = {"id": "leaf", "component": "Text", "props": {"text": "deep"}}
    for i in range(13):
        node = {"id": f"c{i}", "component": "Container", "children": [node]}
    with pytest.raises(A2UIValidationError, match="depth"):
        validate_a2ui_message(
            {"version": "1.0", "updateComponents": {"surfaceId": "s1", "components": [node]}},
            workspace_host=ws_host,
        )


async def test_genie_read_only_allowlist_and_hash_bound_fresh_obo_write_approval(
    db_conn: psycopg.AsyncConnection,
) -> None:
    executed_calls: list[tuple[str, dict, str]] = []

    def mcp_handler(request: httpx.Request) -> httpx.Response:
        import json

        body = json.loads(request.content.decode("utf-8"))
        assert body["jsonrpc"] == "2.0"
        assert body["method"] == "tools/call"
        tool = body["params"]["name"]
        args = body["params"]["arguments"]
        executed_calls.append((tool, args, request.headers["authorization"]))
        return httpx.Response(
            200,
            json={
                "jsonrpc": "2.0",
                "id": body["id"],
                "result": {"content": [{"type": "text", "text": f"ran:{tool}"}]},
            },
        )

    client = GenieOneClient(
        conn=db_conn,
        workspace_host="https://ws.cloud.databricks.com",
        broker=FakeCredentialBroker(state="INTERACTIVE_OBO_ONLY"),
        transport=httpx.MockTransport(mcp_handler),
    )

    # 1. Read-only allowlisted tool runs directly with OBO token
    r = await client.invoke_tool(
        tool_name="genie_ask",
        arguments={"question": "What tables exist?"},
        team_id="t1",
        owner_user="owner-42",
        factory_id="f1",
        obo_token="obo-fresh-1",
    )
    assert r["status"] == "executed"
    assert r["result"] == "ran:genie_ask"
    assert executed_calls[-1][2] == "Bearer obo-fresh-1"

    # 2. Without OBO in INTERACTIVE_OBO_ONLY (e.g. Path A) -> raises GenieAuthRequiredError
    with pytest.raises(GenieAuthRequiredError):
        await client.invoke_tool(
            tool_name="genie_ask",
            arguments={"question": "no token"},
            team_id="t1",
            owner_user="owner-42",
            factory_id="f1",
            obo_token=None,
        )

    # 3. Non-allowlisted write tool NEVER executes immediately -> queues hash-bound approval!
    w = await client.invoke_tool(
        tool_name="slack_post_message",
        arguments={"channel": "#eng", "text": "hello"},
        team_id="t1",
        owner_user="owner-42",
        factory_id="f1",
        obo_token="obo-fresh-1",
    )
    assert w["status"] == "approval_required"
    approval_id = w["approval_id"]
    expected_hash = canonical_tool_hash("slack_post_message", {"channel": "#eng", "text": "hello"})
    assert w["args_sha256"] == expected_hash
    assert len(executed_calls) == 1  # did NOT execute!

    # Wrong hash rejected
    with pytest.raises(PermissionError, match="hash"):
        await client.approve_and_execute_write(
            approval_id=approval_id,
            expected_args_sha256="0" * 64,
            expected_mcp_service="system.ai.genie_one_mcp",
            approver="owner-42",
            fresh_obo_token="obo-fresh-2",
        )

    # Matching hash executes strictly with the approving request's FRESH OBO token!
    done = await client.approve_and_execute_write(
        approval_id=approval_id,
        expected_args_sha256=expected_hash,
        expected_mcp_service="system.ai.genie_one_mcp",
        approver="owner-42",
        fresh_obo_token="obo-fresh-2",
    )
    assert done["status"] == "executed"
    assert executed_calls[-1] == (
        "slack_post_message",
        {"channel": "#eng", "text": "hello"},
        "Bearer obo-fresh-2",
    )

    # Re-approving the already-executed approval MUST fail (no double-execution!)
    with pytest.raises(PermissionError):
        await client.approve_and_execute_write(
            approval_id=approval_id,
            expected_args_sha256=expected_hash,
            expected_mcp_service="system.ai.genie_one_mcp",
            approver="owner-42",
            fresh_obo_token="obo-fresh-3",
        )

    # Invalid mcp_service with path traversal rejected
    with pytest.raises(ValueError, match="Invalid mcp_service"):
        await client.invoke_tool(
            tool_name="genie_ask",
            arguments={"question": "x"},
            team_id="t1",
            owner_user="owner-42",
            factory_id="f1",
            obo_token="obo-fresh-1",
            mcp_service="../../admin/secrets",
        )

    # HTTP endpoint POST /api/mcp-approvals/{id}/approve enforces hash & fresh OBO token
    w2 = await client.invoke_tool(
        tool_name="jira_create_issue",
        arguments={"project": "ENG", "summary": "Test"},
        team_id="t1",
        owner_user="owner-42",
        factory_id="f1",
        obo_token="obo-fresh-1",
    )
    settings = load_settings({"CODAF_DEV_MODE": "true", "CODAF_OWNER_USER": "owner-42"})
    app = create_main_app(
        settings=settings,
        webauthn_store=PostgresWebAuthnStore(db_conn),
        broker=FakeCredentialBroker(),
    )
    app.state.db_conn = db_conn
    app.state.genie_client = client
    csrf = issue_csrf_token(settings.csrf_secret, settings.owner_user)
    hdrs = {
        "X-Forwarded-User": "owner-42",
        "Origin": "http://localhost:8000",
        "X-CoDAF-CSRF": csrf,
    }
    transport = httpx.ASGITransport(app=app, client=("203.0.113.5", 44444))
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost:8000") as hc:
        # Attention queue includes args_json for human inspection
        att = await hc.get("/api/attention", headers=hdrs)
        mcp_items = [i for i in att.json()["items"] if i["kind"] == "mcp_write_approval"]
        assert any(
            i["approval_id"] == w2["approval_id"]
            and i["args_json"] == {"project": "ENG", "summary": "Test"}
            for i in mcp_items
        )

        # Missing fresh OBO token -> 401
        no_obo = await hc.post(
            f"/api/mcp-approvals/{w2['approval_id']}/approve",
            json={
                "expected_args_sha256": w2["args_sha256"],
                "expected_mcp_service": w2["mcp_service"],
            },
            headers=hdrs,
        )
        assert no_obo.status_code == 401

        # Wrong hash -> 409
        bad_hash = await hc.post(
            f"/api/mcp-approvals/{w2['approval_id']}/approve",
            json={"expected_args_sha256": "f" * 64, "expected_mcp_service": w2["mcp_service"]},
            headers={**hdrs, "X-Forwarded-Access-Token": "obo-fresh-http"},
        )
        assert bad_hash.status_code == 409

        # Correct hash + fresh OBO -> 200 and executes
        ok_http = await hc.post(
            f"/api/mcp-approvals/{w2['approval_id']}/approve",
            json={
                "expected_args_sha256": w2["args_sha256"],
                "expected_mcp_service": w2["mcp_service"],
            },
            headers={**hdrs, "X-Forwarded-Access-Token": "obo-fresh-http"},
        )
        assert ok_http.status_code == 200
        assert ok_http.json()["status"] == "executed"
        assert executed_calls[-1] == (
            "jira_create_issue",
            {"project": "ENG", "summary": "Test"},
            "Bearer obo-fresh-http",
        )


async def test_genie_mcp_jsonrpc_session_discovery_and_ask_poll_result(
    db_conn: psycopg.AsyncConnection,
) -> None:
    import json

    rpc_log: list[tuple[str, str | None]] = []
    poll_count = 0

    def rpc_handler(request: httpx.Request) -> httpx.Response:
        nonlocal poll_count
        body = json.loads(request.content.decode("utf-8"))
        method = body["method"]
        sid = request.headers.get("mcp-session-id")
        rpc_log.append((method, sid))

        if method == "initialize":
            return httpx.Response(
                200,
                headers={"Mcp-Session-Id": "sess-mcp-99"},
                json={"jsonrpc": "2.0", "id": body["id"], "result": {"capabilities": {}}},
            )
        if method == "tools/list":
            assert sid == "sess-mcp-99"
            return httpx.Response(
                200,
                json={
                    "jsonrpc": "2.0",
                    "id": body["id"],
                    "result": {
                        "tools": [
                            {"name": "genie_ask", "description": "Ask Genie One"},
                            {"name": "slack_post_message", "description": "Post to Slack"},
                        ]
                    },
                },
            )
        if method == "tools/call":
            assert sid == "sess-mcp-99"
            name = body["params"]["name"]
            if name == "genie_ask":
                return httpx.Response(
                    200,
                    json={
                        "jsonrpc": "2.0",
                        "id": body["id"],
                        "result": {
                            "structuredContent": {
                                "conversation_id": "gconv-1",
                                "message_id": "gmsg-1",
                                "status": "EXECUTING_QUERY",
                            }
                        },
                    },
                )
            if name == "genie_poll_response":
                poll_count += 1
                st = "COMPLETED" if poll_count >= 2 else "EXECUTING_QUERY"
                return httpx.Response(
                    200,
                    json={
                        "jsonrpc": "2.0",
                        "id": body["id"],
                        "result": {
                            "structuredContent": {
                                "conversation_id": "gconv-1",
                                "message_id": "gmsg-1",
                                "status": st,
                                "attachment_id": "att-1" if st == "COMPLETED" else None,
                            }
                        },
                    },
                )
            if name == "genie_get_query_result":
                return httpx.Response(
                    200,
                    json={
                        "jsonrpc": "2.0",
                        "id": body["id"],
                        "result": {
                            "structuredContent": {
                                "columns": ["region", "revenue"],
                                "rows": [["NA", 125000]],
                            }
                        },
                    },
                )
        raise AssertionError(f"Unexpected MCP RPC: {body}")

    client = GenieOneClient(
        conn=db_conn,
        workspace_host="https://ws.cloud.databricks.com",
        broker=FakeCredentialBroker(state="RUNNING", token="broker-tok"),
        transport=httpx.MockTransport(rpc_handler),
    )

    tools = await client.discover_tools(obo_token="obo-1")
    by_name = {t["name"]: t for t in tools}
    assert by_name["genie_ask"]["read_only"] is True
    assert by_name["slack_post_message"]["read_only"] is False

    res = await client.ask_and_poll(
        question="Top revenue by region",
        team_id="t1",
        owner_user="owner-42",
        factory_id="f1",
        obo_token="obo-1",
        poll_interval_seconds=0.0,
    )
    assert res["status"] == "completed"
    assert res["conversation_id"] == "gconv-1"
    assert res["query_result"] == {"columns": ["region", "revenue"], "rows": [["NA", 125000]]}
    assert poll_count == 2
    assert rpc_log[0] == ("initialize", None)
    assert rpc_log[1] == ("tools/list", "sess-mcp-99")


async def test_a2ui_sse_envelope_seq_conflict_and_llm_suggested_preference(
    db_conn: psycopg.AsyncConnection,
) -> None:
    settings = load_settings(
        {
            "CODAF_DEV_MODE": "true",
            "CODAF_OWNER_USER": "owner-42",
            "CODAF_APP_HOST": "ws.cloud.databricks.com",
        }
    )
    app = create_main_app(
        settings=settings,
        webauthn_store=PostgresWebAuthnStore(db_conn),
        broker=FakeCredentialBroker(),
    )
    app.state.db_conn = db_conn
    app.state.a2ui_engine = A2UIEngine(workspace_host="ws.cloud.databricks.com")

    csrf = issue_csrf_token(settings.csrf_secret, settings.owner_user)
    headers = {
        "X-Forwarded-User": "owner-42",
        "Origin": "http://localhost:8000",
        "X-CoDAF-CSRF": csrf,
    }
    transport = httpx.ASGITransport(app=app, client=("203.0.113.5", 44444))
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost:8000") as client:
        turn = await client.post(
            "/api/a2ui/turn",
            json={"mode": "ask_genie", "prompt": "Summarize revenue", "factory_id": "f1"},
            headers=headers,
        )
        assert turn.status_code == 200
        surface_id = turn.json()["surface_id"]
        seq = turn.json()["envelope_seq"]
        assert seq == 1

        # SSE stream replays with Last-Event-ID support & no-cache headers
        sse = await client.get(f"/api/a2ui/stream/{surface_id}", headers=headers)
        assert sse.status_code == 200
        assert sse.headers["cache-control"] == "no-cache"
        assert sse.headers["x-accel-buffering"] == "no"
        assert f"id: {seq}" in sse.text

        # Stale expected_seq returns 409 Conflict
        stale = await client.post(
            "/api/a2ui/event",
            json={
                "surface_id": surface_id,
                "expected_seq": 999,
                "action": "run_genie_followup",
                "payload": {"query": "drill down"},
            },
            headers=headers,
        )
        assert stale.status_code == 409

        # save_preference_suggestion stores quarantined pref tagged llm_suggested
        pref_ev = await client.post(
            "/api/a2ui/event",
            json={
                "surface_id": surface_id,
                "expected_seq": seq,
                "action": "save_preference_suggestion",
                "payload": {
                    "factory_id": "f1",
                    "pref_key": "chart_style",
                    "value_text": "Prefer concise tables",
                    "raw_signal": "Summarize revenue in a concise table",
                },
            },
            headers=headers,
        )
        assert pref_ev.status_code == 200
        assert pref_ev.json()["preference"]["status"] == "quarantined"
        assert pref_ev.json()["preference"]["source_type"] == "llm_suggested"


async def test_the_read_allowlist_covers_only_genie_one_and_never_cancel(
    db_conn: psycopg.AsyncConnection,
) -> None:
    """#182 review: an allowlisted name on another MCP service, or a cancel, waits for approval."""

    def _no_network(request: httpx.Request) -> httpx.Response:
        raise AssertionError(f"unapproved MCP call reached the network: {request.url}")

    client = GenieOneClient(
        conn=db_conn,
        workspace_host="https://ws.cloud.databricks.com",
        transport=httpx.MockTransport(_no_network),
    )
    for tool_name, service in (
        ("genie_ask", "system.ai.some_other_service"),
        ("genie_cancel_response", "system.ai.genie_one_mcp"),
    ):
        res = await client.invoke_tool(
            tool_name=tool_name,
            arguments={"conversation_id": "c1"},
            team_id="t1",
            owner_user="owner-42",
            factory_id="f1",
            obo_token="obo-1",
            mcp_service=service,
        )
        assert res["status"] == "approval_required", (tool_name, service)
