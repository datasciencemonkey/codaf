"""Anti-injection PreferenceStore: owner_browser-only, quarantined->active, 800-token cap."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

import psycopg

MAX_PREFERENCE_CHARS = 200
DEFAULT_MAX_PROMPT_TOKENS = 800


class PreferenceError(ValueError):
    """Raised when a preference violates anti-injection, scope, or length invariants."""


def estimate_tokens(text: str) -> int:
    """Deterministic offline token estimate (~4 chars/token; zero runtime network downloads)."""
    if not text:
        return 0
    return max(1, (len(text) + 3) // 4)


def _row_to_dict(row: tuple[Any, ...]) -> dict[str, Any]:
    return {
        "pref_id": row[0],
        "team_id": row[1],
        "owner": row[2],
        "scope": row[3],
        "factory_id": row[4],
        "pref_key": row[5],
        "value_text": row[6],
        "raw_signal": row[7],
        "status": row[8],
        "source_type": row[9],
        "source_ref": row[10],
        "created_by": row[11],
        "expires_at": row[12],
    }


_SELECT_COLS = (
    "pref_id, team_id, owner, scope, factory_id, pref_key, value_text, "
    "raw_signal, status, source_type, source_ref, created_by, expires_at"
)


class PreferenceStore:
    """Postgres-backed anti-injection preference store over codaf.preferences."""

    def __init__(self, conn: psycopg.AsyncConnection) -> None:
        self._conn = conn

    @staticmethod
    def _require_owner_browser(principal: str) -> None:
        if principal != "owner_browser":
            raise PreferenceError(
                "Preferences may only be created, activated, or promoted by owner_browser"
            )

    async def suggest_quarantined(
        self,
        *,
        principal: str,
        team_id: str,
        owner: str,
        factory_id: str,
        pref_key: str,
        value_text: str,
        raw_signal: str,
        source_type: str,
        source_ref: str | None = None,
        expires_at: datetime | None = None,
    ) -> dict[str, Any]:
        self._require_owner_browser(principal)
        if not factory_id.strip():
            raise PreferenceError("Quarantined preference suggestions require a factory_id")
        if not pref_key.strip():
            raise PreferenceError("pref_key must be non-empty")
        cleaned = value_text.strip()
        if not cleaned or len(cleaned) > MAX_PREFERENCE_CHARS:
            msg = f"value_text must be 1..{MAX_PREFERENCE_CHARS} characters"
            raise PreferenceError(msg)

        pref_id = f"pref_{uuid.uuid4().hex[:16]}"
        cur = await self._conn.execute(
            f"""
            INSERT INTO codaf.preferences
              (pref_id, team_id, owner, scope, factory_id, pref_key, value_text,
               raw_signal, status, source_type, source_ref, created_by, expires_at)
            VALUES (%s, %s, %s, 'factory', %s, %s, %s, %s, 'quarantined', %s, %s, %s, %s)
            RETURNING {_SELECT_COLS}
            """,  # noqa: S608
            (
                pref_id,
                team_id,
                owner,
                factory_id,
                pref_key.strip(),
                cleaned,
                raw_signal,
                source_type,
                source_ref,
                owner,
                expires_at,
            ),
        )
        row = await cur.fetchone()
        assert row is not None
        return _row_to_dict(row)

    async def activate(
        self,
        *,
        pref_id: str,
        owner: str,
        principal: str,
    ) -> dict[str, Any]:
        """Atomically mark any colliding active row superseded and activate pref_id."""
        self._require_owner_browser(principal)
        async with self._conn.transaction():
            cur = await self._conn.execute(
                f"""
                SELECT {_SELECT_COLS}
                FROM codaf.preferences
                WHERE pref_id = %s AND owner = %s
                FOR UPDATE
                """,  # noqa: S608
                (pref_id, owner),
            )
            row = await cur.fetchone()
            if row is None:
                raise PreferenceError(f"Preference {pref_id!r} not found")
            target = _row_to_dict(row)

            await self._conn.execute(
                """
                UPDATE codaf.preferences
                SET status = 'superseded', updated_at = NOW()
                WHERE status = 'active'
                  AND scope = %s
                  AND factory_id IS NOT DISTINCT FROM %s
                  AND pref_key = %s
                  AND pref_id <> %s
                """,
                (target["scope"], target["factory_id"], target["pref_key"], pref_id),
            )

            cur2 = await self._conn.execute(
                f"""
                UPDATE codaf.preferences
                SET status = 'active', updated_at = NOW()
                WHERE pref_id = %s
                RETURNING {_SELECT_COLS}
                """,  # noqa: S608
                (pref_id,),
            )
            updated = await cur2.fetchone()
            assert updated is not None
            return _row_to_dict(updated)

    async def promote_to_global(
        self,
        *,
        pref_id: str,
        owner: str,
        principal: str,
    ) -> dict[str, Any]:
        """Atomically promote a factory preference to active global scope (owner_browser only)."""
        self._require_owner_browser(principal)
        async with self._conn.transaction():
            cur = await self._conn.execute(
                f"""
                SELECT {_SELECT_COLS}
                FROM codaf.preferences
                WHERE pref_id = %s AND owner = %s
                FOR UPDATE
                """,  # noqa: S608
                (pref_id, owner),
            )
            row = await cur.fetchone()
            if row is None:
                raise PreferenceError(f"Preference {pref_id!r} not found")
            target = _row_to_dict(row)

            await self._conn.execute(
                """
                UPDATE codaf.preferences
                SET status = 'superseded', updated_at = NOW()
                WHERE status = 'active'
                  AND scope = 'global'
                  AND factory_id IS NULL
                  AND pref_key = %s
                  AND pref_id <> %s
                """,
                (target["pref_key"], pref_id),
            )

            cur2 = await self._conn.execute(
                f"""
                UPDATE codaf.preferences
                SET scope = 'global', factory_id = NULL, status = 'active', updated_at = NOW()
                WHERE pref_id = %s
                RETURNING {_SELECT_COLS}
                """,  # noqa: S608
                (pref_id,),
            )
            updated = await cur2.fetchone()
            assert updated is not None
            return _row_to_dict(updated)

    async def list_preferences(
        self,
        *,
        owner: str,
        factory_id: str | None = None,
    ) -> list[dict[str, Any]]:
        if factory_id is None:
            cur = await self._conn.execute(
                f"""
                SELECT {_SELECT_COLS}
                FROM codaf.preferences
                WHERE owner = %s
                ORDER BY updated_at DESC
                """,  # noqa: S608
                (owner,),
            )
        else:
            cur = await self._conn.execute(
                f"""
                SELECT {_SELECT_COLS}
                FROM codaf.preferences
                WHERE owner = %s AND (scope = 'global' OR factory_id = %s)
                ORDER BY updated_at DESC
                """,  # noqa: S608
                (owner, factory_id),
            )
        return [_row_to_dict(r) for r in await cur.fetchall()]

    async def delete_preference(self, *, pref_id: str, owner: str, principal: str) -> bool:
        self._require_owner_browser(principal)
        cur = await self._conn.execute(
            "DELETE FROM codaf.preferences WHERE pref_id = %s AND owner = %s RETURNING pref_id",
            (pref_id, owner),
        )
        return (await cur.fetchone()) is not None

    async def format_prompt_context(
        self,
        *,
        owner: str,
        factory_id: str | None,
        max_tokens: int = DEFAULT_MAX_PROMPT_TOKENS,
    ) -> str:
        """Render active, unexpired preferences with factory > global precedence <= max_tokens."""
        cur = await self._conn.execute(
            """
            SELECT scope, pref_key, value_text, updated_at
            FROM codaf.preferences
            WHERE owner = %s
              AND status = 'active'
              AND (expires_at IS NULL OR expires_at > NOW())
              AND (scope = 'global' OR (%s::text IS NOT NULL AND factory_id = %s))
            ORDER BY
              CASE WHEN scope = 'factory' THEN 0 ELSE 1 END ASC,
              updated_at DESC
            """,
            (owner, factory_id, factory_id),
        )
        rows = await cur.fetchall()
        if not rows:
            return ""

        # Deduplicate by pref_key preserving factory > global precedence
        seen_keys: set[str] = set()
        factory_lines: list[str] = []
        global_lines: list[str] = []
        for scope, pref_key, value_text, _ in rows:
            if pref_key in seen_keys:
                continue
            seen_keys.add(pref_key)
            line = f"- [{scope}] {pref_key}: {value_text}"
            if scope == "factory":
                factory_lines.append(line)
            else:
                global_lines.append(line)

        header = "## User Preferences\n"
        chosen: list[str] = []
        for line in factory_lines + global_lines:
            candidate = header + "\n".join([*chosen, line])
            if estimate_tokens(candidate) <= max_tokens:
                chosen.append(line)
            else:
                break

        if not chosen:
            return ""
        return header + "\n".join(chosen)
