"""TDD (#145): a finished Sandbox run is published (or says why not) and its outcome recorded.

Real embedded Postgres + ``InMemorySandboxClient`` + the real ``RunPublisher`` over a local bare
"public origin" and ``httpx.MockTransport`` for GitHub. No live GitHub or Databricks calls.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import httpx
import psycopg
from tests.fake_sandbox import ExecCall, InMemorySandboxClient

from codaf.db.leader import WORKER_ADVISORY_LOCK_KEY, PostgresLeaderLease
from codaf.db.repos import FactoryConfig, FactoryRepo, RunEventRepo
from codaf.execution.sandbox import SandboxDispatcher
from codaf.interfaces.credentials import BrokerCredentialProvider
from codaf.interfaces.sandbox import ExecResult
from codaf.interfaces.worker import (
    AGENT_BINARIES,
    REQUIRED_PREFLIGHT_CHECKS,
    PreflightCheck,
    PreparedWorker,
    WorkerAttempt,
)
from codaf.protocols import FakeCredentialBroker
from codaf.publisher.run_publisher import OriginRepoCache, RunPublisher
from codaf.worker.loop import FactoryWorker
from test_run_publisher_145 import _GitHub, _Origin, _vault

HOST = "https://ws-145.cloud.databricks.com"
OWNER = "owner@example.com"
REPO = "acme/connector"


async def _prepare(client: Any, attempt: WorkerAttempt) -> PreparedWorker:
    checks = tuple(PreflightCheck(n, True) for n in REQUIRED_PREFLIGHT_CHECKS)
    return PreparedWorker(attempt, checks, AGENT_BINARIES[attempt.harness])


async def _no_sleep(_s: float) -> None:
    await asyncio.sleep(0)


class _Folder:
    def __init__(self) -> None:
        self.files: dict[str, bytes] = {}
        self.written: dict[str, bytes] = {}

    async def read_file(self, path: str, *, max_bytes: int) -> bytes | None:
        return self.files.get(path)

    async def write_file(self, path: str, data: bytes) -> None:
        self.written[path] = data


class _Rig:
    def __init__(self, tmp_path: Path, *, vault_signed_in: bool = True, origin_ok: bool = True):
        self.origin = _Origin(tmp_path)
        self.gh = _GitHub()
        self.broker = FakeCredentialBroker(remaining_ttl_seconds=50_000)
        provider = BrokerCredentialProvider(self.broker)
        self.client = InMemorySandboxClient(credential_provider=provider)
        self.folder = _Folder()
        self.launches: list[tuple[str, ...]] = []
        self.agent: Any = None
        self.client.add_exec_handler(self._handle)
        self.dispatcher = SandboxDispatcher(
            client=self.client,
            credentials=provider,
            prepare_worker=_prepare,
            run_folder_reader=self.folder,
            workspace_host=HOST,
            owner_workspace_user=OWNER,
            poll_interval_seconds=0,
            sleep=_no_sleep,
        )
        origin_url = str(self.origin.bare if origin_ok else tmp_path / "missing.git")
        self.publisher = RunPublisher(
            vault=_vault(signed_in=vault_signed_in),
            origins=OriginRepoCache(
                tmp_path / "origins", url_for=lambda r: origin_url, allow_file_protocol=True
            ),
            transport=httpx.MockTransport(self.gh),
        )

    def _handle(self, call: ExecCall) -> ExecResult | None:
        if "pf-launch" in call.argv:
            self.launches.append(call.argv)
            base_sha, branch, run_folder = call.argv[8], call.argv[9], call.argv[10]
            for name, data in self.agent(base_sha, branch).items():
                self.folder.files[f"{run_folder}/{name}"] = data
            return ExecResult(exit_code=0, stdout="99\n", stderr="")
        if call.argv[:2] == ("kill", "-0"):
            done = any(k.endswith("/result.json") for k in self.folder.files)
            return ExecResult(exit_code=1 if done else 0, stdout="", stderr="")
        return None


def _committing_agent(rig: _Rig) -> Any:
    def agent(base_sha: str, branch: str) -> dict[str, bytes]:
        assert base_sha == rig.origin.base  # the dispatcher pinned 'HEAD' to a commit id
        bundle, sha = rig.origin.agent_bundle(branch, {"src/app.py": "VALUE = 99\n"})
        result = {
            "status": "ok",
            "exit_code": 0,
            "timed_out": False,
            "bundle_sha256": sha,
            "summary": "Bumped VALUE to 99.",
        }
        hooks = [
            {"hook": "pf-guard", "tool": "Bash", "decision": "deny", "layer": "mandatory"},
            {
                "hook": "pf-judge",
                "tool": "Read",
                "tool_use_id": "t1",
                "outcome": "injection_flagged",
                "probability": 0.99,
                "blocked": True,
            },
        ]
        denial = {
            "tool": "Bash",
            "command": "databricks apps list",
            "reason": "PartyFact protects its own app and data",
            "layer": "mandatory",
            "approvable": False,
        }
        return {
            "result.json": json.dumps(result).encode(),
            "result.bundle": bundle.read_bytes(),
            "hook_events.jsonl": ("\n".join(json.dumps(h) for h in hooks) + "\n").encode(),
            "approval_requests.jsonl": (json.dumps(denial) + "\n").encode(),
        }

    return agent


async def _seed(
    db: psycopg.AsyncConnection, *, base_sha: str = "HEAD", track: str | None = None
) -> None:
    await FactoryRepo(db).upsert_factory(
        factory_id="f-pub",
        team_id="t1",
        launched_by=OWNER,
        owner=OWNER,
        name="Publishing factory",
        config=FactoryConfig(
            intent="ship",
            repo=REPO,
            default_branch="main",
            execution_target="sandbox",
            wall_clock_limit_minutes=30,
            track=track,
            tps_ticket="TPS-42" if track else None,
        ),
    )
    await db.execute(
        """
        INSERT INTO codaf.tickets
          (factory_id, issue_number, team_id, launched_by, title, body_hash,
           paths, depends_on, est_usd, approved_by, approved_at,
           approved_body_hash, approved_paths, approved_depends_on, gate_state)
        VALUES ('f-pub', 7, 't1', %s, 'Bump VALUE', 'h', ARRAY['src/**'], '{}', 1.0, %s, NOW(),
                'h', ARRAY['src/**'], '{}', 'approved')
        """,
        (OWNER, OWNER),
    )
    await RunEventRepo(db).create_run(
        run_id="run_p1",
        team_id="t1",
        launched_by=OWNER,
        factory_id="f-pub",
        issue_number=7,
        target="sandbox",
        base_sha=base_sha,
    )


async def _worker(pg_dsn: str, db: psycopg.AsyncConnection, rig: _Rig, tmp: Path) -> FactoryWorker:
    worker = FactoryWorker(
        conn=db,
        lease=PostgresLeaderLease(pg_dsn),
        broker=rig.broker,
        runs_root=tmp / "runs",
        target_resolver=rig.dispatcher,
        publisher=rig.publisher,
    )
    await worker.start_leader(WORKER_ADVISORY_LOCK_KEY)
    return worker


async def _drive(worker: FactoryWorker) -> dict[str, Any]:
    await worker.tick()
    tasks = {a.task for a in worker._active.values()}
    if tasks:
        await asyncio.wait(tasks, timeout=10)
    return await worker.tick()


async def _run(db: psycopg.AsyncConnection) -> dict[str, Any]:
    cur = await db.execute(
        "SELECT state, summary, pr_url, pr_number, base_sha FROM codaf.runs WHERE run_id='run_p1'"
    )
    row = await cur.fetchone()
    assert row is not None
    return dict(zip(("state", "summary", "pr_url", "pr_number", "base_sha"), row, strict=True))


async def _results(db: psycopg.AsyncConnection) -> list[dict[str, Any]]:
    cur = await db.execute(
        "SELECT source, data FROM codaf.events WHERE run_id='run_p1' AND type='run_results'"
    )
    rows = await cur.fetchall()
    assert all(src == "run_folder" for src, _ in rows)
    return [dict(data) for _, data in rows]


async def test_a_finished_sandbox_run_opens_the_pr_and_records_its_outcome(
    pg_dsn: str, db_conn: psycopg.AsyncConnection, tmp_path: Path
) -> None:
    await _seed(db_conn)
    rig = _Rig(tmp_path)
    rig.agent = _committing_agent(rig)
    worker = await _worker(pg_dsn, db_conn, rig, tmp_path)
    try:
        t2 = await _drive(worker)
        run = await _run(db_conn)
        assert run["state"] == "in_review", run
        assert run["pr_url"] == f"https://github.com/{REPO}/pull/7" and run["pr_number"] == 7
        assert run["base_sha"] == rig.origin.base
        assert t2["reconciled_runs"][0]["state"] == "in_review"
        assert (await worker.tick())["reconciled_runs"] == []  # replay: nothing left to publish
        assert rig.gh.calls.count(("POST", f"/repos/{REPO}/pulls")) == 1
        [res] = await _results(db_conn)
        assert res["result_status"] == "ok" and res["summary"] == "Bumped VALUE to 99."
        assert res["hook_denials"] == [
            {
                "tool": "Bash",
                "layer": "mandatory",
                "reason": "PartyFact protects its own app and data",
                "command": "databricks apps list",
            }
        ]
        assert res["judge_flags"] == [{"tool": "Read", "probability": 0.99, "blocked": True}]
        assert res["convenience_only"] is True
        assert rig.client.list_all() == []
        assert await _evidence(db_conn) == []  # no track, no evidence pack
    finally:
        await worker.stop()


async def _evidence(db: psycopg.AsyncConnection) -> list[dict[str, Any]]:
    cur = await db.execute(
        "SELECT source, data FROM codaf.events WHERE run_id='run_p1' AND type='evidence_pack'"
    )
    rows = await cur.fetchall()
    assert all(src == "worker" for src, _ in rows)
    return [dict(data) for _, data in rows]


async def test_a_tracked_run_records_its_evidence_pack_and_stores_it_in_the_run_folder(
    pg_dsn: str, db_conn: psycopg.AsyncConnection, tmp_path: Path
) -> None:
    await _seed(db_conn, track="connected_isv")
    rig = _Rig(tmp_path)
    rig.agent = _committing_agent(rig)
    worker = await _worker(pg_dsn, db_conn, rig, tmp_path)
    try:
        await _drive(worker)
        assert (await _run(db_conn))["state"] == "in_review"
        await asyncio.gather(*worker._evidence_tasks)
        [pack] = await _evidence(db_conn)
        assert "contents" not in pack and pack["status"] == "built"
        cur = await db_conn.execute(
            "SELECT data FROM codaf.events WHERE run_id='run_p1' AND type='evidence_files'"
        )
        [(files,)] = await cur.fetchall()
        assert len(files["contents"]) == 3
        assert pack["track"] == "connected_isv" and pack["programme"] == "PIRR"
        assert pack["pr_url"] == f"https://github.com/{REPO}/pull/7"
        assert pack["pwaf"]["overall"] == "FAIL"  # src/app.py is not a PWAF connector
        names = [f["name"] for f in pack["files"]]
        assert names == [
            "04 — acme — Integration Overview — TPS-42.md",
            "04a — acme — PWAF Validation — TPS-42.json",
            "04c — acme — User-Agent Proof — TPS-42.md",
        ]
        folder = f"/Workspace/Users/{OWNER}/.partyfact/runs/run_p1/evidence"
        assert pack["stored_in"] == folder
        assert sorted(rig.folder.written) == sorted(f"{folder}/{n}" for n in names)
        assert not list((tmp_path / "runs" / "run_p1").glob("evidence*"))  # tree removed
    finally:
        await worker.stop()


async def test_no_commits_records_no_changes_without_touching_github(
    pg_dsn: str, db_conn: psycopg.AsyncConnection, tmp_path: Path
) -> None:
    await _seed(db_conn)
    rig = _Rig(tmp_path)
    rig.agent = lambda base, branch: {
        "result.json": json.dumps({"status": "no_commits", "exit_code": 0}).encode()
    }
    worker = await _worker(pg_dsn, db_conn, rig, tmp_path)
    try:
        await _drive(worker)
        run = await _run(db_conn)
        assert run["state"] == "needs_human"
        assert run["summary"].startswith("No changes:")
        assert rig.gh.calls == []
        [res] = await _results(db_conn)
        assert res["result_status"] == "no_commits"
    finally:
        await worker.stop()


async def test_a_run_waits_queued_until_github_is_connected(
    pg_dsn: str, db_conn: psycopg.AsyncConnection, tmp_path: Path
) -> None:
    # #258: every run ends in a pull request, so no Sandbox starts while GitHub is off
    await _seed(db_conn)
    rig = _Rig(tmp_path, vault_signed_in=False)
    rig.agent = _committing_agent(rig)
    worker = await _worker(pg_dsn, db_conn, rig, tmp_path)
    try:
        assert (await worker.tick())["dispatched_runs"] == []
        run = await _run(db_conn)
        assert run["state"] == "queued" and run["base_sha"] == "HEAD"
        assert rig.client.list_all() == [] and rig.launches == []
        # Connecting releases it on the next tick
        rig.publisher.vault.set_token_for_testing("gho_test_memory_only", scopes=("repo",))
        await _drive(worker)
        assert (await _run(db_conn))["state"] == "in_review"
    finally:
        await worker.stop()


async def test_an_unreachable_origin_keeps_the_run_queued_and_says_why(
    pg_dsn: str, db_conn: psycopg.AsyncConnection, tmp_path: Path
) -> None:
    # A transient fetch failure (DNS, 5xx, timeout) must not fail an approved run for good.
    await _seed(db_conn)
    rig = _Rig(tmp_path, origin_ok=False)
    rig.agent = _committing_agent(rig)
    worker = await _worker(pg_dsn, db_conn, rig, tmp_path)
    try:
        t1 = await worker.tick()
        assert t1["dispatched_runs"] == []
        run = await _run(db_conn)
        assert run["state"] == "queued" and run["base_sha"] == "HEAD"
        assert run["summary"].startswith(f"Waiting to pin the base commit of {REPO}")
        assert rig.client.list_all() == [] and rig.launches == []
        assert worker.holds()["run_p1"].check == "base_commit"  # #302: RunView.held_reason
        # The origin comes back: the next tick pins, dispatches and clears the note.
        rig.publisher._origins._url_for = lambda r: str(rig.origin.bare)
        await _drive(worker)
        run = await _run(db_conn)
        assert run["state"] == "in_review" and run["base_sha"] == rig.origin.base
        assert run["summary"] == "Opened PR #7"
        assert worker.holds() == {}
    finally:
        await worker.stop()


async def test_a_missing_default_branch_fails_the_launch_before_any_sandbox(
    pg_dsn: str, db_conn: psycopg.AsyncConnection, tmp_path: Path
) -> None:
    await _seed(db_conn)
    await db_conn.execute(
        "UPDATE codaf.factories SET config = jsonb_set(config, '{default_branch}', '\"nope\"')"
    )
    rig = _Rig(tmp_path)
    rig.agent = _committing_agent(rig)
    worker = await _worker(pg_dsn, db_conn, rig, tmp_path)
    try:
        await worker.tick()
        run = await _run(db_conn)
        assert run["state"] == "failed"
        assert run["summary"].startswith(f"Launch failed: could not pin the base commit of {REPO}")
        assert rig.client.list_all() == [] and rig.launches == []
    finally:
        await worker.stop()


async def test_run_results_are_not_recorded_without_the_lease(
    pg_dsn: str, db_conn: psycopg.AsyncConnection, tmp_path: Path
) -> None:
    await _seed(db_conn)
    rig = _Rig(tmp_path)
    rig.agent = lambda base, branch: {
        "result.json": json.dumps({"status": "failed", "exit_code": 1}).encode()
    }
    worker = await _worker(pg_dsn, db_conn, rig, tmp_path)
    try:
        await worker.tick()
        active = next(iter(worker._active.values()))
        await db_conn.execute("UPDATE codaf.leader SET epoch = epoch + 1 WHERE id = 1")
        await worker._record_run_results(active, None, {"status": "ok"})
        assert await _results(db_conn) == []
    finally:
        await worker.stop()


async def test_an_explicit_base_sha_is_kept(
    pg_dsn: str, db_conn: psycopg.AsyncConnection, tmp_path: Path
) -> None:
    rig = _Rig(tmp_path)
    await _seed(db_conn, base_sha=rig.origin.base)
    rig.origin.advance("VALUE = 5\n")  # the default branch moved; the run keeps its base
    pinned = (await _run(db_conn))["base_sha"]
    seen: list[str] = []

    def agent(base_sha: str, branch: str) -> dict[str, bytes]:
        seen.append(base_sha)
        return {"result.json": json.dumps({"status": "failed", "exit_code": 1}).encode()}

    rig.agent = agent
    worker = await _worker(pg_dsn, db_conn, rig, tmp_path)
    try:
        await _drive(worker)
        assert seen == [pinned]
        run = await _run(db_conn)
        assert run["state"] == "needs_human" and run["base_sha"] == pinned
        [res] = await _results(db_conn)
        assert res["result_status"] == "failed" and res["exit_code"] == 1
    finally:
        await worker.stop()


async def test_a_stalled_evidence_build_never_holds_up_reconcile_and_its_failure_is_shown(
    pg_dsn: str, db_conn: psycopg.AsyncConnection, tmp_path: Path, monkeypatch: Any
) -> None:
    import codaf.worker.loop as loop_mod
    from codaf.source_tree.tree import EvidenceTreeError

    release = asyncio.Event()

    async def _stalled(*_a: object) -> dict[str, Any]:
        await release.wait()
        raise EvidenceTreeError("evidence build timed out after 120 s")

    monkeypatch.setattr(loop_mod, "_build_evidence_pack", _stalled)
    await _seed(db_conn, track="mcpm")
    rig = _Rig(tmp_path)
    rig.agent = _committing_agent(rig)
    worker = await _worker(pg_dsn, db_conn, rig, tmp_path)
    try:
        await _drive(worker)  # returns while the build is still stuck
        assert (await _run(db_conn))["state"] == "in_review"
        assert await _evidence(db_conn) == [] and len(worker._evidence_tasks) == 1
        release.set()
        await asyncio.gather(*worker._evidence_tasks)
        [pack] = await _evidence(db_conn)
        assert pack["status"] == "failed" and "timed out" in pack["reason"]
        assert rig.folder.written == {}
    finally:
        release.set()
        await worker.stop()


async def test_stopping_the_worker_mid_build_records_the_pack_as_interrupted(
    pg_dsn: str, db_conn: psycopg.AsyncConnection, tmp_path: Path, monkeypatch: Any
) -> None:
    import codaf.worker.loop as loop_mod

    started = asyncio.Event()

    async def _forever(*_a: object) -> dict[str, Any]:
        started.set()
        await asyncio.Event().wait()
        raise AssertionError("unreachable")

    monkeypatch.setattr(loop_mod, "_build_evidence_pack", _forever)
    await _seed(db_conn, track="mcpm")
    rig = _Rig(tmp_path)
    rig.agent = _committing_agent(rig)
    worker = await _worker(pg_dsn, db_conn, rig, tmp_path)
    await _drive(worker)
    await asyncio.wait_for(started.wait(), 5)
    await worker.stop()
    [pack] = await _evidence(db_conn)
    assert pack["status"] == "failed" and pack["reason"].startswith("interrupted")
