"""TDD (#137): PartyFact migration-numbering scheme (spec §18, `db/migrations.py` row).

Build-plan issue N owns versions ``100 + N*10 + 1 … 100 + N*10 + 9``. N is the §18 build-plan
number (issue 3 → 131…139), not the GitHub issue number.
"""

from __future__ import annotations

import pytest

from codaf.db.migrations import (
    LEGACY_MAX_VERSION,
    VERSIONED_MIGRATIONS,
    MigrationNumberingError,
    migration_block,
    migration_block_owner,
    validate_versioned_migrations,
)


def test_migration_block_matches_spec_example_issue_3() -> None:
    assert migration_block(3) == range(131, 140)
    assert list(migration_block(0)) == list(range(101, 110))
    assert migration_block(10) == range(201, 210)


def test_migration_block_rejects_negative_issue_number() -> None:
    with pytest.raises(ValueError):
        migration_block(-1)


def test_migration_block_owner_maps_versions_back_to_build_plan_issue() -> None:
    assert migration_block_owner(131) == 3
    assert migration_block_owner(139) == 3
    assert migration_block_owner(141) == 4
    assert migration_block_owner(5) is None  # legacy pre-PartyFact version
    assert migration_block_owner(130) is None  # +0 slot is never assigned
    assert migration_block_owner(100) is None


def test_current_versioned_migrations_follow_the_scheme() -> None:
    assert LEGACY_MAX_VERSION == 5
    assert [v for v, _, _ in VERSIONED_MIGRATIONS][:5] == [1, 2, 3, 4, 5]
    validate_versioned_migrations(VERSIONED_MIGRATIONS)


def _mig(*versions: int) -> tuple[tuple[int, str, tuple[str, ...]], ...]:
    return tuple((v, f"m{v}", ("SELECT 1",)) for v in versions)


def test_validator_accepts_appended_issue_blocks_in_order() -> None:
    validate_versioned_migrations(_mig(1, 2, 3, 4, 5, 131, 132, 141, 151, 169))


@pytest.mark.parametrize(
    "versions",
    [
        (1, 2, 3, 4, 5, 141, 131),  # not sorted
        (1, 2, 3, 4, 5, 131, 131),  # duplicate
        (1, 2, 3, 4, 5, 6),  # new legacy-range version: legacy range is frozen
        (1, 2, 3, 4, 5, 100),  # outside every block
        (1, 2, 3, 4, 5, 130),  # +0 slot is never assigned
        (1, 2, 3, 4, 5, 140),  # +0 slot of issue 4
        (0,),  # non-positive
    ],
)
def test_validator_rejects_out_of_scheme_versions(versions: tuple[int, ...]) -> None:
    with pytest.raises(MigrationNumberingError):
        validate_versioned_migrations(_mig(*versions))


async def test_run_migrations_refuses_an_out_of_scheme_tuple(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import codaf.db.migrations as migrations

    monkeypatch.setattr(migrations, "VERSIONED_MIGRATIONS", _mig(1, 2, 3, 4, 5, 6))

    class _NoConn:
        async def execute(self, *_a: object, **_k: object) -> None:
            raise AssertionError("must fail before touching the database")

    with pytest.raises(MigrationNumberingError):
        await migrations.run_migrations(_NoConn())  # type: ignore[arg-type]
