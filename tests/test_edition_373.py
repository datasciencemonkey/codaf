"""#373: the validation app (developer mode off): what exists, what does not, what still works.

The route lists are pinned in ``test_app_and_route_audit.py`` and the flag itself in
``test_config_and_protocols.py``; this file covers the agent and a real boot.
"""

from __future__ import annotations

import json
import re
from typing import Any

import psycopg
import pytest
from tests.agentbricks_support import MODEL, FakeGateway, text

from codaf.a2ui.engine import A2UIEngine
from codaf.agentbricks.agent import AgentBricksMainAgent
from codaf.agentbricks.prompt import MAIN_AGENT_SYSTEM_PROMPT, VALIDATION_SYSTEM_PROMPT
from codaf.agentbricks.store import AGENTBRICKS_SCHEMA, build_engine
from codaf.interfaces.main_agent import DEVELOPER_TOOLS, MAIN_AGENT_TOOLS, MainAgentTurn
from codaf.llm.ticket_drafter import TicketDrafter

WS_HOST = "https://ws.cloud.databricks.com"
VALIDATION_TOOLS = {"render_surface", "genie_ask", "list_skills", "load_skill", "read_skill_files"}


def _named_tools(prose: str) -> set[str]:
    return {t for t in MAIN_AGENT_TOOLS if re.search(rf"\b{t}\b", prose)}


@pytest.mark.parametrize("developer_mode", [False, True])
async def test_the_agents_tools_and_instructions_agree_in_each_edition(
    db_conn: psycopg.AsyncConnection, pg_dsn: str, developer_mode: bool
) -> None:
    """What the model is offered is exactly ``tool_names``, and no instruction, tool description
    or route hint names a tool that is off."""
    await db_conn.execute(f"DROP SCHEMA IF EXISTS {AGENTBRICKS_SCHEMA} CASCADE")

    class _Router:
        def __init__(self) -> None:
            self.asked: list[str] = []

        async def decide(self, prompt: str, *, token: str) -> None:
            self.asked.append(prompt)

    router = _Router()
    gateway = FakeGateway([text("Hello.")])
    agent = AgentBricksMainAgent(
        conn=db_conn,
        ticket_drafter=TicketDrafter(conn=db_conn, workspace_host=WS_HOST),
        a2ui_engine=A2UIEngine(workspace_host="localhost:8000", db=db_conn),
        workspace_host=WS_HOST,
        engine=build_engine(pg_dsn),
        model=MODEL,
        transport=gateway.transport,
        router=router,  # type: ignore[arg-type]
        developer_mode=developer_mode,
    )
    # "validated" and "partners": a coding and a Genie signal, so developer mode asks ai_decide
    prompt = "How many partners validated a connector this quarter?"
    try:
        turn = MainAgentTurn(owner_user="o", prompt=prompt, mode="ask_genie", obo_token="tok")
        await agent.run_turn(turn)
    finally:
        await agent.aclose()

    offered = gateway.tool_names()
    assert offered == agent.tool_names
    assert offered == (
        MAIN_AGENT_TOOLS - {"validate_pwaf"} if developer_mode else VALIDATION_TOOLS
    )
    body: dict[str, Any] = gateway.requests[0]["body"]
    system = body["messages"][0]["content"]
    assert _named_tools(json.dumps(system)) == offered
    # read_evidence's description names the validate_pwaf validator, which is no tool of its own
    assert _named_tools(json.dumps(body["tools"])) - {"validate_pwaf"} == offered
    # The route kinds describe developer mode's three routes, so only it breaks a tie
    assert router.asked == ([prompt] if developer_mode else [])


def test_the_validation_instructions_name_nothing_the_build_does_not_have() -> None:
    assert MAIN_AGENT_TOOLS - DEVELOPER_TOOLS == VALIDATION_TOOLS
    for gone in ("Sandbox", "Needs you", "the Floor", "Start on", "GitHub"):
        assert gone not in VALIDATION_SYSTEM_PROMPT, gone
    assert "Needs you" in MAIN_AGENT_SYSTEM_PROMPT  # developer mode keeps its own
