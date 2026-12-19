"""E2E TDD tests for full fenced Gate -> Execute -> BundleChecker -> Publish worker (#55, #65)."""

from __future__ import annotations

import asyncio
import json
import shutil
import subprocess
import sys
from pathlib import Path

import httpx
import psycopg
import pytest

from codaf.db.leader import WORKER_ADVISORY_LOCK_KEY, PostgresLeaderLease
from codaf.db.repos import FactoryConfig, FactoryRepo, IntakeRepo, RunEventRepo
from codaf.execution.codaf_wrapper import main as wrapper_cli_main
from codaf.execution.compiler import RunBundleCompiler
from codaf.execution.in_app import InAppWorktreeTarget
from codaf.github.client import GitHubClient
from codaf.github.vault import GitHubTokenVault
from codaf.protocols import FakeCredentialBroker
from codaf.publisher.github_publisher import GitHubPublisher
from codaf.worker.loop import FactoryWorker


def _git(cwd: Path, *args: str) -> str:
    git_bin = shutil.which("git") or "/usr/bin/git"
    res = subprocess.run(  # noqa: S603
        [git_bin, *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
        env={
            "PATH": "/usr/bin:/bin:/usr/local/bin",
            "HOME": str(cwd),
            "GIT_CONFIG_GLOBAL": "/dev/null",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_AUTHOR_NAME": "Test Dev",
            "GIT_AUTHOR_EMAIL": "dev@example.com",
            "GIT_COMMITTER_NAME": "Test Dev",
            "GIT_COMMITTER_EMAIL": "dev@example.com",
        },
    )
    return res.stdout.strip()


def _init_origin(tmp_path: Path) -> tuple[Path, str]:
    bare = tmp_path / "origin.git"
    bare.mkdir()
    _git(bare, "init", "--bare", "-b", "main")
    work = tmp_path / "seed"
    _git(tmp_path, "clone", str(bare), str(work))
    (work / "src").mkdir()
    (work / "src" / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    _git(work, "add", ".")
    _git(work, "commit", "-m", "init")
    _git(work, "push", "-u", "origin", "main")
    return bare, _git(work, "rev-parse", "HEAD")


async def test_fenced_worker_full_e2e_queued_to_in_review_with_single_pr_create(
    pg_dsn: str,
    db_conn: psycopg.AsyncConnection,
    tmp_path: Path,
) -> None:
    bare, base_sha = _init_origin(tmp_path)

    # Seed factory, approved ticket, intake item, and queued run
    await FactoryRepo(db_conn).upsert_factory(
        factory_id="f-e2e",
        team_id="t1",
        launched_by="owner-42",
        owner="owner-42",
        name="E2E Factory",
        config=FactoryConfig(
            intent="Deliver verified Python fixes",
            repo="datasciencemonkey/codaf",
            default_branch="main",
            execution_target="in_app",
            allowed_paths=["src/**"],
            skills=["superpowers", "tdd"],
            mcp_services=["system.ai.genie_one_mcp"],
        ),
    )
    await db_conn.execute(
        """
        INSERT INTO codaf.tickets
          (factory_id, issue_number, team_id, launched_by, title, body_hash,
           paths, depends_on, est_usd, approved_by, approved_at,
           approved_body_hash, approved_paths, approved_depends_on, gate_state)
        VALUES ('f-e2e', 55, 't1', 'owner-42', 'Bump VALUE to 99', 'h55',
                ARRAY['src/**'], '{}', 3.00, 'owner-42', NOW(),
                'h55', ARRAY['src/**'], '{}', 'approved')
        """
    )
    intake_id = await IntakeRepo(db_conn).enqueue(
        team_id="t1",
        launched_by="owner-42",
        factory_id="f-e2e",
        source="chat",
        body="Ship #55",
    )
    await RunEventRepo(db_conn).create_run(
        run_id="run-e2e-55",
        team_id="t1",
        launched_by="owner-42",
        factory_id="f-e2e",
        issue_number=55,
        target="in_app",
        base_sha=base_sha,
    )

    # Real harness script verifying instructions.md & mcp.json were compiled properly
    harness_script = tmp_path / "agent_harness.py"
    harness_script.write_text(
        "import json, pathlib, subprocess\n"
        'print(json.dumps({"type":"assistant","text":"Applying change"}), flush=True)\n'
        'pathlib.Path("src/app.py").write_text("VALUE = 99\\n", encoding="utf-8")\n'
        'subprocess.run(["git", "add", "src/app.py"], check=True)\n'
        'subprocess.run(["git", "commit", "-m", "feat: bump VALUE to 99"], check=True)\n',
        encoding="utf-8",
    )

    # Mock GitHub Git Data API & PR create counting exact PR creations
    pr_creates = 0

    def gh_handler(request: httpx.Request) -> httpx.Response:
        nonlocal pr_creates
        path = request.url.path
        if request.method == "GET" and path.endswith(f"/git/commits/{base_sha}"):
            return httpx.Response(200, json={"tree": {"sha": "tree-base"}})
        if request.method == "POST" and path.endswith("/git/blobs"):
            return httpx.Response(201, json={"sha": "blob-1"})
        if request.method == "POST" and path.endswith("/git/trees"):
            return httpx.Response(201, json={"sha": "tree-new"})
        if request.method == "POST" and path.endswith("/git/commits"):
            return httpx.Response(201, json={"sha": "commit-new"})
        if request.method == "GET" and "/git/ref/heads/" in path:
            return httpx.Response(404, json={"message": "Not Found"})
        if request.method == "POST" and path.endswith("/git/refs"):
            return httpx.Response(201, json={"ref": "refs/heads/codaf/55-run-e2e-55"})
        if request.method == "GET" and path.endswith("/pulls"):
            return httpx.Response(200, json=[])
        if request.method == "POST" and path.endswith("/pulls"):
            pr_creates += 1
            return httpx.Response(
                201,
                json={
                    "number": 77,
                    "html_url": "https://github.com/datasciencemonkey/codaf/pull/77",
                },
            )
        raise AssertionError(f"Unexpected GitHub call: {request.method} {path}")

    vault = GitHubTokenVault(client_id="codaf")
    vault.set_token_for_testing("gho_e2e_mem_only", scopes=("repo",))
    gh_client = GitHubClient(vault, transport=httpx.MockTransport(gh_handler))
    publisher = GitHubPublisher(gh=gh_client)

    broker = FakeCredentialBroker(token="short-lived-oauth", remaining_ttl_seconds=25000)
    target = InAppWorktreeTarget(
        origin_repo_path=bare,
        scratch_root=tmp_path / "scratch",
        broker=broker,
        harness_argv_factory=lambda _m: [sys.executable, str(harness_script)],
        enabled=True,
        require_process_hardening=False,
    )

    runs_root = tmp_path / "runs"
    worker = FactoryWorker(
        conn=db_conn,
        lease=PostgresLeaderLease(pg_dsn),
        broker=broker,
        runs_root=runs_root,
        target_resolver=lambda _fid, _fac: target,
        publisher=publisher,
        origin_repo_resolver=lambda _fid, _info: bare,
        workspace_host="https://ws.cloud.databricks.com",
    )
    await worker.start_leader(WORKER_ADVISORY_LOCK_KEY)
    try:
        # Tick 1: claims intake, passes 6-check Gate, compiles bundle, dispatches run!
        t1 = await worker.tick()
        assert intake_id in t1["claimed_intake"]
        assert "run-e2e-55" in t1["dispatched_runs"]

        # Verify compiled instructions.md & harness-valid HTTP mcp.json
        bundle_dir = runs_root / "run-e2e-55" / "bundle"
        instr_text = (bundle_dir / "instructions.md").read_text(encoding="utf-8")
        assert "superpowers" in instr_text
        assert "input_request.json" in instr_text
        assert "src/**" in instr_text
        mcp_cfg = json.loads((bundle_dir / "mcp.json").read_text(encoding="utf-8"))
        assert mcp_cfg["mcpServers"]["system.ai.genie_one_mcp"]["type"] == "http"
        assert mcp_cfg["mcpServers"]["system.ai.genie_one_mcp"]["url"].startswith(
            "https://ws.cloud.databricks.com/ai-gateway/mcp-services/"
        )

        # Wait for the background target task to finish and wake worker
        await asyncio.wait_for(worker.wake_event.wait(), timeout=10.0)

        # Tick 2: downloads artifacts, runs BundleChecker + GitHubPublisher -> in_review!
        t2 = await worker.tick()
        assert any(
            r["run_id"] == "run-e2e-55" and r["state"] == "in_review" and r["pr_number"] == 77
            for r in t2["reconciled_runs"]
        )

        # Tick 3 (idempotent replay): zero duplicate PR creates!
        t3 = await worker.tick()
        assert t3["reconciled_runs"] == []
        assert pr_creates == 1

        cur = await db_conn.execute(
            "SELECT state, pr_number, pr_url FROM codaf.runs WHERE run_id = 'run-e2e-55'"
        )
        row = await cur.fetchone()
        assert row == (
            "in_review",
            77,
            "https://github.com/datasciencemonkey/codaf/pull/77",
        )
    finally:
        await worker.stop()


def test_standalone_codaf_wrapper_cli_produces_bundle_and_result_json(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # #140: the wrapper gates every launch on the Sandbox hardening; a local test opts out.
    monkeypatch.setenv("CODAF_WRAPPER_ALLOW_UNHARDENED", "1")
    bare, base_sha = _init_origin(tmp_path)
    work = tmp_path / "work"
    _git(tmp_path, "clone", str(bare), str(work))
    _git(work, "checkout", "-b", "codaf/cli-wrap", base_sha)

    harness = tmp_path / "mini_harness.py"
    harness.write_text(
        "import pathlib, subprocess\n"
        'print("wrapper-ok", flush=True)\n'
        'pathlib.Path("src/app.py").write_text("VALUE = 7\\n", encoding="utf-8")\n'
        'subprocess.run(["git", "add", "src/app.py"], check=True)\n'
        'subprocess.run(["git", "commit", "-m", "feat: set 7"], check=True)\n',
        encoding="utf-8",
    )

    bundle_dir = tmp_path / "compiled"
    manifest = RunBundleCompiler().compile(
        dest_dir=bundle_dir,
        run_id="run-cli-1",
        factory_id="f1",
        factory_config=FactoryConfig(intent="Test wrapper", repo="o/r"),
        issue_number=1,
        branch="codaf/cli-wrap",
        base_sha=base_sha,
        approved_title="Test",
        approved_body="Body",
        preferences_prompt="",
    )
    manifest["harness_argv"] = [sys.executable, str(harness)]
    (bundle_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

    rc = wrapper_cli_main(
        ["--manifest", str(bundle_dir / "manifest.json"), "--work-dir", str(work)]
    )
    assert rc == 0
    out_dir = bundle_dir / "run_out"
    res = json.loads((out_dir / "result.json").read_text(encoding="utf-8"))
    assert res["status"] == "ok"
    assert len(res["bundle_sha256"]) == 64
    assert (out_dir / "result.bundle").exists()
    assert "wrapper-ok" in (out_dir / "events.jsonl").read_text(encoding="utf-8")
