"""TDD (#220, part B): the conversation and the live streams speak the Floorplan contract.

Items 3 and 4 (conversation memory reset, the conversation read's index), 10, 11 and 14 (turn
frames, approval and run ids on turns, no prompt as the card title), 16, 17 and 19 (the
contract run stream) and 18 (merged and closed PRs). Real app, real pgserver Postgres.
"""

from __future__ import annotations

import psycopg

from codaf.db.migrations import VERSIONED_MIGRATIONS

# --- Migration 184 ---------------------------------------------------------------------------


async def test_migration_184_indexes_the_owners_conversation_read(
    db_conn: psycopg.AsyncConnection,
) -> None:
    # Block 181-189 is build-plan issue 8's (the main agent); numbering: test_migration_blocks_137
    assert (184, "floor_turn_links_and_pr_state") in {(v, n) for v, n, _ in VERSIONED_MIGRATIONS}
    cur = await db_conn.execute(
        "SELECT indexdef FROM pg_indexes WHERE schemaname = 'codaf' "
        "AND indexname = 'idx_codaf_a2ui_surfaces_owner_turns'"
    )
    [(definition,)] = await cur.fetchall()
    # GET /api/conversation reads (first time, newest seq) per surface from the index alone
    assert definition.split(" USING btree ")[1] == (
        "(launched_by, surface_id, envelope_seq) INCLUDE (created_at) "
        "WHERE (conversation_id IS NOT NULL)"
    )
