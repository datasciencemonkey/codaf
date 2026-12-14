"""Concurrency-safe transactional Idempotency-Key reservation & replay (#61)."""

from __future__ import annotations

import hmac
import json
from typing import Any

import psycopg
from fastapi import HTTPException, Request


def extract_idempotency_key(request: Request) -> str | None:
    """Return validated Idempotency-Key header value or None if absent."""
    raw = (request.headers.get("idempotency-key") or "").strip()
    if not raw:
        return None
    if len(raw) > 256:
        raise HTTPException(status_code=400, detail="Idempotency-Key exceeds 256 characters")
    return raw


def request_body_sha256(request: Request) -> str:
    """Return SHA-256 hex digest recorded by TrustBoundaryMiddleware (or empty-body hash)."""
    stored = str(request.scope.get("state", {}).get("raw_body_sha256") or "")
    if stored:
        return stored
    return "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"


async def reserve_or_replay_idempotency(
    conn: psycopg.AsyncConnection,
    *,
    key: str,
    owner_user: str,
    method: str,
    path: str,
    body_sha256: str,
) -> tuple[bool, dict[str, Any] | None]:
    """Atomically reserve an Idempotency-Key INSIDE an active DB transaction.

    Returns:
      (True, None)        — caller won the reservation lock; execute side effect then call
                            `finalize_idempotency(...)` before committing the transaction.
      (False, cached_obj) — another transaction already reserved/committed this exact request;
                            return `cached_obj` immediately without re-executing side effects.
    Raises HTTPException(422) if the key was used with a different owner, method, path, or body.
    """
    ins = await conn.execute(
        """
        INSERT INTO codaf.idempotency_keys
          (idempotency_key, owner_user, method, path, body_sha256, status_code, response_json)
        VALUES (%s, %s, %s, %s, %s, 0, '{}'::jsonb)
        ON CONFLICT (idempotency_key) DO NOTHING
        RETURNING idempotency_key
        """,
        (key, owner_user, method.upper(), path, body_sha256),
    )
    if await ins.fetchone() is not None:
        return True, None

    # Another transaction holds or committed this key; FOR SHARE waits cleanly for it to commit
    cur = await conn.execute(
        """
        SELECT owner_user, method, path, body_sha256, response_json
        FROM codaf.idempotency_keys
        WHERE idempotency_key = %s
        FOR SHARE
        """,
        (key,),
    )
    row = await cur.fetchone()
    if row is None:
        # Winner rolled back -> retry reservation once
        ins2 = await conn.execute(
            """
            INSERT INTO codaf.idempotency_keys
              (idempotency_key, owner_user, method, path, body_sha256, status_code, response_json)
            VALUES (%s, %s, %s, %s, %s, 0, '{}'::jsonb)
            ON CONFLICT (idempotency_key) DO NOTHING
            RETURNING idempotency_key
            """,
            (key, owner_user, method.upper(), path, body_sha256),
        )
        if await ins2.fetchone() is not None:
            return True, None
        cur = await conn.execute(
            """
            SELECT owner_user, method, path, body_sha256, response_json
            FROM codaf.idempotency_keys
            WHERE idempotency_key = %s
            FOR SHARE
            """,
            (key,),
        )
        row = await cur.fetchone()
        if row is None:
            raise HTTPException(status_code=409, detail="Concurrent idempotency conflict; retry")

    stored_owner, stored_method, stored_path, stored_sha, stored_resp = (
        str(row[0]),
        str(row[1]),
        str(row[2]),
        str(row[3]),
        row[4],
    )
    if (
        not hmac.compare_digest(stored_owner, owner_user)
        or stored_method != method.upper()
        or stored_path != path
        or not hmac.compare_digest(stored_sha, body_sha256)
    ):
        raise HTTPException(
            status_code=422,
            detail="Idempotency-Key reused with mismatched request parameters or body",
        )
    return False, dict(stored_resp or {})


async def finalize_idempotency(
    conn: psycopg.AsyncConnection,
    *,
    key: str,
    status_code: int,
    response_json: dict[str, Any],
) -> None:
    """Update the reserved idempotency row with the final response inside the same transaction."""
    await conn.execute(
        """
        UPDATE codaf.idempotency_keys
        SET status_code = %s, response_json = %s::jsonb
        WHERE idempotency_key = %s
        """,
        (status_code, json.dumps(response_json, default=str), key),
    )


# Backward-compatible aliases
async def lookup_idempotency(
    conn: psycopg.AsyncConnection,
    *,
    key: str,
    owner_user: str,
    method: str,
    path: str,
    body_sha256: str,
) -> dict[str, Any] | None:
    cur = await conn.execute(
        """
        SELECT owner_user, method, path, body_sha256, response_json
        FROM codaf.idempotency_keys
        WHERE idempotency_key = %s
        """,
        (key,),
    )
    row = await cur.fetchone()
    if row is None:
        return None
    stored_owner, stored_method, stored_path, stored_sha, stored_resp = (
        str(row[0]),
        str(row[1]),
        str(row[2]),
        str(row[3]),
        row[4],
    )
    if (
        not hmac.compare_digest(stored_owner, owner_user)
        or stored_method != method.upper()
        or stored_path != path
        or not hmac.compare_digest(stored_sha, body_sha256)
    ):
        raise HTTPException(
            status_code=422,
            detail="Idempotency-Key reused with mismatched request parameters or body",
        )
    return dict(stored_resp or {})


async def store_idempotency(
    conn: psycopg.AsyncConnection,
    *,
    key: str,
    owner_user: str,
    method: str,
    path: str,
    body_sha256: str,
    status_code: int,
    response_json: dict[str, Any],
) -> None:
    await conn.execute(
        """
        INSERT INTO codaf.idempotency_keys
          (idempotency_key, owner_user, method, path, body_sha256, status_code, response_json)
        VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb)
        ON CONFLICT (idempotency_key) DO NOTHING
        """,
        (
            key,
            owner_user,
            method.upper(),
            path,
            body_sha256,
            status_code,
            json.dumps(response_json, default=str),
        ),
    )
