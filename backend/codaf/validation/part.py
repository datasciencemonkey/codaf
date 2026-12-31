"""The validation app's part (#394, #380): its agent tools and what the agent knows each turn."""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from functools import partial
from typing import Any

from agents import FunctionTool

from codaf.agentbricks.cards import HANDOFF_ID_PREFIX
from codaf.interfaces.components import ComponentContext
from codaf.interfaces.main_agent import MainAgentTurn
from codaf.llm.gateway_token import resolve_token
from codaf.part import AgentPart, Part
from codaf.validation import interview_tool
from codaf.validation.agent_state import State, read_state, reviewed_against
from codaf.validation.agent_tools import TOOLS, build_validation_tools
from codaf.validation.prompt import VALIDATION_SYSTEM_PROMPT
from codaf.validation.startup import ValidationRuntime as RunnerRuntime

NO_VALIDATION = {
    "validations": "none yet",
    "next_step": {"who": "you", "what": "Start a validation: say which product it is for."},
    "reviewed_against": reviewed_against(None),
}
# The app that uses a pool, so that the agent finds the runner on ``app.state``. The agent is
# built before the app exists.
_apps: dict[Any, Any] = {}


def _runner_of(pool: Any) -> Any | None:
    app = _apps.get(pool)
    return getattr(app.state, "validation_runner", None) if app is not None else None


class ValidationAgent(AgentPart):
    system_prompt = VALIDATION_SYSTEM_PROMPT
    tools = TOOLS

    def __init__(
        self, *, conn: Any = None, settings: Any = None,
        runner: Callable[[], Any | None] = lambda: None, workspace_host: str = "",
        broker: Any = None,
    ) -> None:
        self._conn = conn
        self._settings = settings
        self._runner = runner
        self._host = workspace_host if "://" in workspace_host else f"https://{workspace_host}"
        self._broker = broker
        self._told: dict[str, frozenset[str]] = {}  # per owner, the ended work it was told about
        self._has_some: set[str] = set()  # the owners whose last read found a validation

    def _kick(self) -> bool:
        runner = self._runner()
        if runner is None:
            return False
        runner.kick("the owner's message")
        return True

    async def _read(
        self, owner: str, validation_id: str | None = None,
        first_talk: dict[str, Any] | None = None,
    ) -> State:
        return await read_state(
            self._conn, owner=owner, settings=self._settings, validation_id=validation_id,
            running=self._runner() is not None, told_before=self._told.get(owner),
            first_talk=first_talk,
        )

    async def turn_context(self, turn: MainAgentTurn, *, notes: dict[str, Any]) -> str:
        """Keep the message for the talk about the product, wake what can go on, then read once.
        The model gets this whether it asks or not."""
        # The developer app is about other work too: without a validation, nothing is said there
        developer = getattr(self._settings, "developer_mode", False) is True
        notes["quiet_if_unread"] = developer and turn.owner_user not in self._has_some
        # First: what the partner said stays, whatever fails after this
        talk = notes["talk"] = await interview_tool.listen(self._conn, turn)
        self._kick()
        state = await self._read(
            turn.owner_user, talk.validation_id if talk else None,
            await interview_tool.told(self._conn, talk) if talk and talk.is_open else None)
        notes["owner"], notes["told"] = turn.owner_user, state.finished
        if state.told is None:
            self._has_some.discard(turn.owner_user)
            return "" if developer else json.dumps(NO_VALIDATION)
        self._has_some.add(turn.owner_user)
        return json.dumps(state.told, ensure_ascii=False)

    def build_tools(
        self, turn: MainAgentTurn, *, secrets: tuple[str, ...], notes: dict[str, Any]
    ) -> list[FunctionTool]:
        async def read(validation_id: str | None) -> dict[str, Any]:
            state = await self._read(turn.owner_user, validation_id)
            notes["owner"] = turn.owner_user
            notes["told"] = notes.get("told", frozenset()) | state.finished
            return state.told or NO_VALIDATION

        second_reader = partial(
            interview_tool.second_look, host=self._host,
            token=lambda: resolve_token(turn.obo_token, self._broker))
        return [
            *build_validation_tools(
                read=read, kick=self._kick, secrets=secrets, cards=notes.setdefault("cards", []),
                app_host=str(getattr(self._settings, "app_host", "") or ""),
            ),
            interview_tool.build_note_tool(
                self._conn, turn, found=notes.get("talk"), second_reader=second_reader,
                secrets=secrets),
        ]

    async def closing_blocks(self, notes: Mapping[str, Any]) -> list[dict[str, Any]]:
        """The turn was answered: what it told is no news next time. Then its links."""
        if "told" in notes:
            # Added to: a turn that started before the last one ended knows less
            owner = notes["owner"]
            self._told[owner] = self._told.get(owner, frozenset()) | notes["told"]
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


class ValidationRuntime(RunnerRuntime):
    """The runner's runtime, which also lets the agent find the app that holds the runner."""

    def attach(self, main_app: Any, path_a_app: Any | None) -> None:
        super().attach(main_app, path_a_app)
        _apps[self._core.context.pool] = main_app

    async def stop(self) -> None:
        _apps.pop(self._core.context.pool, None)
        await super().stop()


def _agent(ctx: ComponentContext) -> ValidationAgent:
    return ValidationAgent(
        conn=ctx.pool, settings=ctx.settings, runner=lambda: _runner_of(ctx.pool),
        workspace_host=str(ctx.workspace_host), broker=ctx.broker,
    )


PART = Part(name="validation", agent=_agent, runtime=ValidationRuntime)
