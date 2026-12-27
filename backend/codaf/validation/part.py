"""The validation app's part (#394, #380): its agent tools and what the agent knows each turn."""

from __future__ import annotations

import json
import weakref
from collections.abc import Callable, Mapping
from typing import Any

from agents import FunctionTool

from codaf.agentbricks.cards import HANDOFF_ID_PREFIX
from codaf.interfaces.components import ComponentContext
from codaf.interfaces.main_agent import MainAgentTurn
from codaf.part import AgentPart, CoreServices, Part, PartRuntime
from codaf.validation.agent_state import State, read_state
from codaf.validation.agent_tools import TOOLS, build_validation_tools
from codaf.validation.prompt import VALIDATION_SYSTEM_PROMPT

NO_VALIDATION = {
    "validations": "none yet",
    "next_step": {"who": "you", "what": "Start a validation: say which product it is for."},
}
# The app that uses a pool, so that the agent finds the runner on ``app.state``. The agent is
# built before the app exists.
_apps: weakref.WeakKeyDictionary[Any, weakref.ref[Any]] = weakref.WeakKeyDictionary()


def _runner_of(pool: Any) -> Any | None:
    app = _apps[pool]() if pool in _apps else None
    return getattr(app.state, "validation_runner", None) if app is not None else None


class ValidationAgent(AgentPart):
    system_prompt = VALIDATION_SYSTEM_PROMPT
    tools = TOOLS

    def __init__(
        self, *, conn: Any = None, settings: Any = None,
        runner: Callable[[], Any | None] = lambda: None,
    ) -> None:
        self._conn = conn
        self._settings = settings
        self._runner = runner
        self._told: dict[str, frozenset[str]] = {}  # per owner, what the last answer could know

    def _kick(self) -> bool:
        runner = self._runner()
        if runner is None:
            return False
        runner.kick("the owner's message")
        return True

    async def _read(self, owner: str, validation_id: str | None = None) -> State:
        return await read_state(
            self._conn, owner=owner, settings=self._settings, validation_id=validation_id,
            running=self._runner() is not None, told_before=self._told.get(owner),
        )

    async def turn_context(self, turn: MainAgentTurn, *, notes: dict[str, Any]) -> str:
        """Wake what can go on, then read once. The model gets this whether it asks or not."""
        self._kick()
        state = await self._read(turn.owner_user)
        notes["told"] = (turn.owner_user, state.finished)
        if state.told is None:
            # The developer app is about other work too
            developer = getattr(self._settings, "developer_mode", False) is True
            return "" if developer else json.dumps(NO_VALIDATION)
        return json.dumps(state.told, ensure_ascii=False)

    def build_tools(
        self, turn: MainAgentTurn, *, secrets: tuple[str, ...], notes: dict[str, Any]
    ) -> list[FunctionTool]:
        async def read(validation_id: str | None) -> dict[str, Any]:
            return (await self._read(turn.owner_user, validation_id)).told or NO_VALIDATION

        return build_validation_tools(
            read=read, kick=self._kick, secrets=secrets, cards=notes.setdefault("cards", []),
            app_host=str(getattr(self._settings, "app_host", "") or ""),
        )

    async def closing_blocks(self, notes: Mapping[str, Any]) -> list[dict[str, Any]]:
        """The turn was answered: what it told is no news next time. Then its links."""
        if "told" in notes:
            owner, finished = notes["told"]
            self._told[owner] = finished
        blocks: list[dict[str, Any]] = []
        for n, card in enumerate(notes.get("cards", ())[:3]):
            where = f"[{card['label']}]({card['link']})" if card["link"] else (
                f"{card['label']}: open Your validations."
            )
            blocks += [
                {"id": f"{HANDOFF_ID_PREFIX}validation-{n}", "component": "Text",
                 "props": {"text": card["text"]}},
                {"id": f"{HANDOFF_ID_PREFIX}validation-link-{n}", "component": "Markdown",
                 "props": {"text": where}},
            ]
        return blocks


class ValidationRuntime(PartRuntime):
    def __init__(self, core: CoreServices) -> None:
        self._pool = core.context.pool

    def attach(self, main_app: Any, path_a_app: Any | None) -> None:
        _apps[self._pool] = weakref.ref(main_app)


def _agent(ctx: ComponentContext) -> ValidationAgent:
    return ValidationAgent(
        conn=ctx.pool, settings=ctx.settings, runner=lambda: _runner_of(ctx.pool)
    )


PART = Part(name="validation", agent=_agent, runtime=ValidationRuntime)
