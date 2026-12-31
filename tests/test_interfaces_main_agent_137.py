"""TDD (#137): MainAgent protocol (spec §5.1). Contract only; issue 8 implements it."""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest

from codaf.interfaces.main_agent import (
    DEFAULT_MAIN_AGENT_MODEL,
    MAIN_AGENT_TOOLS,
    MainAgent,
    MainAgentEvent,
    MainAgentEventKind,
    MainAgentResult,
    MainAgentTurn,
    validate_main_agent_tools,
)


def test_tool_allowlist_is_exactly_spec_5_1() -> None:
    assert MAIN_AGENT_TOOLS == frozenset(
        {
            "render_surface",
            "draft_tickets",
            "list_factories",
            "query_runs",
            "get_run",
            "list_sandboxes",
            "genie_ask",
            "invoke_mcp_tool",
            "dispatch_run",
            "run_status",
            "read_evidence",
            "validate_pwaf",
            # #187: skills through the Unity Gateway Skills MCP (read-only)
            "list_skills",
            "load_skill",
            "read_skill_files",
            # #380: the validation part's: they read, and wake work that already waits
            "get_validation",
            "continue_validation",
            "propose_validation",
            "lookup_guidance",
            # #568: writes only the draft of the interview
            "note_product",
        }
    )


def test_model_default_matches_the_runtime_model_default() -> None:
    assert DEFAULT_MAIN_AGENT_MODEL == "system.ai.claude-opus-5-5"


def test_validate_tools_accepts_a_subset() -> None:
    assert validate_main_agent_tools(["draft_tickets", "dispatch_run"]) == frozenset(
        {"draft_tickets", "dispatch_run"}
    )


@pytest.mark.parametrize("tool", ["approve_run", "launch_run", "set_gate_inputs", "bash"])
def test_validate_tools_rejects_anything_outside_the_allowlist(tool: str) -> None:
    with pytest.raises(ValueError, match=tool):
        validate_main_agent_tools(["draft_tickets", tool])


def test_turn_repr_never_shows_the_obo_token() -> None:
    turn = MainAgentTurn(owner_user="o", prompt="hi", mode="chat", obo_token="secret-obo")
    assert "secret-obo" not in repr(turn)
    assert turn.principal == "owner_browser"


def test_turn_rejects_non_owner_browser_principals() -> None:
    with pytest.raises(ValueError):
        MainAgentTurn(owner_user="o", prompt="hi", mode="chat", principal="path_a")


class _EchoAgent:
    """Minimal conforming double proving the protocol is implementable as documented."""

    @property
    def tool_names(self) -> frozenset[str]:
        return frozenset({"draft_tickets"})

    async def stream_turn(self, turn: MainAgentTurn) -> AsyncIterator[MainAgentEvent]:
        yield MainAgentEvent(MainAgentEventKind.TEXT_DELTA, {"text": turn.prompt})
        yield MainAgentEvent(MainAgentEventKind.DONE, {"conversation_id": "c1"})

    async def run_turn(self, turn: MainAgentTurn) -> MainAgentResult:
        return MainAgentResult(conversation_id="c1", text=turn.prompt)

    async def aclose(self) -> None:
        return None


async def test_a_conforming_agent_satisfies_the_protocol() -> None:
    agent = _EchoAgent()
    assert isinstance(agent, MainAgent)
    events = [e async for e in agent.stream_turn(MainAgentTurn("o", "hi", "chat"))]
    assert events[-1].kind is MainAgentEventKind.DONE
    assert (await agent.run_turn(MainAgentTurn("o", "hi", "chat"))).surface is None
