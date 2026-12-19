"""TDD (#139): the orchestrator's read-only ``list_sandboxes`` tool uses the SDK client."""

from __future__ import annotations

import json
from typing import Any

import psycopg
import pytest

from codaf.a2ui.engine import A2UIEngine
from codaf.execution import sandbox_sdk
from codaf.interfaces.sandbox import SandboxInfo, SandboxState
from codaf.llm.orchestrator import AnthropicOrchestrator
from codaf.protocols import FakeCredentialBroker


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
    orch = AnthropicOrchestrator(
        conn=db_conn,
        workspace_host="https://ws.cloud.databricks.com",
        a2ui_engine=A2UIEngine(workspace_host="ws.cloud.databricks.com", db=db_conn),
        broker=FakeCredentialBroker(),
    )
    tools = orch._build_bounded_tools(
        owner_user="owner-42",
        team_id="default",
        factory_id=None,
        mode="plan_coding",
        obo_token="obo",
        emitted_envelopes=[],
    )
    [tool] = [t for t in tools if t.name == "list_sandboxes"]
    out = json.loads(await tool.func())
    assert seen == {"prefix": "pf-", "provider_kind": "secure_code"}
    assert out["sandboxes"] == [
        {"sandbox_id": "pf-run-r1-abc", "name": "pf-run-r1", "state": "RUNNING"}
    ]
