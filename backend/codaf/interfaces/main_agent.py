"""MainAgent: the chat agent embedded in the PartyFact app (spec §5, §5.1). Contract only.

Issue 8 (#182) implements it as ``codaf.agentbricks.agent.AgentBricksMainAgent`` on an embedded
Agent Bricks ``DurableAgentServer`` (OpenAI Agents SDK), built by the ``main_agent`` component
slot. Since #257 it is the only main agent (the orchestrator it replaced is retired). The
adapter exists so the embed can later move to a sibling app as a deployment change, not a
rewrite (§16 O6).

Invariants every implementation keeps:

* **Tools.** Only names in ``MAIN_AGENT_TOOLS`` (``validate_main_agent_tools``). ``render_surface``
  still builds A2UI through ``backend/codaf/a2ui/engine.py`` against ``shared/a2ui-catalog.json``
  (AGENTS.md invariant 8). ``draft_tickets`` drafts, never approves. ``list_factories``,
  ``query_runs``, ``get_run``, ``list_sandboxes``, ``run_status``, ``read_evidence`` and the
  skills tools (``list_skills``, ``load_skill``, ``read_skill_files``) are read-only.
  ``genie_ask`` uses the OBO token of the current request (``MainAgentTurn.obo_token``); since
  #221 it is how the agent itself answers data questions (one input, no modes: ``mode`` is
  metadata from older clients).
  ``invoke_mcp_tool`` keeps the read-only allowlist; writes wait for the owner's approval.
  In the validation app (developer mode off, #373) none of ``DEVELOPER_TOOLS`` is offered, and
  the instructions name none of them. ``get_validation``, ``continue_validation``,
  ``propose_validation`` and ``lookup_guidance`` (#380) are offered in both apps; none can set a
  status, claim, approve or send. ``note_product`` (#568), also in both, writes only the draft of
  the interview, for the validation in ``MainAgentTurn.validation_id``. It counts for nothing until
  the owner accepts it on the page.
* **The Gate is never skipped.** ``dispatch_run(repo, intent)`` (#221) only creates a pending
  launch row naming one **unapproved** chat ticket (plus the repo's factory when the owner has
  none); the owner approves in the UI and the 6-check Gate runs as today. No tool can approve,
  launch, change an approved ticket, or change an existing factory's config.
* **Preferences** are injected into the instructions per turn with the 800-token cap and the
  quarantine rules (AGENTS.md invariant 7).
* **Model** is a pinned ``system.ai`` Claude model through Unity Gateway, read from
  ``CODAF_ORCHESTRATOR_MODEL`` (default ``DEFAULT_MAIN_AGENT_MODEL``).
* **Routes** mount inside the main TCP app via ``backend/codaf/api/registry.py`` behind the
  owner + JWKS + Origin + CSRF middleware. Never on the Path A socket. Turns therefore always
  come from ``owner_browser``.
* **Untrusted output.** Agent text is never used to flip run state (AGENTS.md invariant 9).
* ``stream_turn`` ends with exactly one DONE or ERROR event. ``obo_token`` is never logged,
  persisted, or passed to a subprocess.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterable, Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Protocol, runtime_checkable

DEFAULT_MAIN_AGENT_MODEL = "system.ai.claude-opus-5-5"
# `dispatch_run` proposals (#182, #184): resolved only by the owner in Needs you
MAIN_AGENT_INTAKE_SOURCE = "main_agent"

MAIN_AGENT_TOOLS: frozenset[str] = frozenset(
    {
        # Carried over from orchestrator.py (§5.1 table).
        "render_surface",
        "draft_tickets",
        "list_factories",
        "query_runs",
        "get_run",
        "list_sandboxes",
        "genie_ask",
        "invoke_mcp_tool",
        # New in PartyFact.
        "dispatch_run",
        "run_status",
        "read_evidence",
        "validate_pwaf",
        # #187: skills through the Unity Gateway Skills MCP, read-only (codaf.skills.mcp).
        "list_skills",
        "load_skill",
        "read_skill_files",
        # #380: the validation part's, in both apps. They read, and wake work that already waits.
        "get_validation",
        "continue_validation",
        "propose_validation",
        "lookup_guidance",
        # #568: drafts what the product does, for the validation on the page. The owner accepts it.
        "note_product",
    }
)

# #373: offered only in developer mode; the validation app's agent does not have them.
DEVELOPER_TOOLS: frozenset[str] = frozenset(
    {
        "draft_tickets",
        "list_factories",
        "query_runs",
        "get_run",
        "list_sandboxes",
        "invoke_mcp_tool",
        "dispatch_run",
        "run_status",
        "read_evidence",
        "validate_pwaf",
    }
)

OWNER_BROWSER = "owner_browser"


def validate_main_agent_tools(names: Iterable[str]) -> frozenset[str]:
    """Return ``names`` as a frozenset; ValueError naming any tool outside the allowlist."""
    tools = frozenset(names)
    unknown = sorted(tools - MAIN_AGENT_TOOLS)
    if unknown:
        raise ValueError(f"MainAgent tools outside the §5.1 allowlist: {', '.join(unknown)}")
    return tools


@dataclass(frozen=True, slots=True)
class MainAgentTurn:
    """One owner prompt: who asked, what, and the request's OBO token (never shown)."""

    owner_user: str
    prompt: str
    mode: str
    # Agent Bricks ignores it (#206): every turn joins the owner's one conversation.
    conversation_id: str | None = None
    factory_id: str | None = None
    team_id: str = "default"
    obo_token: str | None = field(default=None, repr=False)
    idempotency_key: str | None = None
    principal: str = OWNER_BROWSER
    # #220: the agent turn's id (its A2UI surface), so a run it proposes links back to it
    turn_id: str | None = None
    # #568: the validation that is open on the owner's page. None: none, or an older client
    validation_id: str | None = None

    def __post_init__(self) -> None:
        if self.principal != OWNER_BROWSER:
            raise ValueError("MainAgent turns come only from owner_browser (main TCP app)")


class MainAgentEventKind(StrEnum):
    TEXT_DELTA = "text_delta"
    SURFACE = "surface"  # an A2UI v1.0 message built by A2UIEngine
    TOOL_CALL = "tool_call"
    TOOL_RESULT = "tool_result"
    ERROR = "error"
    DONE = "done"


@dataclass(frozen=True, slots=True)
class MainAgentEvent:
    kind: MainAgentEventKind
    payload: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class MainAgentResult:
    """Final turn outcome. ``surface`` is the last A2UI surface, if one was rendered."""

    conversation_id: str
    text: str = ""
    surface: Mapping[str, Any] | None = None


@runtime_checkable
class MainAgent(Protocol):
    """The embedded chat agent. See module docstring for the invariants."""

    @property
    def tool_names(self) -> frozenset[str]:
        """Tools exposed to the model; always a subset of ``MAIN_AGENT_TOOLS``."""
        ...

    def stream_turn(self, turn: MainAgentTurn) -> AsyncIterator[MainAgentEvent]:
        """Run a turn, yielding events; the last is exactly one DONE or ERROR."""
        ...

    async def run_turn(self, turn: MainAgentTurn) -> MainAgentResult:
        """Run a turn to completion."""
        ...

    async def aclose(self) -> None:
        """Release clients and background tasks."""
        ...
