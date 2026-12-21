"""TDD (#290): runs in the owner's reusable Sandbox, one at a time, and it is never deleted.

Real embedded Postgres + ``InMemorySandboxClient`` (no live Sandboxes), with the worker and the
SDK dispatcher of #139. The owner's setting reuses ``BOX``, a Sandbox PartyFact created and
hardened. Every path that ends an attempt (finishing, failing, timing out, cancel, the worker's
stop, a stall, a restart's recovery, the reaper) is pinned to leave it in place.
"""

from __future__ import annotations

import asyncio
import dataclasses
from typing import Any

import psycopg
import pytest
from tests.test_worker_sandbox_dispatch_139 import (
    AGENT_BINARIES,
    OWNER,
    _attempts,
    _Rig,
    _run,
    _settle,
    _worker,
)

from codaf.db.leader import WORKER_ADVISORY_LOCK_KEY, PostgresLeaderLease
from codaf.db.pool import acquire_connection as worker_conn
from codaf.db.repos import FactoryConfig, FactoryRepo, RunEventRepo
from codaf.execution import approvals, reusable
from codaf.execution import sandbox as sandbox_mod
from codaf.execution.reusable import Hardening
from codaf.interfaces.sandbox import ExecResult, SandboxSpec, SandboxState
from codaf.interfaces.worker import (
    REQUIRED_PREFLIGHT_CHECKS,
    HardeningFailedError,
    PreflightCheck,
    PreparedWorker,
    WorkerAttempt,
)
from codaf.worker.loop import FactoryWorker

BOX = "pf-box-0a1b2c3d4e"
BASE = "b" * 40
HARDENING = Hardening("att-box1", "box-0a1b2c3d4e", f"/Workspace/Users/{OWNER}/.partyfact/runs/"
                      "box-0a1b2c3d4e", "abcdef0123456789", "f" * 64, "b" * 36)


class _ReusePrepare:
    """A ``SandboxWorkerPreparer`` stand-in with the #290 steps; records every call."""

    def __init__(self, state: str = "intact") -> None:
        self.state = state
        self.calls: list[str] = []
        self.block: asyncio.Event | None = None
        self.fail = False
        self.hardened: list[WorkerAttempt] = []

    async def __call__(self, client: Any, attempt: WorkerAttempt) -> PreparedWorker:
        self.calls.append("new")
        return _prepared(attempt)

    async def harden(
        self, client: Any, attempt: WorkerAttempt, *, warehouse_id: str | None = None
    ) -> Hardening:
        self.calls.append(f"harden:{warehouse_id}")
        self.hardened.append(attempt)
        return Hardening(attempt.attempt_id, attempt.run_id, attempt.run_folder,
                         "abcdef0123456789", "e" * 64, "c" * 36)

    async def check_reused(self, client: Any, attempt: WorkerAttempt, hardening: Hardening) -> str:
        self.calls.append("check")
        if self.state == "tampered":
            raise HardeningFailedError(attempt.attempt_id, (), "guard.json changed")
        return self.state

    async def prepare_reused(
        self, client: Any, attempt: WorkerAttempt, hardening: Hardening
    ) -> PreparedWorker:
        self.calls.append(f"prepare:{hardening.attempt_id}")
        if self.block is not None:
            await self.block.wait()
        if self.fail:
            raise HardeningFailedError(attempt.attempt_id, (), "preflight failed")
        return _prepared(attempt)


def _prepared(attempt: WorkerAttempt) -> PreparedWorker:
    checks = tuple(PreflightCheck(n, True) for n in REQUIRED_PREFLIGHT_CHECKS)
    return PreparedWorker(attempt, checks, AGENT_BINARIES[attempt.harness])


async def _seed(db: psycopg.AsyncConnection, *issues: int) -> None:
    await FactoryRepo(db).upsert_factory(
        factory_id="f-sbx", team_id="t1", launched_by=OWNER, owner=OWNER, name="Sandbox factory",
        config=FactoryConfig(intent="validate", repo="acme/connector", execution_target="sandbox",
                             wall_clock_limit_minutes=30),
    )
    for issue in issues:
        await db.execute(
            """
            INSERT INTO codaf.tickets
              (factory_id, issue_number, team_id, launched_by, title, body_hash, paths,
               depends_on, est_usd, approved_by, approved_at, approved_body_hash,
               approved_paths, approved_depends_on, gate_state)
            VALUES ('f-sbx', %s, 't1', %s, 'Do it', 'h', ARRAY[%s], '{}', 1.0, %s, NOW(), 'h',
                    ARRAY[%s], '{}', 'approved')
            """,
            (issue, OWNER, f"dir{issue}/**", OWNER, f"dir{issue}/**"),
        )
        await RunEventRepo(db).create_run(
            run_id=f"run_{issue}", team_id="t1", launched_by=OWNER, factory_id="f-sbx",
            issue_number=issue, target="sandbox", base_sha=BASE,
        )


async def _reuse(db: psycopg.AsyncConnection, rig: _Rig, *, status: str = "ready") -> None:
    """The owner's reusable Sandbox, recorded (on the boot it was hardened on) and selected."""
    info = await rig.client.create(SandboxSpec(name=BOX, idle_timeout_seconds=600,
                                               persistence_enabled=True, sandbox_id=BOX))
    hardening = dataclasses.replace(HARDENING, platform_updated_at=info.updated_at)
    # The reset answers like the real one in a clean home
    rig.client.add_exec_handler(
        lambda c: ExecResult(0, "PF_OK\n", "") if "pf-reset" in c.argv else None
    )
    await db.execute(
        """
        INSERT INTO codaf.reusable_sandboxes
          (sandbox_id, owner_user, team_id, launched_by, status, hardening)
        VALUES (%s, %s, 't1', %s, %s, %s::jsonb)
        """,
        (BOX, OWNER, OWNER, status, hardening.to_json() if status == "ready" else None),
    )
    await reusable.set_setting(db, owner=OWNER, team_id="t1", mode="reuse", sandbox_id=BOX)


def _resets(rig: _Rig) -> list[str]:
    return [c.argv[-1] for c in rig.client.exec_calls if "pf-reset" in c.argv]


async def _box_row(db: psycopg.AsyncConnection) -> tuple[Any, ...]:
    cur = await db.execute(
        "SELECT status, status_reason, hardening FROM codaf.reusable_sandboxes WHERE sandbox_id=%s",
        (BOX,),
    )
    row = await cur.fetchone()
    assert row is not None
    return tuple(row)


def _kept(rig: _Rig, attempts: list[dict[str, Any]]) -> None:
    """The reusable Sandbox is still there and recorded as such."""
    assert any(i.sandbox_id == BOX for i in rig.client.list_all())
    assert rig.client.deleted_reusable == []
    mine = [a for a in attempts if a["sandbox_id"] == BOX]
    assert mine and all(a["deleted_at"] is None for a in mine)


async def test_runs_reuse_the_owners_sandbox_one_at_a_time_and_it_is_kept(
    pg_dsn: str, db_conn: psycopg.AsyncConnection, tmp_path: Any
) -> None:
    await _seed(db_conn, 7, 8)
    rig = _Rig(prepare=_ReusePrepare(), result={"status": "failed", "exit_code": 1})
    await _reuse(db_conn, rig)
    worker = await _worker(pg_dsn, db_conn, rig, tmp_path)
    try:
        t1 = await worker.tick()
        assert t1["dispatched_runs"] == ["run_7"]  # run_8 waits for the Sandbox
        assert (await _run(db_conn, "run_8"))[0] == "queued"
        assert (await _run(db_conn, "run_7"))[2:] == (BOX, BOX)
        assert await reusable.waiting_for(db_conn) == {OWNER: BOX}
        assert worker.holds()["run_8"].check == "reusable_sandbox"  # #302: RunView.held_reason

        await _settle(worker)
        t2 = await worker.tick()  # run_7 ends, then run_8 goes to the same Sandbox
        assert t2["dispatched_runs"] == ["run_8"]
        assert "run_8" not in worker.holds()
        assert (await _run(db_conn, "run_8"))[2] == BOX
        await _settle(worker)
        await worker.tick()

        # A run still being cancelled holds it too: its reset must not hit the next run
        box = await reusable.get_box_by_id(db_conn, BOX)
        assert box is not None
        async with worker_conn(db_conn) as db:
            worker._cancelling_boxes["run_x"] = BOX
            assert await worker._box_busy(db, box)
            worker._cancelling_boxes.clear()
            assert not await worker._box_busy(db, box)

        attempts = await _attempts(db_conn)
        assert [a["run_id"] for a in attempts] == ["run_7", "run_8"]
        _kept(rig, attempts)
        assert rig.prepare.calls == ["check", f"prepare:{HARDENING.attempt_id}"] * 2
        assert _resets(rig) == ["end", "end"]  # each attempt ended, its host stopped
        launches = [c.argv for c in rig.client.exec_calls if "pf-launch" in c.argv]
        assert [a[11] for a in launches] == [
            "/home/sandbox-agent/.partyfact/run_7/repo",
            "/home/sandbox-agent/.partyfact/run_8/repo",
        ]
    finally:
        await worker.stop()
    _kept(rig, await _attempts(db_conn))


@pytest.mark.parametrize(
    "path", ["hardening_failed", "launch_failed", "timed_out", "cancelled", "worker_stopped",
             "stalled"],
)
async def test_no_path_that_ends_an_attempt_deletes_the_reusable_sandbox(
    path: str, pg_dsn: str, db_conn: psycopg.AsyncConnection, tmp_path: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _seed(db_conn, 7)
    prepare = _ReusePrepare()
    rig = _Rig(prepare=prepare, result={"status": "failed", "exit_code": 1})
    await _reuse(db_conn, rig)
    if path == "hardening_failed":
        prepare.fail = True
    elif path == "launch_failed":
        rig.client._handlers.insert(0, lambda c: ExecResult(1, "", "no") if "pf-launch" in c.argv
                                    else None)
    elif path in {"cancelled", "worker_stopped"}:
        prepare.block = asyncio.Event()
    elif path == "timed_out":
        monkeypatch.setattr(sandbox_mod, "RESULT_GRACE_SECONDS", 0)
        prepare.block = asyncio.Event()
        resolve = rig.resolver

        def short(name: str, factory: dict[str, Any]) -> Any:
            target = resolve(name, factory)
            target._wall_clock = 0
            return target

        rig.resolver = short  # type: ignore[method-assign]
    worker = await _worker(pg_dsn, db_conn, rig, tmp_path)
    try:
        await worker.tick()
        if path == "cancelled":
            await asyncio.sleep(0)
            assert await worker.cancel_active_run("run_7")
        elif path == "worker_stopped":
            await asyncio.sleep(0)
            await worker.stop()
            worker = await _worker(pg_dsn, db_conn, rig, tmp_path)
        elif path == "stalled":
            worker.stall_window_seconds = -1
            await _settle(worker)
            assert (await worker.tick())["stalled_runs"] in ([], ["run_7"])
        await _settle(worker)
        await worker.tick()
        if path != "cancelled":  # the cancel route moves the run; the worker ends its attempt
            assert (await _run(db_conn, "run_7"))[0] != "running"
    finally:
        await worker.stop()
    _kept(rig, await _attempts(db_conn))
    assert "end" in _resets(rig)


async def test_restart_recovery_and_the_reaper_never_delete_a_reusable_sandbox(
    pg_dsn: str, db_conn: psycopg.AsyncConnection, tmp_path: Any
) -> None:
    await _seed(db_conn, 7)
    prepare = _ReusePrepare()
    prepare.block = asyncio.Event()
    rig = _Rig(prepare=prepare, result={"status": "ok"})
    await _reuse(db_conn, rig)
    worker = await _worker(pg_dsn, db_conn, rig, tmp_path)
    await worker.tick()
    # A crash: the old worker's memory is gone, nothing ends the attempt
    for active in worker._active.values():
        active.task.cancel()
    worker._active.clear()
    await worker._lease.release()
    # Past the 24 h runtime cap too: the reaper spares nothing else at that age
    await db_conn.execute(
        "UPDATE codaf.sandbox_attempts SET created_at = NOW() - INTERVAL '2 days'"
    )
    # The slot object itself carries reap()
    new = FactoryWorker(conn=db_conn, lease=PostgresLeaderLease(pg_dsn), broker=rig.broker,
                        runs_root=tmp_path / "runs", target_resolver=rig.dispatcher)
    deleted: list[str] = []
    real_delete = rig.client.delete

    async def spy(sandbox_id: str) -> None:
        deleted.append(sandbox_id)
        await real_delete(sandbox_id)

    rig.client.delete = spy  # type: ignore[method-assign]
    await new.start_leader(WORKER_ADVISORY_LOCK_KEY)
    try:
        assert (await _run(db_conn, "run_7"))[0] == "failed"
        [attempt] = await _attempts(db_conn)
        assert (attempt["state"], attempt["failure_reason"]) == ("lost", "app_restarted")
        assert _resets(rig) == ["end"]  # what the crash left running in it is ended now
        t = await new.tick()  # the first tick reaps
        assert t["reaped_sandboxes"] == [] and deleted == []
    finally:
        await new.stop()
    _kept(rig, await _attempts(db_conn))


@pytest.mark.parametrize("how", ["stopped", "restarted", "drifted"])
async def test_a_stopped_restarted_or_older_sandbox_is_hardened_again_and_reused(
    how: str, pg_dsn: str, db_conn: psycopg.AsyncConnection, tmp_path: Any
) -> None:
    """Owner decision: start it, run the root bootstrap again, then the run goes on in it."""
    await _seed(db_conn, 7)
    prepare = _ReusePrepare(state="drifted" if how == "drifted" else "intact")
    rig = _Rig(prepare=prepare, result={"status": "failed", "exit_code": 1})
    await _reuse(db_conn, rig)
    if how in {"stopped", "restarted"}:  # a Stop, the 24 h cap, or anyone's call
        await rig.client.stop(BOX)
    if how == "restarted":  # and started again (the owner going in, or an agent's exec)
        await rig.client.start(BOX)
    rig.client.stops.clear()
    rig.client.starts.clear()
    worker = await _worker(pg_dsn, db_conn, rig, tmp_path)
    try:
        await worker.tick()
        await _settle(worker)
        await worker.tick()
    finally:
        await worker.stop()
    assert rig.client.starts == ([] if how == "restarted" else [BOX])
    assert rig.client.stops == ([BOX] if how == "drifted" else [])  # only to drop an old version
    [shared] = prepare.hardened
    assert shared.shared_sandbox and shared.run_id == "box-0a1b2c3d4e"
    # The recorded warehouse (no discovery from the home); the reset came first
    assert prepare.calls[-2:] == ["harden:abcdef0123456789", f"prepare:{shared.attempt_id}"]
    assert _resets(rig)[0] == "start"
    status, _, stored = await _box_row(db_conn)
    new = Hardening.from_json(stored)
    info = await rig.client.get(BOX)
    assert status == "ready" and new is not None and info is not None
    assert (new.attempt_id, new.platform_updated_at) == (shared.attempt_id, info.updated_at)
    assert await reusable.get_setting(db_conn, OWNER) == ("reuse", BOX)
    state, summary, _, _ = await _run(db_conn, "run_7")
    assert state == "needs_human" and "status=failed" in summary  # the run itself ran
    _kept(rig, await _attempts(db_conn))


@pytest.mark.parametrize("how", ["tampered", "gone"])
async def test_changed_guardrails_or_a_vanished_sandbox_take_it_off_the_setting(
    how: str, pg_dsn: str, db_conn: psycopg.AsyncConnection, tmp_path: Any
) -> None:
    await _seed(db_conn, 7)
    rig = _Rig(prepare=_ReusePrepare(state="tampered"), result={"status": "ok"})
    await _reuse(db_conn, rig)
    if how == "gone":  # deleted outside PartyFact (the owner, in the workspace)
        await rig.client.delete_reusable(BOX)
    worker = await _worker(pg_dsn, db_conn, rig, tmp_path)
    try:
        await worker.tick()
        await _settle(worker)
        await worker.tick()
    finally:
        await worker.stop()
    state, summary, _, _ = await _run(db_conn, "run_7")
    status, reason, _ = await _box_row(db_conn)
    assert state == "failed"
    assert await reusable.get_setting(db_conn, OWNER) == ("new_each_run", None)
    if how == "gone":
        assert "no longer exists" in summary and status == "retired"
        assert reason == reusable.GONE
        return
    assert status == "failed" and summary.startswith("hardening_failed")
    assert "guardrails could not be confirmed" in reason
    _kept(rig, await _attempts(db_conn))


async def test_an_attempt_with_approved_commands_gets_a_new_sandbox(
    pg_dsn: str, db_conn: psycopg.AsyncConnection, tmp_path: Any
) -> None:
    await _seed(db_conn, 7)
    prepare = _ReusePrepare()
    rig = _Rig(prepare=prepare, result={"status": "failed", "exit_code": 1})
    await _reuse(db_conn, rig)
    await db_conn.execute("UPDATE codaf.runs SET parent_run_id = 'run_0' WHERE run_id = 'run_7'")
    worker = await _worker(pg_dsn, db_conn, rig, tmp_path)

    async def plan(*_a: Any, **_k: Any) -> approvals.ResumePlan:
        return approvals.ResumePlan("run_0", "codaf/7-run_0", None,
                                    (approvals.Decision("Bash", "make lint", True),))

    worker._resume_plan = plan  # type: ignore[method-assign]
    try:
        await worker.tick()
        sandbox_name = (await _run(db_conn, "run_7"))[3]
    finally:
        await worker.stop()
    assert sandbox_name == "pf-run-run_7" and prepare.calls == ["new"]


@pytest.mark.parametrize("case", ["ok", "hardening_failed", "interrupted"])
async def test_the_worker_creates_and_hardens_a_reusable_sandbox_once(
    case: str, pg_dsn: str, db_conn: psycopg.AsyncConnection, tmp_path: Any
) -> None:
    prepare = _ReusePrepare()
    rig = _Rig(prepare=prepare)
    if case == "hardening_failed":
        async def broken(*_a: Any, **_k: Any) -> Hardening:
            raise HardeningFailedError("att-x", (), "sudo still allowed")

        prepare.harden = broken  # type: ignore[method-assign]
    created = await reusable.create_box(db_conn, owner=OWNER, team_id="t1")
    assert created is not None
    if case == "interrupted":  # an app restart cut an earlier try off after the create
        await rig.client.create(SandboxSpec(name=created.name, idle_timeout_seconds=60,
                                            persistence_enabled=True, sandbox_id=created.name))
    await reusable.set_setting(db_conn, owner=OWNER, team_id="t1", mode="reuse",
                               sandbox_id=created.sandbox_id)
    worker = await _worker(pg_dsn, db_conn, rig, tmp_path)
    worker._target_resolver = rig.dispatcher  # the slot object itself creates them
    try:
        await worker.tick()
        if tasks := set(worker._box_tasks.values()):  # the fake client may finish it at once
            await asyncio.wait(tasks, timeout=5)
    finally:
        await worker.stop()
    [info] = rig.client.list_all()
    assert info.sandbox_id == created.sandbox_id and info.state is SandboxState.RUNNING
    box = await reusable.get_box_by_id(db_conn, created.sandbox_id)
    assert box is not None
    if case == "ok":
        assert info.idle_timeout_seconds == 0  # never idle-stops (owner decision)
        assert box.status == "ready" and box.hardening is not None
        assert box.hardening.platform_updated_at == info.updated_at
        assert prepare.calls == ["harden:None"]
        assert await reusable.get_setting(db_conn, OWNER) == ("reuse", created.sandbox_id)
        return
    expected = "sudo still allowed" if case == "hardening_failed" else "cut off"
    assert box.status == "failed" and expected in (box.status_reason or "")
    assert await reusable.get_setting(db_conn, OWNER) == ("new_each_run", None)
    assert rig.client.deleted_reusable == []
