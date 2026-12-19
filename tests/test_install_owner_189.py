"""TDD (#189): runtime owner binding. The install is claimed once, by its creator, in the DB."""

from __future__ import annotations

import psycopg
import pytest

from codaf.db.migrations import VERSIONED_MIGRATIONS, migration_block_owner


async def test_install_owner_table_holds_at_most_one_normalised_row(
    db_conn: psycopg.AsyncConnection,
) -> None:
    assert {v: name for v, name, _ in VERSIONED_MIGRATIONS}[131] == "install_owner"
    assert migration_block_owner(131) == 3  # build-plan issue 3 (#189)
    insert = (
        "INSERT INTO codaf.install_owner (id, proxy_user, user_name, creator) "
        "VALUES (%s, %s, %s, %s)"
    )
    with pytest.raises(psycopg.errors.CheckViolation):
        await db_conn.execute(insert, (2, "1@2", "a@b.com", "a@b.com"))
    # Stored identities are already trimmed and lowercased, so a comparison can never be fooled
    # by case or padding.
    for proxy, user in ((" 1@2", "a@b.com"), ("1@2", "A@b.com"), ("", "a@b.com"), ("1@2", "")):
        with pytest.raises(psycopg.errors.CheckViolation):
            await db_conn.execute(insert, (1, proxy, user, "a@b.com"))
    await db_conn.execute(insert, (1, "1@2", "a@b.com", "a@b.com"))
    with pytest.raises(psycopg.errors.UniqueViolation):
        await db_conn.execute(insert, (1, "3@2", "a@b.com", "a@b.com"))
