"""Shared pytest fixtures including session-scoped real embedded Postgres (pgserver==0.1.4)."""

from __future__ import annotations

import shutil
import tempfile
from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import pgserver
import psycopg
import pytest
import pytest_asyncio


@pytest.fixture(scope="session")
def pg_dsn() -> Iterator[str]:
    """Start one real embedded PostgreSQL 16.2 server per test session via pgserver."""
    # Keep socket path short (< 107 bytes on Linux) by creating pgdata under /tmp
    data_dir = Path(tempfile.mkdtemp(prefix="codaf_pg_"))
    server = pgserver.get_server(str(data_dir), cleanup_mode="stop")
    try:
        uri = server.get_uri()
        yield uri
    finally:
        server.cleanup()
        shutil.rmtree(data_dir, ignore_errors=True)


@pytest_asyncio.fixture
async def db_conn(pg_dsn: str) -> AsyncIterator[psycopg.AsyncConnection]:
    """Yield an async psycopg connection with a fresh, migrated codaf schema per test."""
    from codaf.db.migrations import run_migrations

    async with await psycopg.AsyncConnection.connect(pg_dsn, autocommit=True) as conn:
        await conn.execute("DROP SCHEMA IF EXISTS codaf CASCADE")
        await run_migrations(conn)
        yield conn
