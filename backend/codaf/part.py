"""What each app adds to the shared core (#394).

There are two parts, named in ``codaf.editions`` and nowhere else: this is not a plugin system.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Any

from codaf.interfaces.components import ComponentContext
from codaf.interfaces.main_agent import MainAgentTurn


class AgentPart:
    """What a part adds to the main agent. The defaults add nothing."""

    # The agent's whole instructions. With both parts loaded, the last part that has any wins.
    system_prompt: str | None = None
    tool_names: frozenset[str] = frozenset()
    # What the owner reads while a tool of this part runs
    tool_labels: Mapping[str, str] = {}

    def build_tools(
        self, turn: MainAgentTurn, *, secrets: tuple[str, ...], notes: dict[str, Any]
    ) -> list[Any]:
        """This part's tools for one turn, exactly ``tool_names``. ``secrets`` must be redacted
        from every result. ``notes`` is the turn's own: ``closing_blocks`` reads it back."""
        return []

    def route(self, prompt: str, *, token: str) -> Awaitable[str] | None:
        """One line for the turn's instructions on how to read ``prompt``, or None at once when
        there is nothing to ask. The awaitable never raises; an empty line adds nothing."""
        return None

    async def closing_blocks(self, notes: Mapping[str, Any]) -> list[dict[str, Any]]:
        """Server-built blocks for the end of the turn's final card."""
        return []


@dataclass(frozen=True, slots=True)
class Part:
    name: str
    agent: Callable[[ComponentContext], AgentPart]
