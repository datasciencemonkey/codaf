"""#182 / #257: the runtime builds the Agent Bricks main agent; it serves the main TCP app only."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import psycopg
import pytest

import codaf.runtime as runtime
from codaf.agentbricks.agent import AgentBricksMainAgent
from codaf.config import load_settings

WS = "https://ws-182.cloud.databricks.com"


async def test_the_runtime_builds_the_main_agent_and_only_the_main_app_gets_it(
    pg_dsn: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(runtime, "COMPONENTS", runtime.build_component_registry())
    monkeypatch.setenv("CODAF_ORCHESTRATOR_MODEL", "system.ai.claude-sonnet-5-5")
    monkeypatch.setenv("CODAF_REFUSAL_FALLBACK_MODEL", "system.ai.claude-haiku-5-5")
    async with await psycopg.AsyncConnection.connect(pg_dsn, autocommit=True) as prep:
        await prep.execute("DROP SCHEMA IF EXISTS codaf CASCADE")
    main_app, path_a_app = SimpleNamespace(state=SimpleNamespace()), SimpleNamespace(
        state=SimpleNamespace()
    )
    settings = load_settings(
        {
            "CODAF_DEV_MODE": "true",
            "CODAF_DEVELOPER_MODE": "true",
            "CODAF_OWNER_USER": "owner-182@example.com",
            "CODAF_APP_HOST": "127.0.0.1:1",
            "CODAF_PATH_A_SOCKET": str(tmp_path / "sock" / "a.sock"),
            "CODAF_ENABLE_TERMINAL": "false",
        }
    )
    async with runtime.bootstrap_runtime(
        settings, dsn=pg_dsn, workspace_host=WS, cred_key="v1:test-key-182"
    ) as rt:
        dev = rt.parts["developer"]
        rt.attach_to(main_app, path_a_app)
        assert isinstance(rt.main_agent, AgentBricksMainAgent)
        assert main_app.state.main_agent is rt.main_agent
        assert not hasattr(path_a_app.state, "main_agent")
        # Path A drafts tickets through the same drafter, never through the agent
        assert path_a_app.state.ticket_drafter is dev.ticket_drafter
        assert rt.main_agent._parts[-1]._drafter is dev.ticket_drafter
        assert rt.main_agent._model == dev.ticket_drafter.model == "system.ai.claude-sonnet-5-5"
        assert rt.main_agent._refusal_fallback_model == "system.ai.claude-haiku-5-5"
        assert rt.main_agent._a2ui is rt.a2ui_engine
        assert rt.main_agent._genie is rt.genie
