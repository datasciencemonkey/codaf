"""TDD tests for PostgresLeaderLease, fenced_tx, and operational repos."""

from __future__ import annotations

import asyncio

import psycopg
import pytest

from codaf.db.leader import (
    OMNIGENT_ADVISORY_LOCK_KEY,
    WORKER_ADVISORY_LOCK_KEY,
    FencingLostError,
    LeaderAcquisitionError,
    PostgresLeaderLease,
    fenced_tx,
)
from codaf.db.repos import FactoryConfig, FactoryRepo, IntakeRepo, RunEventRepo


async def test_postgres_leader_lease_advisory_lock_exclusivity_and_epoch_fencing(
    pg_dsn: str,
    db_conn: psycopg.AsyncConnection,
) -> None:
    assert WORKER_ADVISORY_LOCK_KEY != OMNIGENT_ADVISORY_LOCK_KEY

    lease_a = PostgresLeaderLease(pg_dsn)
    lease_b = PostgresLeaderLease(pg_dsn)

    # Leader A acquires -> epoch 1
    epoch_a = await lease_a.acquire(WORKER_ADVISORY_LOCK_KEY, holder="worker-a")
    assert epoch_a == 1
    assert await lease_a.is_alive() is True

    # Leader B cannot acquire the same lock key while A holds it
    with pytest.raises(LeaderAcquisitionError):
        await lease_b.acquire(WORKER_ADVISORY_LOCK_KEY, holder="worker-b")

    # Separate lock key (Omnigent supervisor) CAN acquire concurrently!
    omni_lease = PostgresLeaderLease(pg_dsn)
    omni_epoch = await omni_lease.acquire(OMNIGENT_ADVISORY_LOCK_KEY, holder="omni-1")
    assert omni_epoch >= 1
    await omni_lease.release()

    # Create a run untouched by any leader yet
    runs = RunEventRepo(db_conn)
    await runs.create_run(
        run_id="run-1",
        team_id="t1",
        launched_by="u1",
        factory_id="f1",
        issue_number=1,
        target="sandbox",
        base_sha="abc123",
    )

    # Leader A releases -> Leader B acquires -> epoch increments
    await lease_a.release()
    assert await lease_a.is_alive() is False
    epoch_b = await lease_b.acquire(WORKER_ADVISORY_LOCK_KEY, holder="worker-b")
    assert epoch_b > epoch_a

    # Deposed Leader A is FENCED even on untouched row run-1!
    moved_stale = await runs.transition_run_fenced(
        run_id="run-1",
        expected_state="queued",
        new_state="dispatched",
        fencing_epoch=epoch_a,
    )
    assert moved_stale is False

    # Active Leader B succeeds!
    moved_live = await runs.transition_run_fenced(
        run_id="run-1",
        expected_state="queued",
        new_state="dispatched",
        fencing_epoch=epoch_b,
    )
    assert moved_live is True

    # fenced_tx rejects deposed epoch_a and allows live epoch_b
    async with await psycopg.AsyncConnection.connect(pg_dsn) as tx_conn:
        with pytest.raises(FencingLostError):
            async with fenced_tx(tx_conn, expected_epoch=epoch_a):
                pass
        async with fenced_tx(tx_conn, expected_epoch=epoch_b):
            await tx_conn.execute("SELECT 1")

    await lease_b.release()


async def test_factory_repo_validates_5_fields_and_versions_config(
    db_conn: psycopg.AsyncConnection,
) -> None:
    repo = FactoryRepo(db_conn)
    cfg = FactoryConfig(
        intent="Build CoDAF",
        repo="datasciencemonkey/codaf",
        default_branch="main",
        skills=["superpowers"],
    )
    assert cfg.mcp_services == ["system.ai.genie_one_mcp"]

    created = await repo.upsert_factory(
        factory_id="f1",
        team_id="t1",
        launched_by="u1",
        owner="u1",
        name="CoDAF",
        config=cfg,
    )
    assert created["config_version"] == 1

    updated = await repo.upsert_factory(
        factory_id="f1",
        team_id="t1",
        launched_by="u1",
        owner="u1",
        name="CoDAF",
        config=cfg.model_copy(update={"intent": "Build CoDAF v2"}),
    )
    assert updated["config_version"] == 2
    assert updated["config"]["intent"] == "Build CoDAF v2"


async def test_a_factory_repo_given_as_a_github_url_is_stored_as_owner_name(
    db_conn: psycopg.AsyncConnection,
) -> None:
    # #282 / #278 item 2: the views link only owner/name, and GitHub's REST paths need it
    url = "https://github.com/datasciencemonkey/partyfact-live-test.git/"
    created = await FactoryRepo(db_conn).upsert_factory(
        factory_id="f1", team_id="t1", launched_by="u1", owner="u1", name="Live",
        config=FactoryConfig(intent="Ship", repo=url),
    )
    assert created["config"]["repo"] == "datasciencemonkey/partyfact-live-test"
    # Anything the clone rules refuse is kept as written; the launch names it as unsupported
    assert FactoryConfig(intent="Ship", repo="gitlab.com/acme/x").repo == "gitlab.com/acme/x"


async def test_intake_skip_locked_prevents_double_claim(
    pg_dsn: str,
    db_conn: psycopg.AsyncConnection,
) -> None:
    repo = IntakeRepo(db_conn)
    await repo.enqueue(team_id="t1", launched_by="u1", factory_id="f1", source="chat", body="job 1")
    await repo.enqueue(team_id="t1", launched_by="u1", factory_id="f1", source="chat", body="job 2")

    async def worker_claim() -> int | None:
        async with await psycopg.AsyncConnection.connect(pg_dsn) as conn:
            r = IntakeRepo(conn)
            claimed = await r.claim_next()
            await conn.commit()
            return None if claimed is None else claimed["intake_id"]

    ids = await asyncio.gather(worker_claim(), worker_claim())
    assert len(set(ids)) == 2
    assert None not in ids
