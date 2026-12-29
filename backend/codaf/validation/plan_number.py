"""The number of the recording plan (#568). The plan itself is worked out on every read.

Each changed answer or partner type makes a new plan. All that one transaction changes is one new
number, so a confirmation of 26 answers is one plan. New evidence makes none.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import psycopg
from psycopg.types.json import Jsonb


async def answers_changed(
    conn: psycopg.AsyncConnection, validation: Mapping[str, Any], what: str, before: object,
    after: object,
) -> None:
    """Call it in the open transaction of the change, with the validation locked, and only if the
    value is another one. ``what``: a fact id, or "type". Answers that a new type does not ask for
    go with the old one, and are not named."""
    await conn.execute(
        "INSERT INTO codaf.validation_interviews AS i (validation_id, team_id, launched_by,"
        " factory_id, plan_number, plan_made_at, plan_changes, plan_tx)"
        " VALUES (%s, %s, %s, %s, 1, NOW(), %s, pg_current_xact_id()::text)"
        " ON CONFLICT (validation_id) DO UPDATE SET"
        " plan_number = COALESCE(i.plan_number, 0)"
        " + CASE WHEN i.plan_tx = EXCLUDED.plan_tx THEN 0 ELSE 1 END,"
        " plan_changes = CASE WHEN i.plan_tx = EXCLUDED.plan_tx"
        " THEN i.plan_changes ELSE '[]' END || EXCLUDED.plan_changes,"
        " plan_made_at = EXCLUDED.plan_made_at, plan_tx = EXCLUDED.plan_tx,"
        # The card that was accepted is no longer what is stored
        " confirmed_digest = NULL",
        (validation["validation_id"], validation["team_id"], validation["launched_by"],
         validation["factory_id"], Jsonb([{"what": what, "before": before, "after": after}])),
    )


async def first_plan(conn: psycopg.AsyncConnection, validation_id: str) -> None:
    """The partner asked for a plan, and none of their answers changed since there are numbers."""
    await conn.execute(
        "UPDATE codaf.validation_interviews SET plan_number = 1, plan_made_at = NOW()"
        " WHERE validation_id = %s AND plan_number IS NULL", (validation_id,))
