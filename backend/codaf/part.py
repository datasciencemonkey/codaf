"""What each app adds to the shared core (#394).

There are two parts, named in ``codaf.editions`` and nowhere else: this is not a plugin system.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from codaf.interfaces.components import ComponentContext, ComponentRegistry
from codaf.interfaces.main_agent import MainAgentTurn

if TYPE_CHECKING:
    from codaf.api.views import DatabricksBackground, SandboxSettingsView, WorkerView


@dataclass(frozen=True, slots=True)
class ToolWords:
    """How one agent tool is shown, to the model and to the owner."""

    place: int  # the model gets the tools of core and every part in this order
    progress: str  # the badge on the reply's card while it runs
    activity: str  # the same in the Floor's words (the contract's `turn` frame, #220)


class AgentPart:
    """What a part adds to the main agent. The defaults add nothing."""

    # The agent's whole instructions. With both parts loaded, the last part that has any wins.
    system_prompt: str | None = None
    tools: Mapping[str, ToolWords] = {}

    def build_tools(
        self, turn: MainAgentTurn, *, secrets: tuple[str, ...], notes: dict[str, Any]
    ) -> list[Any]:
        """This part's tools for one turn, exactly those in ``tools``. ``secrets`` must be redacted
        from every result. ``notes`` is the turn's own: ``closing_blocks`` reads it back."""
        return []

    def route(self, prompt: str, *, token: str) -> Awaitable[str] | None:
        """One line for the turn's instructions on how to read ``prompt``, or None at once when
        there is nothing to ask. The awaitable never raises; an empty line adds nothing."""
        return None

    async def turn_context(self, turn: MainAgentTurn, *, notes: dict[str, Any]) -> str:
        """What the model must know before it reads this message, read once a turn; empty: nothing.
        It is sent as untrusted data and never stored. Core stops waiting after a few seconds and
        then tells the model that the state is unknown. Set ``notes["quiet_if_unread"]`` before
        reading when that would only disturb a turn about something else."""
        return ""

    async def closing_blocks(self, notes: Mapping[str, Any]) -> list[dict[str, Any]]:
        """Server-built blocks for the end of the turn's final card."""
        return []


@dataclass(frozen=True, slots=True)
class CoreServices:
    """What core has ready when a part's turn comes."""

    context: ComponentContext  # settings, pool, broker, Genie, A2UI and the rest
    components: ComponentRegistry
    lease_dsn: Any  # for ``PostgresLeaderLease``: a lease holds its own connection
    bearer: Any  # the ``OboTokenCache``: the owner's newest token, in memory only
    github_client_id: str = ""
    enable_omnigent_host: bool = False
    llm_transport: Any = None  # a test seam


class PartRuntime:
    """What a part runs, in the order it is called. The defaults run nothing.

    ``build``, then the main agent is built, ``start``, ``attach``, and ``run`` beside the web
    server. At the end ``run`` is told to stop with the server, inside its 10 s; the main agent
    closes; then ``stop``. A boot that fails after ``build`` was called still calls ``stop``, so
    ``stop`` must work from any step. Parts stop in reverse order.
    """

    # The name of the task that ``run`` is; None: this part has nothing to run
    task_name: str | None = None

    def build(self) -> ComponentContext | None:
        """Construct, without starting anything. A returned context goes to the agent parts."""
        return None

    async def start(self) -> None:
        """Start what must be up before the first request."""

    def attach(self, main_app: Any, path_a_app: Any | None) -> None:
        """Put what the part's routes read on ``app.state``."""

    async def run(self, stop: asyncio.Event) -> None:
        """Work until ``stop`` is set, then end within 8 s. A crash is logged and run again."""

    async def stop(self) -> None:
        """Close everything ``build`` and ``start`` opened."""


class Readouts:
    """What a part adds to core's own views, ``/api/agent`` and ``/api/connections``.

    The defaults are what an app without the part says: it has no such thing. With both parts
    loaded, the last one answers.
    """

    # Whether the owner can add, change and remove skills in this app
    can_change_skills: bool = False

    def sign_in(self, broker: Any) -> Any | None:
        """The stored sign-in behind ``broker``: ``workspace_host``, ``credential_provider`` and
        ``pending_flow()``. None: this app has no sign-in of its own."""
        return None

    async def background(self, sign_in: Any) -> DatabricksBackground:
        """How the sign-in that ``sign_in`` returned stands. Only called with one."""
        raise NotImplementedError

    async def worker(self, request: Any, conn: Any) -> WorkerView | None:
        return None

    async def sandboxes(self, request: Any, conn: Any, owner: str) -> SandboxSettingsView | None:
        return None


@dataclass(frozen=True, slots=True)
class Part:
    name: str
    agent: Callable[[ComponentContext], AgentPart]
    runtime: Callable[[CoreServices], PartRuntime] = lambda _core: PartRuntime()
    providers: tuple[str, ...] = ()  # modules that fill component slots (``register_components``)
    # Path A: the second app, served on its own 0600 socket (``codaf.server``)
    path_a_app: Callable[..., Any] | None = None
    readouts: Readouts = Readouts()
