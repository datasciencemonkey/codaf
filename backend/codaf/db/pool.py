"""AsyncConnectionPool borrowing helpers for per-request and per-operation DB isolation."""

from __future__ import annotations

import contextlib
from collections.abc import AsyncIterator
from typing import Any

import psycopg
from fastapi import HTTPException, Request
from psycopg_pool import AsyncConnectionPool

DbTarget = psycopg.AsyncConnection | AsyncConnectionPool


@contextlib.asynccontextmanager
async def acquire_connection(db: DbTarget) -> AsyncIterator[psycopg.AsyncConnection]:
    """Borrow an isolated connection from an AsyncConnectionPool, or yield a direct connection."""
    if isinstance(db, AsyncConnectionPool):
        async with db.connection() as conn:
            yield conn
    else:
        yield db


@contextlib.asynccontextmanager
async def request_db_connection(
    request: Request,
    *,
    required: bool = True,
) -> AsyncIterator[psycopg.AsyncConnection | None]:
    """Borrow a request-scoped DB connection from app.state.db_pool (fallback: db_conn)."""
    pool: Any = getattr(request.app.state, "db_pool", None)
    if isinstance(pool, AsyncConnectionPool):
        async with pool.connection() as conn:
            yield conn
        return

    conn: Any = getattr(request.app.state, "db_conn", None)
    if conn is not None:
        yield conn
        return

    if required:
        raise HTTPException(status_code=503, detail="Database connection not configured")
    yield None
