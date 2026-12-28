"""Lakebase stores for the embedded Agent Bricks main agent (#182, PartyFact spec §5).

The one written exception to AGENTS.md invariant 6: the Agent Bricks runtime and memory tables live
in their own ``agentbricks`` schema, never in ``codaf``, and PartyFact code never writes them
directly. Both stores use the app's own Lakebase connection, so the app service principal owns
them (the managed Agent Bricks Memory/Session Store APIs need the ``agent-kit`` scope, which an
app cannot request).

* **Runtime Store** (``agentbricks.invocations``, ``agentbricks.invocation_events``): the library's
  ``LakebaseDurableRuntimeStore`` (idempotent invocation ids, ordered event replay, heartbeats,
  crash recovery), kept quiet while no turn is unfinished (``QuietRuntimeStore``). Its
  ``lakebase=`` seam takes any object with an ``AsyncEngine`` ``engine`` and an async
  ``create_schema()``, which is how it is pointed at an existing Lakebase connection.
* **Session memory** (``agentbricks.agent_sessions``, ``agentbricks.agent_messages``): the OpenAI
  Agents SDK ``SQLAlchemySession`` (the conversation transcript), one per conversation (#206,
  #303). Its tables are unqualified, so the session engine maps the default schema to
  ``agentbricks``.

Owner-approved long-term memory stays the anti-injection ``PreferenceStore`` (invariant 7): the
library's model-writable ``remember``/``forget`` memory tools are deliberately not used. The rolling
conversation summary (#206, ``codaf.memory.conversation``) is the one model-written memory, kept
untrusted and out of the agent's reach.
"""

from __future__ import annotations

import asyncio
import hashlib
import inspect
from collections.abc import Awaitable, Callable
from typing import Any

import psycopg
from agents.extensions.memory.sqlalchemy_session import SQLAlchemySession
from databricks_agentkit.runtime.durability.lakebase_runtime_store import (
    LakebaseDurableRuntimeStore,
)
from databricks_agentkit.runtime.types import Invocation
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from codaf.memory.conversation import owner_conversation_id

AGENTBRICKS_SCHEMA = "agentbricks"
SESSIONS_TABLE = "agent_sessions"
MESSAGES_TABLE = "agent_messages"
# Lakebase OAuth passwords last 1 h; recycle well before so a reconnect fetches a fresh one.
_POOL_RECYCLE_SECONDS = 14 * 60

ConninfoSource = str | Callable[[], str | Awaitable[str]]


def build_engine(conninfo: ConninfoSource, *, pool_size: int = 3) -> AsyncEngine:
    """An async SQLAlchemy engine over the app's own Lakebase conninfo (string or factory).

    A factory (``bootstrap_runtime``'s app-SP OAuth password refresher) is called for every new
    connection, exactly like the ``codaf`` psycopg pool, so no credential is ever cached here.
    """

    async def _connect() -> psycopg.AsyncConnection[Any]:
        info = conninfo() if callable(conninfo) else conninfo
        if inspect.isawaitable(info):
            info = await info
        return await psycopg.AsyncConnection.connect(str(info))

    return create_async_engine(
        "postgresql+psycopg://",
        async_creator=_connect,
        pool_size=pool_size,
        max_overflow=2,
        pool_pre_ping=True,
        pool_recycle=_POOL_RECYCLE_SECONDS,
    )


class AgentBricksLakebase:
    """The ``lakebase=`` seam of ``LakebaseDurableRuntimeStore`` over an existing engine."""

    def __init__(self, engine: AsyncEngine) -> None:
        self.engine = engine

    async def create_schema(self) -> None:
        async with self.engine.begin() as connection:
            await connection.execute(text(f"CREATE SCHEMA IF NOT EXISTS {AGENTBRICKS_SCHEMA}"))


class QuietRuntimeStore(LakebaseDurableRuntimeStore):
    """The Runtime Store, silent while no turn is waiting or running (#454).

    The runtime looks for queued and for stale turns every 3 seconds for as long as it is up, and
    ``DurableAgentServer`` has no setting for that. Here both looks wait, without a statement, once
    no turn in the database is unfinished. The start, a new turn, or reading an unfinished one ends
    the wait. So as long as a turn waits behind another, or was left by a crash and is not stale
    yet, the runtime looks for it as it always did.
    """

    def __init__(self, engine: AsyncEngine) -> None:
        super().__init__(schema=AGENTBRICKS_SCHEMA, lakebase=AgentBricksLakebase(engine))
        self._own_engine = engine
        self._look = asyncio.Event()
        self._look.set()  # an earlier process may have left a turn
        self._reasons = 0

    def _wake(self) -> None:
        self._reasons += 1
        self._look.set()

    async def accept(self, *args: Any, **given: Any) -> Invocation:
        """With whatever the runtime passes: an option that an update adds is not ours to refuse."""
        try:
            return await super().accept(*args, **given)
        finally:  # after its commit, so a look that began before it cannot be the last one
            self._wake()

    async def get(
        self, invocation_id: str | None = None, session_id: str | None = None
    ) -> Invocation | None:
        found = await super().get(invocation_id, session_id)
        if found is not None and not found.is_terminal:
            self._wake()  # another process may have left it after this one went quiet
        return found

    async def queued_invocation_ids(self) -> list[str]:
        await self._look.wait()
        reasons = self._reasons
        async with self._own_engine.connect() as connection:
            unfinished = await connection.scalar(
                text(
                    f"SELECT EXISTS (SELECT 1 FROM {AGENTBRICKS_SCHEMA}.invocations"  # noqa: S608
                    # Not finished, whatever it is called: a status that an update adds keeps the
                    # looks going, where a list of the known ones would leave its turn behind
                    " WHERE status NOT IN ('COMPLETED', 'FAILED'))"
                )
            )
        if unfinished:
            return await super().queued_invocation_ids()
        if reasons == self._reasons:  # or a turn came while this looked
            self._look.clear()
        return []

    async def stale_invocation_ids(self, stale_seconds: float) -> list[str]:
        await self._look.wait()
        return await super().stale_invocation_ids(stale_seconds)


def build_runtime_store(engine: AsyncEngine) -> LakebaseDurableRuntimeStore:
    """The durable Runtime Store in ``agentbricks`` (tables created by ``initialize()``)."""
    return QuietRuntimeStore(engine)


def owner_session_id(owner: str) -> str:
    """The owner's one session key (#206: one conversation per owner). The length prefix keeps
    keys from colliding across owners. Pre-#206 sessions were keyed on (owner, thread) and are
    no longer read."""
    material = f"{len(owner)}:{owner}|".encode()
    return "pf_" + hashlib.sha256(material).hexdigest()


def conversation_session_id(owner: str, conversation_id: str) -> str:
    """One session per conversation (#303), the Agent Bricks session model: a session is one
    conversation thread, while long-term memory (PartyFact's preferences) is the owner's. The
    #206 conversation keeps its owner-keyed session, so its transcript carries on; one started
    with New conversation gets its own, so the agent starts fresh. Keyed on the owner as well,
    so a conversation id alone never names another owner's session."""
    if conversation_id == owner_conversation_id(owner):
        return owner_session_id(owner)
    material = f"{len(owner)}:{owner}|{conversation_id}".encode()
    return "pf_" + hashlib.sha256(material).hexdigest()


def conversation_session(
    engine: AsyncEngine, *, owner: str, conversation_id: str
) -> SQLAlchemySession:
    """One conversation's transcript (OpenAI Agents SDK ``Session``) in ``agentbricks``.

    The schema must already exist (``build_runtime_store(...).initialize()`` creates it).
    """
    return SQLAlchemySession(
        conversation_session_id(owner, conversation_id),
        engine=engine.execution_options(schema_translate_map={None: AGENTBRICKS_SCHEMA}),
        create_tables=True,
        sessions_table=SESSIONS_TABLE,
        messages_table=MESSAGES_TABLE,
    )
