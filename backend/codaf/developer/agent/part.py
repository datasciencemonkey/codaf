"""``DeveloperAgent``: what the developer app adds to the main agent (#394)."""

from __future__ import annotations

from collections.abc import Awaitable, Mapping
from typing import Any

from agents import FunctionTool

from codaf.a2ui.engine import A2UIEngine
from codaf.db.pool import DbTarget
from codaf.developer.agent.bounded import build_bounded_tools
from codaf.developer.agent.handoff import plan_handoff_blocks
from codaf.developer.agent.prompt import MAIN_AGENT_SYSTEM_PROMPT
from codaf.developer.agent.routing import AiDecideRouter, is_ambiguous, route_hint
from codaf.developer.agent.tools import RepoLookup, build_new_tools
from codaf.genie.client import GenieOneClient
from codaf.github.public_repo import DEFAULT_GITHUB_HOST, lookup_public_repo
from codaf.interfaces.main_agent import MainAgentTurn
from codaf.llm.ticket_drafter import TicketDrafter
from codaf.part import AgentPart, ToolWords
from codaf.protocols import CredentialBroker


class DeveloperAgent(AgentPart):
    system_prompt = MAIN_AGENT_SYSTEM_PROMPT
    # Every name in DEVELOPER_TOOLS but `validate_pwaf`, which the spec allows and nobody built
    tools = {
        "list_factories": ToolWords(10, "Checking your repos…", "Checking your repos"),
        "list_sandboxes": ToolWords(20, "Checking Databricks Sandboxes…", "Checking Sandboxes"),
        "query_runs": ToolWords(30, "Checking recent runs…", "Checking runs"),
        "get_run": ToolWords(40, "Reading run report…", "Reading a run"),
        "invoke_mcp_tool": ToolWords(
            50, "Calling workspace MCP tool…", "Using a workspace tool"
        ),
        "draft_tickets": ToolWords(60, "Drafting grounded coding tickets…", "Planning the work"),
        "dispatch_run": ToolWords(90, "Recording a pending launch…", "Proposing a run"),
        "run_status": ToolWords(100, "Checking run status…", "Checking a run"),
        "read_evidence": ToolWords(110, "Reading run evidence…", "Reading the evidence"),
    }

    def __init__(
        self,
        *,
        conn: DbTarget,
        ticket_drafter: TicketDrafter,
        a2ui_engine: A2UIEngine,
        workspace_host: str,
        broker: CredentialBroker | None = None,
        genie: GenieOneClient | None = None,
        github_host: str = DEFAULT_GITHUB_HOST,
        repo_lookup: RepoLookup = lookup_public_repo,
        router: AiDecideRouter | None = None,
    ) -> None:
        self._conn = conn
        self._drafter = ticket_drafter
        self._a2ui = a2ui_engine
        self._workspace_host = workspace_host.rstrip("/")
        self._broker = broker
        self._genie = genie
        self._github_host = github_host
        self._repo_lookup = repo_lookup
        # #272: ai_decide breaks a tie between the three routes (None: the agent decides alone)
        self._router = router

    def build_tools(
        self, turn: MainAgentTurn, *, secrets: tuple[str, ...], notes: dict[str, Any]
    ) -> list[FunctionTool]:
        notes.setdefault("batch", None)
        return [
            *build_bounded_tools(
                self._conn,
                drafter=self._drafter,
                genie=self._genie,
                broker=self._broker,
                workspace_host=self._workspace_host,
                owner_user=turn.owner_user,
                team_id=turn.team_id,
                factory_id=turn.factory_id,
                obo_token=turn.obo_token,
                drafted=notes,
                secrets=secrets,
            ),
            *build_new_tools(
                self._conn,
                owner_user=turn.owner_user,
                secrets=secrets,
                repo_lookup=self._repo_lookup,
                turn_id=turn.turn_id,
            ),
        ]

    def route(self, prompt: str, *, token: str) -> Awaitable[str] | None:
        # Only a message whose signals disagree asks ai_decide (2-4 s), as the owner
        if self._router is None or not is_ambiguous(prompt):
            return None
        return self._ask_route(self._router, prompt, token)

    @staticmethod
    async def _ask_route(router: AiDecideRouter, prompt: str, token: str) -> str:
        return route_hint(await router.decide(prompt, token=token))

    async def closing_blocks(self, notes: Mapping[str, Any]) -> list[dict[str, Any]]:
        # No modes (#221): a turn whose draft validated gets the hand-off, whatever mode it sent
        return await plan_handoff_blocks(
            self._conn, self._a2ui, github_host=self._github_host, batch=notes.get("batch")
        )
