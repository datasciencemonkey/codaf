"""Lakebase stores for the embedded Agent Bricks main agent (#182, PartyFact spec §5).

The one written exception to AGENTS.md invariant 6: the Agent Bricks runtime and memory tables live
in their own ``agentbricks`` schema, never in ``codaf``, and PartyFact code never writes them
directly. Both stores use the app's own Lakebase connection, so the app service principal owns
them (the managed Agent Bricks Memory/Session Store APIs need the ``agent-kit`` scope, which an
app cannot request).

* **Runtime Store** (``agentbricks.invocations``, ``agentbricks.invocation_events``): the library's
  ``LakebaseDurableRuntimeStore`` (idempotent invocation ids, ordered event replay, heartbeats,
  crash recovery). Its ``lakebase=`` seam takes any object with an ``AsyncEngine`` ``engine`` and an
  async ``create_schema()``, which is how it is pointed at an existing Lakebase connection.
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

import hashlib
import inspect
from collections.abc import Awaitable, Callable
from typing import Any

import psycopg
from agents.extensions.memory.sqlalchemy_session import SQLAlchemySession
from databricks_agentkit.runtime.durability.lakebase_runtime_store import (
    LakebaseDurableRuntimeStore,
)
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


def build_runtime_store(engine: AsyncEngine) -> LakebaseDurableRuntimeStore:
    """The durable Runtime Store in ``agentbricks`` (tables created by ``initialize()``)."""
    return LakebaseDurableRuntimeStore(
        schema=AGENTBRICKS_SCHEMA, lakebase=AgentBricksLakebase(engine)
    )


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
