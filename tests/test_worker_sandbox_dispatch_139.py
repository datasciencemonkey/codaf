"""TDD (#139): FactoryWorker drives the SDK dispatcher, records attempts, and reaps.

Real embedded Postgres (``db_conn``) + ``InMemorySandboxClient``: no live Sandboxes.

A missing prepare_worker takes the same failed-launch path as signed-out (below); the dispatcher
refusing it before any Sandbox exists is test_sandbox_dispatcher_139.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

import psycopg
import pytest
from tests.fake_sandbox import ExecCall, InMemorySandboxClient

from codaf.db.leader import WORKER_ADVISORY_LOCK_KEY, PostgresLeaderLease
from codaf.db.repos import FactoryConfig, FactoryRepo, RunEventRepo
from codaf.execution.sandbox import SandboxDispatcher
from codaf.interfaces.credentials import BrokerCredentialProvider
from codaf.interfaces.sandbox import ExecResult, SandboxSpec
from codaf.interfaces.worker import (
    AGENT_BINARIES,
    REQUIRED_PREFLIGHT_CHECKS,
    HardeningFailedError,
    PreflightCheck,
    PreparedWorker,
    WorkerAttempt,
)
from codaf.protocols import FakeCredentialBroker
from codaf.worker.loop import FactoryWorker

HOST = "https://ws-139.cloud.databricks.com"
OWNER = "owner@example.com"
BASE = "b" * 40


class _Folder:
    def __init__(self) -> None:
        self.files: dict[str, bytes] = {}

    async def read_file(self, path: str, *, max_bytes: int) -> bytes | None:
        return self.files.get(path)


class _Prepare:
    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.calls = 0

    async def __call__(self, client: Any, attempt: WorkerAttempt) -> PreparedWorker:
        self.calls += 1
        if self.fail:
            raise HardeningFailedError(attempt.attempt_id, (), "sudo still allowed")
        checks = tuple(PreflightCheck(n, True) for n in REQUIRED_PREFLIGHT_CHECKS)
        return PreparedWorker(attempt, checks, AGENT_BINARIES[attempt.harness])


def _agent(folder: _Folder, result: Any) -> Any:
    def handler(call: ExecCall) -> ExecResult | None:
        if "pf-launch" in call.argv:
            run_folder = call.argv[10]
            raw = result if isinstance(result, bytes) else json.dumps(result).encode()
            folder.files[f"{run_folder}/result.json"] = raw
            return ExecResult(exit_code=0, stdout="99\n", stderr="")
        if call.argv[:2] == ("kill", "-0"):
            done = any(k.endswith("/result.json") for k in folder.files)
            return ExecResult(exit_code=1 if done else 0, stdout="", stderr="")
        return None

    return handler


async def _no_sleep(_s: float) -> None:
    await asyncio.sleep(0)  # yield, so a polling task never starves the loop


class _Rig:
    def __init__(
        self,
        *,
        broker: FakeCredentialBroker | None = None,
        prepare: Any = "default",
        result: Any = None,
    ) -> None:
        self.broker = broker or FakeCredentialBroker(remaining_ttl_seconds=50_000)
        self.provider = BrokerCredentialProvider(self.broker)
        self.client = InMemorySandboxClient(credential_provider=self.provider)
        self.folder = _Folder()
        if result is not None:
            self.client.add_exec_handler(_agent(self.folder, result))
        self.prepare = _Prepare() if prepare == "default" else prepare
        self.dispatcher = SandboxDispatcher(
            client=self.client,
            credentials=self.provider,
            prepare_worker=self.prepare,
            run_folder_reader=self.folder,
            workspace_host=HOST,
            owner_workspace_user=OWNER,
            poll_interval_seconds=0,
            sleep=_no_sleep,
        )
        self.resolver_calls: list[str] = []

    def resolver(self, target_name: str, factory: dict[str, Any]) -> Any:
        self.resolver_calls.append(target_name)
        return self.dispatcher(target_name, factory)


async def _seed(db: psycopg.AsyncConnection, run_id: str = "run_s1", issue: int = 7) -> None:
    await FactoryRepo(db).upsert_factory(
        factory_id="f-sbx",
        team_id="t1",
        launched_by=OWNER,
        owner=OWNER,
        name="Sandbox factory",
        config=FactoryConfig(
            intent="validate",
            repo="acme/connector",
            execution_target="sandbox",
            wall_clock_limit_minutes=30,
        ),
    )
    await db.execute(
        """
        INSERT INTO codaf.tickets
          (factory_id, issue_number, team_id, launched_by, title, body_hash,
           paths, depends_on, est_usd, approved_by, approved_at,
           approved_body_hash, approved_paths, approved_depends_on, gate_state)
        VALUES ('f-sbx', %s, 't1', %s, 'Do it', 'h', ARRAY['**'], '{}', 1.0, %s, NOW(),
                'h', ARRAY['**'], '{}', 'approved')
        ON CONFLICT DO NOTHING
        """,
        (issue, OWNER, OWNER),
    )
    await RunEventRepo(db).create_run(
        run_id=run_id,
        team_id="t1",
        launched_by=OWNER,
        factory_id="f-sbx",
        issue_number=issue,
        target="sandbox",
        base_sha=BASE,
    )


async def _worker(
    pg_dsn: str, db: psycopg.AsyncConnection, rig: _Rig, tmp_path: Any
) -> FactoryWorker:
    worker = FactoryWorker(
        conn=db,
        lease=PostgresLeaderLease(pg_dsn),
        broker=rig.broker,
        runs_root=tmp_path / "runs",
        target_resolver=rig.resolver,
    )
    await worker.start_leader(WORKER_ADVISORY_LOCK_KEY)
    return worker


async def _run(db: psycopg.AsyncConnection, run_id: str = "run_s1") -> tuple[Any, ...]:
    cur = await db.execute(
        "SELECT state, summary, sandbox_id, sandbox_name FROM codaf.runs WHERE run_id = %s",
        (run_id,),
    )
    row = await cur.fetchone()
    assert row is not None
    return tuple(row)


async def _attempts(db: psycopg.AsyncConnection) -> list[dict[str, Any]]:
    cur = await db.execute(
        """
        SELECT sandbox_id, sandbox_name, run_id, attempt_id, team_id, launched_by, factory_id,
               created_with, state, failure_reason, created_at, prepared_at, launched_at,
               result_at, ended_at, deleted_at
        FROM codaf.sandbox_attempts ORDER BY created_at
        """
    )
    assert cur.description is not None
    names = [d.name for d in cur.description]
    return [dict(zip(names, r, strict=True)) for r in await cur.fetchall()]


async def _settle(worker: FactoryWorker) -> None:
    tasks = {a.task for a in worker._active.values()}
    if tasks:
        await asyncio.wait(tasks, timeout=5)


async def test_sandbox_run_dispatches_records_and_finishes(
    pg_dsn: str, db_conn: psycopg.AsyncConnection, tmp_path: Any
) -> None:
    await _seed(db_conn)
    rig = _Rig(result={"status": "failed", "exit_code": 1})
    worker = await _worker(pg_dsn, db_conn, rig, tmp_path)
    try:
        t1 = await worker.tick()
        assert t1["dispatched_runs"] == ["run_s1"]
        assert rig.resolver_calls == ["sandbox"]  # the factory's execution_target
        state, _, sandbox_id, sandbox_name = await _run(db_conn)
        assert state == "running" and sandbox_name == "pf-run-run_s1"
        [row] = await _attempts(db_conn)
        assert row["sandbox_id"] == sandbox_id and row["run_id"] == "run_s1"
        assert (row["team_id"], row["launched_by"], row["factory_id"]) == ("t1", OWNER, "f-sbx")
        assert row["created_with"] == "secure_code" and row["deleted_at"] is None

        await _settle(worker)
        t2 = await worker.tick()
        assert t2["reconciled_runs"] == [{"run_id": "run_s1", "state": "needs_human"}]
        state, summary, _, _ = await _run(db_conn)
        assert state == "needs_human" and "status=failed" in summary
        assert rig.client.list_all() == []  # deleted
        [row] = await _attempts(db_conn)
        assert row["state"] == "result_ready"
        assert row["prepared_at"] and row["launched_at"] and row["result_at"]
        assert row["ended_at"] and row["deleted_at"]
        assert rig.prepare.calls == 1
    finally:
        await worker.stop()


async def test_signed_out_launch_fails_cleanly_with_the_sign_in_reason(
    pg_dsn: str, db_conn: psycopg.AsyncConnection, tmp_path: Any
) -> None:
    await _seed(db_conn)
    broker = FakeCredentialBroker(state="UNAUTHENTICATED", remaining_ttl_seconds=50_000)
    rig = _Rig(broker=broker, result={"status": "ok"})
    worker = await _worker(pg_dsn, db_conn, rig, tmp_path)
    try:
        t1 = await worker.tick()
        assert t1["status"] == "ok" and t1["dispatched_runs"] == []
        state, summary, sandbox_id, _ = await _run(db_conn)
        assert state == "failed"
        assert "Sign in with secure code" in summary
        assert sandbox_id is None
        assert rig.client.list_all() == [] and await _attempts(db_conn) == []
    finally:
        await worker.stop()


async def test_the_worker_keeps_why_the_gate_holds_a_queued_run_until_it_starts(
    pg_dsn: str, db_conn: psycopg.AsyncConnection, tmp_path: Any
) -> None:
    # #302: run 06 sat "Queued · 1st in line" while Gate #6 held it, with nothing saying why
    await _seed(db_conn)
    rig = _Rig(result={"status": "failed", "exit_code": 1})
    worker = await _worker(pg_dsn, db_conn, rig, tmp_path)
    worker.broker = FakeCredentialBroker(remaining_ttl_seconds=600)  # under the 30-minute limit
    try:
        assert (await worker.tick())["dispatched_runs"] == []
        assert worker.holds()["run_s1"].check == "auth_runway"

        worker.broker = rig.broker  # signed in again
        assert (await worker.tick())["dispatched_runs"] == ["run_s1"]
        assert worker.holds() == {}
    finally:
        await worker.stop()


async def test_hardening_failure_fails_the_run_and_deletes_the_sandbox(
    pg_dsn: str, db_conn: psycopg.AsyncConnection, tmp_path: Any
) -> None:
    await _seed(db_conn)
    rig = _Rig(prepare=_Prepare(fail=True), result={"status": "ok"})
    worker = await _worker(pg_dsn, db_conn, rig, tmp_path)
    try:
        await worker.tick()
        await _settle(worker)
        await worker.tick()
        state, summary, _, _ = await _run(db_conn)
        assert state == "failed" and summary.startswith("hardening_failed")
        assert rig.client.list_all() == []
        [row] = await _attempts(db_conn)
        assert row["state"] == "hardening_failed" and row["failure_reason"] == "hardening_failed"
        assert row["deleted_at"] is not None and row["launched_at"] is None
    finally:
        await worker.stop()


@pytest.mark.parametrize("hostile", [b"[1, 2]", b"not json", b'"str"'])
async def test_hostile_result_json_goes_to_needs_human(
    pg_dsn: str, db_conn: psycopg.AsyncConnection, tmp_path: Any, hostile: bytes
) -> None:
    await _seed(db_conn)
    rig = _Rig(result=hostile)
    worker = await _worker(pg_dsn, db_conn, rig, tmp_path)
    try:
        await worker.tick()
        await _settle(worker)
        t2 = await worker.tick()
        assert t2["status"] == "ok"
        state, summary, _, _ = await _run(db_conn)
        assert state == "needs_human" and "result.json" in summary
        assert rig.client.list_all() == []
    finally:
        await worker.stop()


async def _record(db: psycopg.AsyncConnection, sandbox_id: str, run_id: str, name: str) -> None:
    await db.execute(
        """
        INSERT INTO codaf.sandbox_attempts
          (sandbox_id, sandbox_name, run_id, attempt_id, team_id, launched_by, factory_id, state)
        VALUES (%s, %s, %s, 'att-x', 't1', %s, 'f-sbx', 'launched')
        """,
        (sandbox_id, name, run_id, OWNER),
    )


async def test_reaper_deletes_recorded_orphans_only_and_runs_every_15_minutes(
    pg_dsn: str, db_conn: psycopg.AsyncConnection, tmp_path: Any
) -> None:
    rig = _Rig()
    orphan = await rig.client.create(SandboxSpec(name="pf-run-old", idle_timeout_seconds=600))
    spike = await rig.client.create(SandboxSpec(name="pf-spike-dev", idle_timeout_seconds=600))
    stranger = await rig.client.create(SandboxSpec(name="pf-run-other", idle_timeout_seconds=600))
    await _record(db_conn, orphan.sandbox_id, "run_gone", "pf-run-old")
    await _record(db_conn, spike.sandbox_id, "run_spike", "pf-spike-dev")
    await _record(db_conn, "vanished-1", "run_v", "pf-run-v")

    reaps: list[list[str]] = []
    original = rig.dispatcher.reap

    async def counting(ids: Any) -> Any:
        reaps.append(sorted(ids))
        return await original(ids)

    rig.dispatcher.reap = counting  # type: ignore[method-assign]
    clock = {"t": 1000.0}
    worker = await _worker(pg_dsn, db_conn, rig, tmp_path)
    worker._target_resolver = rig.dispatcher  # the slot object itself carries reap()
    worker._monotonic = lambda: clock["t"]
    try:
        t1 = await worker.tick()
        assert t1["reaped_sandboxes"] == sorted([orphan.sandbox_id, "vanished-1"])
        live = {s.sandbox_id for s in rig.client.list_all()}
        assert live == {spike.sandbox_id, stranger.sandbox_id}
        rows = {r["sandbox_id"]: r for r in await _attempts(db_conn)}
        assert rows[orphan.sandbox_id]["deleted_at"] is not None
        assert rows["vanished-1"]["deleted_at"] is not None
        assert rows[spike.sandbox_id]["deleted_at"] is None

        clock["t"] += 60
        await worker.tick()
        assert len(reaps) == 1  # not due yet
        clock["t"] += 15 * 60
        await worker.tick()
        assert len(reaps) == 2 and reaps[1] == [spike.sandbox_id]
    finally:
        await worker.stop()


async def test_reaper_spares_sandboxes_of_active_runs(
    pg_dsn: str, db_conn: psycopg.AsyncConnection, tmp_path: Any
) -> None:
    await _seed(db_conn)
    rig = _Rig()  # no agent handler: the launched run stays alive (kill -0 -> 0)
    rig.client.add_exec_handler(
        lambda c: (
            ExecResult(exit_code=0, stdout="5\n", stderr="") if "pf-launch" in c.argv else None
        )
    )
    worker = await _worker(pg_dsn, db_conn, rig, tmp_path)
    worker._target_resolver = rig.dispatcher
    try:
        await worker.tick()  # dispatches; the first reap ran before dispatch
        clock = {"t": 10**9}
        worker._monotonic = lambda: clock["t"]
        t2 = await worker.tick()
        assert t2["reaped_sandboxes"] == []
        assert len(rig.client.list_all()) == 1
    finally:
        await worker.stop()


async def test_stop_deletes_live_sandboxes_and_records_it(
    pg_dsn: str, db_conn: psycopg.AsyncConnection, tmp_path: Any
) -> None:
    await _seed(db_conn)
    rig = _Rig()
    rig.client.add_exec_handler(
        lambda c: (
            ExecResult(exit_code=0, stdout="5\n", stderr="") if "pf-launch" in c.argv else None
        )
    )
    worker = await _worker(pg_dsn, db_conn, rig, tmp_path)
    await worker.tick()
    assert len(rig.client.list_all()) == 1
    await worker.stop()
    assert rig.client.list_all() == []
    [row] = await _attempts(db_conn)
    assert row["deleted_at"] is not None


async def test_a_polling_sandbox_run_is_not_flagged_as_stalled(
    pg_dsn: str, db_conn: psycopg.AsyncConnection, tmp_path: Any
) -> None:
    # The dispatcher bounds the run with its own wall-clock deadline; while its poll task is
    # alive the stall detector must not flip the run to needs_human under it.
    await _seed(db_conn)
    rig = _Rig()
    rig.client.add_exec_handler(
        lambda c: (
            ExecResult(exit_code=0, stdout="5\n", stderr="") if "pf-launch" in c.argv else None
        )
    )
    worker = await _worker(pg_dsn, db_conn, rig, tmp_path)
    try:
        await worker.tick()
        await db_conn.execute(
            "UPDATE codaf.runs SET last_event_at = NOW() - interval '2 hours' "
            "WHERE run_id = 'run_s1'"
        )
        t2 = await worker.tick()
        assert t2["stalled_runs"] == []
        state, _, _, _ = await _run(db_conn)
        assert state == "running"
    finally:
        await worker.stop()


@pytest.mark.parametrize(
    "hostile",
    [
        {"status": "failed", "exit_code": "abc"},
        {"status": "awaiting_input", "exit_code": [1]},
        b"[" * 100_000 + b"]" * 100_000,
    ],
    ids=["str-exit-code", "list-exit-code", "deep-nesting"],
)
async def test_hostile_result_values_never_abort_the_tick(
    pg_dsn: str, db_conn: psycopg.AsyncConnection, tmp_path: Any, hostile: Any
) -> None:
    await _seed(db_conn)
    rig = _Rig(result=hostile)
    worker = await _worker(pg_dsn, db_conn, rig, tmp_path)
    try:
        await worker.tick()
        await _settle(worker)
        t2 = await worker.tick()
        assert t2["status"] == "ok"
        state, _, _, _ = await _run(db_conn)
        assert state in {"needs_human", "awaiting_input"}
        assert rig.client.list_all() == []
    finally:
        await worker.stop()


async def test_an_unrecordable_sandbox_is_deleted_and_the_launch_fails(
    pg_dsn: str, db_conn: psycopg.AsyncConnection, tmp_path: Any
) -> None:
    await _seed(db_conn)
    await db_conn.execute("ALTER TABLE codaf.sandbox_attempts RENAME TO sandbox_attempts_off")
    rig = _Rig(result={"status": "ok"})
    worker = await _worker(pg_dsn, db_conn, rig, tmp_path)
    try:
        t1 = await worker.tick()
        assert t1["dispatched_runs"] == []
        state, summary, _, _ = await _run(db_conn)
        assert state == "failed" and "record" in summary
        assert rig.client.list_all() == []
        assert rig.prepare.calls == 0
    finally:
        await worker.stop()
        await db_conn.execute("ALTER TABLE codaf.sandbox_attempts_off RENAME TO sandbox_attempts")


async def test_a_new_leader_fails_the_runs_a_restart_interrupted(
    pg_dsn: str, db_conn: psycopg.AsyncConnection, tmp_path: Any
) -> None:
    # #267: no process polls a run its worker left in flight, so it read Working for the hour
    # until the stall detector. run_s1 is the live incident (a redeploy's stop() deleted its
    # Sandbox mid-launch); run_s2 a crash that left its Sandbox up.
    await _seed(db_conn)
    rig = _Rig()
    rig.client.add_exec_handler(
        lambda c: (
            ExecResult(exit_code=0, stdout="5\n", stderr="") if "pf-launch" in c.argv else None
        )
    )
    old = await _worker(pg_dsn, db_conn, rig, tmp_path)
    await old.tick()
    await old.stop()
    await _seed(db_conn, run_id="run_s2", issue=8)
    await db_conn.execute("UPDATE codaf.runs SET state = 'running' WHERE run_id = 'run_s2'")
    box = await rig.client.create(SandboxSpec(name="pf-run-run_s2", idle_timeout_seconds=600))
    await _record(db_conn, box.sandbox_id, "run_s2", "pf-run-run_s2")

    new = await _worker(pg_dsn, db_conn, rig, tmp_path)
    new._target_resolver = rig.dispatcher
    try:
        for run_id in ("run_s1", "run_s2"):
            state, summary, _, _ = await _run(db_conn, run_id)
            assert state == "failed" and "worker restarted" in summary
        attempts = await _attempts(db_conn)
        assert [(a["state"], a["failure_reason"]) for a in attempts] == [
            ("lost", "app_restarted")
        ] * 2
        assert all(a["ended_at"] is not None for a in attempts)
        t1 = await new.tick()
        assert t1["reaped_sandboxes"] == [box.sandbox_id]
        assert rig.client.list_all() == []
    finally:
        await new.stop()


async def test_a_failed_restart_recovery_is_retried_before_any_dispatch(
    pg_dsn: str, db_conn: psycopg.AsyncConnection, tmp_path: Any
) -> None:
    # An orphan holds its ticket's active slot, and a run dispatched first would look orphaned
    await _seed(db_conn)
    await _seed(db_conn, run_id="run_s2", issue=8)
    await db_conn.execute("UPDATE codaf.runs SET state = 'running' WHERE run_id = 'run_s2'")
    await db_conn.execute("ALTER TABLE codaf.sandbox_attempts RENAME TO sandbox_attempts_off")
    rig = _Rig(result={"status": "failed", "exit_code": 1})
    worker = await _worker(pg_dsn, db_conn, rig, tmp_path)
    try:
        with pytest.raises(psycopg.errors.UndefinedTable):
            await worker.tick()
        assert (await _run(db_conn, "run_s1"))[0] == "queued"
        assert (await _run(db_conn, "run_s2"))[0] == "running"
        await db_conn.execute("ALTER TABLE codaf.sandbox_attempts_off RENAME TO sandbox_attempts")
        t2 = await worker.tick()
        assert (await _run(db_conn, "run_s2"))[0] == "failed"
        assert t2["dispatched_runs"] == ["run_s1"]
    finally:
        await worker.stop()


async def test_reaper_collects_a_sandbox_left_by_a_crash_in_dispatched(
    pg_dsn: str, db_conn: psycopg.AsyncConnection, tmp_path: Any
) -> None:
    await _seed(db_conn)
    await db_conn.execute("UPDATE codaf.runs SET state = 'dispatched' WHERE run_id = 'run_s1'")
    rig = _Rig()
    box = await rig.client.create(SandboxSpec(name="pf-run-run_s1", idle_timeout_seconds=600))
    await _record(db_conn, box.sandbox_id, "run_s1", "pf-run-run_s1")
    worker = await _worker(pg_dsn, db_conn, rig, tmp_path)
    worker._target_resolver = rig.dispatcher
    try:
        t1 = await worker.tick()
        assert box.sandbox_id in t1["reaped_sandboxes"]
    finally:
        await worker.stop()
