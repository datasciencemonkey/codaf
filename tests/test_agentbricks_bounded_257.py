"""The main agent's bounded tools (#257: moved out of the retired orchestrator, same schemas).

``list_sandboxes`` uses the SDK client (#139), ``get_run`` returns a failed run's details (#71),
``draft_tickets`` validates every draft before it is shown (#67), and every result is capped.
"""

from __future__ import annotations

import json
from typing import Any

import httpx2
import psycopg
import pytest

from codaf.a2ui.engine import A2UIEngine
from codaf.agentbricks.bounded import MAX_TOOL_RESULT_BYTES, build_bounded_tools, cap_tool_result
from codaf.db.migrations import run_migrations
from codaf.db.repos import FactoryConfig, FactoryRepo, RunEventRepo
from codaf.execution import sandbox_sdk
from codaf.interfaces.sandbox import SandboxInfo, SandboxState
from codaf.llm.ticket_drafter import TicketDrafter
from codaf.protocols import FakeCredentialBroker

WS = "https://ws.cloud.databricks.com"


def _tools(conn: Any, *, drafted: dict[str, Any] | None = None, transport: Any = None) -> dict:
    tools = build_bounded_tools(
        conn,
        a2ui=A2UIEngine(workspace_host="ws.cloud.databricks.com", db=conn),
        drafter=TicketDrafter(conn=conn, workspace_host=WS, transport=transport),
        genie=None,
        broker=FakeCredentialBroker(),
        workspace_host=WS,
        owner_user="owner-42",
        team_id="t1",
        mode="plan_coding",
        factory_id=None,
        obo_token="obo-1",
        emitted=[],
        drafted={"batch": None} if drafted is None else drafted,
    )
    return {t.name: t for t in tools}


async def _call(tool: Any, args: dict[str, Any] | None = None) -> Any:
    return json.loads(await tool.on_invoke_tool(None, json.dumps(args or {})))


async def test_list_sandboxes_lists_partyfact_sandboxes_via_the_sdk_client(
    db_conn: psycopg.AsyncConnection, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: dict[str, Any] = {}

    async def fake_list(self: Any, *, name_prefix: str) -> list[SandboxInfo]:
        seen["prefix"] = name_prefix
        seen["provider_kind"] = self.credential_provider.kind.value
        return [
            SandboxInfo(
                sandbox_id="pf-run-r1-abc",
                name="pf-run-r1",
                state=SandboxState.RUNNING,
                idle_timeout_seconds=900,
                created_at=0.0,
            )
        ]

    monkeypatch.setattr(sandbox_sdk.SdkSandboxClient, "list_sandboxes", fake_list)
    out = await _call(_tools(db_conn)["list_sandboxes"])
    assert seen == {"prefix": "pf-", "provider_kind": "secure_code"}
    assert out["sandboxes"] == [
        {"sandbox_id": "pf-run-r1-abc", "name": "pf-run-r1", "state": "RUNNING"}
    ]


async def test_get_run_returns_a_failed_runs_summary_and_report(
    db_conn: psycopg.AsyncConnection,
) -> None:
    await run_migrations(db_conn)
    await RunEventRepo(db_conn).create_run(
        run_id="run-inspect-99",
        team_id="t1",
        launched_by="owner-42",
        factory_id="f1",
        issue_number=12,
        target="sandbox",
        base_sha="abc123",
    )
    await db_conn.execute(
        """
        UPDATE codaf.runs
        SET state = 'needs_human', exit_code = 1, summary = 'Tests failed in test_auth.py',
            report_json = %s::jsonb
        WHERE run_id = 'run-inspect-99'
        """,
        (json.dumps({"changed_files": ["backend/auth.py"], "commit_count": 1}),),
    )
    out = await _call(_tools(db_conn)["get_run"], {"run_id": "run-inspect-99"})
    assert (out["state"], out["exit_code"]) == ("needs_human", 1)
    assert out["summary"] == "Tests failed in test_auth.py"
    assert out["report_json"]["changed_files"] == ["backend/auth.py"]


def test_tool_results_are_capped_with_an_explicit_marker() -> None:
    capped = cap_tool_result("é" * MAX_TOOL_RESULT_BYTES)
    assert len(capped.encode("utf-8")) <= MAX_TOOL_RESULT_BYTES
    assert capped.endswith("...[TRUNCATED]")


async def test_draft_tickets_returns_a_grounded_draft_and_refuses_a_denied_path(
    db_conn: psycopg.AsyncConnection,
) -> None:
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

    def _ticket(title: str, path: str, deps: list[int]) -> dict[str, Any]:
        return {"title": title, "goal": "g", "acceptance_criteria": ["ok"],
                "declared_paths": [path], "depends_on": deps}

    replies = [
        {"tickets": [_ticket("Add metrics endpoint", "backend/codaf/api/metrics.py", [10])]},
        {"tickets": [_ticket("Sneaky workflow edit", ".github/workflows/ci.yml", [])]},
    ]
    requests: list[dict[str, Any]] = []

    def gateway(request: httpx2.Request) -> httpx2.Response:
        requests.append(json.loads(request.content.decode("utf-8")))
        return httpx2.Response(
            200,
            json={
                "id": "msg_draft", "type": "message", "role": "assistant",
                "model": "system.ai.claude-opus-5-5",
                "content": [{"type": "text", "text": json.dumps(replies.pop(0))}],
                "stop_reason": "end_turn", "stop_sequence": None,
                "usage": {"input_tokens": 90, "output_tokens": 50},
            },
        )

    drafted: dict[str, Any] = {"batch": None}
    tool = _tools(db_conn, drafted=drafted, transport=httpx2.MockTransport(gateway))[
        "draft_tickets"
    ]
    out = await _call(tool, {"request": "Add metrics", "target_factory_id": "f-scoped"})
    assert [d["declared_paths"] for d in out["drafts"]] == [["backend/codaf/api/metrics.py"]]
    assert drafted["batch"]["drafts"] == out["drafts"]
    assert requests[0]["output_config"]["format"]["type"] == "json_schema"
    assert "temperature" not in requests[0]

    out = await _call(tool, {"request": "Modify CI", "target_factory_id": "f-scoped"})
    assert "denied path" in out["error"]
    assert drafted["batch"] is None  # a failed draft leaves no hand-off behind
