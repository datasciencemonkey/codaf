"""#182: the embedded Agent Bricks runtime + session store live only in the `agentbricks` schema.

Real pgserver Postgres (AGENTS.md invariant 6 and its one written exception).
"""

from __future__ import annotations

import psycopg
import pytest_asyncio
from agents import SQLiteSession  # noqa: F401  (imported to prove the SDK is installed)

from codaf.agentbricks.store import (
    AGENTBRICKS_SCHEMA,
    build_engine,
    build_runtime_store,
    conversation_session,
)


@pytest_asyncio.fixture
async def engine(pg_dsn: str):
    async with await psycopg.AsyncConnection.connect(pg_dsn, autocommit=True) as conn:
        await conn.execute(f"DROP SCHEMA IF EXISTS {AGENTBRICKS_SCHEMA} CASCADE")
        await conn.execute("DROP SCHEMA IF EXISTS databricks_agentkit_runtime CASCADE")
    eng = build_engine(pg_dsn)
    try:
        yield eng
    finally:
        await eng.dispose()


async def _tables(pg_dsn: str) -> set[tuple[str, str]]:
    async with await psycopg.AsyncConnection.connect(pg_dsn, autocommit=True) as conn:
        cur = await conn.execute(
            "SELECT table_schema, table_name FROM information_schema.tables "
            "WHERE table_schema NOT IN ('pg_catalog', 'information_schema', 'codaf')"
        )
        return {(str(r[0]), str(r[1])) for r in await cur.fetchall()}


async def test_runtime_and_session_tables_live_only_in_the_agentbricks_schema(
    engine, pg_dsn: str
) -> None:
    store = build_runtime_store(engine)
    await store.initialize()
    session = conversation_session(engine, owner="owner-42", conversation_id="conv_a")
    await session.add_items([{"role": "user", "content": "hi"}])

    assert await _tables(pg_dsn) == {
        (AGENTBRICKS_SCHEMA, "invocations"),
        (AGENTBRICKS_SCHEMA, "invocation_events"),
        (AGENTBRICKS_SCHEMA, "agent_sessions"),
        (AGENTBRICKS_SCHEMA, "agent_messages"),
    }


async def test_sessions_are_keyed_by_owner_and_conversation(engine) -> None:
    """#303: one session per conversation, and a conversation id never names another owner's."""
    await build_runtime_store(engine).initialize()
    mine = conversation_session(engine, owner="owner-42", conversation_id="conv_a")
    await mine.add_items([{"role": "user", "content": "mine"}])

    for owner, conv in (("someone-else", "conv_a"), ("owner-42", "conv_b")):
        other = conversation_session(engine, owner=owner, conversation_id=conv)
        assert await other.get_items() == []
    again = conversation_session(engine, owner="owner-42", conversation_id="conv_a")
    assert [i["content"] for i in await again.get_items()] == ["mine"]
