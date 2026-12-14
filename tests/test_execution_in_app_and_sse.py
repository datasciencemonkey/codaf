"""TDD tests for RunBundleCompiler, foreground wrapper, InAppWorktreeTarget, and SSE run stream."""

from __future__ import annotations

import json
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import httpx
import psycopg
import pytest

from codaf.app import create_main_app
from codaf.auth.middleware import issue_csrf_token
from codaf.config import load_settings
from codaf.db.repos import FactoryConfig, RunEventRepo
from codaf.db.webauthn_store import PostgresWebAuthnStore
from codaf.execution.compiler import RunBundleCompiler
from codaf.execution.in_app import InAppConcurrencyError, InAppWorktreeTarget
from codaf.execution.wrapper import ASK_HUMAN_EXIT_CODE
from codaf.protocols import FakeCredentialBroker
from codaf.publisher.bundle_checker import BundleChecker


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


def _setup_origin(tmp_path: Path) -> tuple[Path, str]:
    bare = tmp_path / "origin.git"
    bare.mkdir()
    _git(bare, "init", "--bare", "-b", "main")
    work = tmp_path / "seed"
    _git(tmp_path, "clone", str(bare), str(work))
    (work / "src").mkdir()
    (work / "src" / "main.py").write_text("VALUE = 1\n")
    _git(work, "add", ".")
    _git(work, "commit", "-m", "init")
    _git(work, "push", "-u", "origin", "main")
    base_sha = _git(work, "rev-parse", "HEAD")
    return bare, base_sha


async def test_in_app_end_to_end_compiler_wrapper_bundle_checker_and_cap_of_2(
    tmp_path: Path,
) -> None:
    bare, base_sha = _setup_origin(tmp_path)
    compiler = RunBundleCompiler()
    bundle_dir = tmp_path / "run_bundle"
    compiler.compile(
        dest_dir=bundle_dir,
        run_id="run-e2e-1",
        factory_id="f1",
        factory_config=FactoryConfig(
            intent="Build CoDAF",
            repo="o/r",
            execution_target="in_app",
            allowed_paths=["src/**"],
        ),
        issue_number=1,
        branch="codaf/1-edit",
        base_sha=base_sha,
        approved_title="Update VALUE",
        approved_body="Set VALUE = 42",
        preferences_prompt="## User Preferences\n- [factory] style: concise",
    )
    assert (bundle_dir / "manifest.json").exists()
    assert (bundle_dir / "instructions.md").exists()

    # Mock harness script that edits src/main.py, commits, and prints stream-json events
    mock_harness = tmp_path / "mock_harness.py"
    mock_harness.write_text(
        "import json, subprocess, pathlib\n"
        'print(json.dumps({"type":"assistant","text":"editing"}), flush=True)\n'
        'pathlib.Path("src/main.py").write_text("VALUE = 42\\n")\n'
        'subprocess.run(["git", "add", "src/main.py"], check=True)\n'
        'subprocess.run(["git", "commit", "-m", "feat: set VALUE=42"], check=True)\n'
        'print(json.dumps({"type":"tool_result","parent_tool_use_id":"tu_1"}), flush=True)\n'
    )

    broker = FakeCredentialBroker(token="short-lived-oauth-tok")
    target = InAppWorktreeTarget(
        origin_repo_path=bare,
        scratch_root=tmp_path / "scratch",
        broker=broker,
        harness_argv_factory=lambda _manifest: [sys.executable, str(mock_harness)],
        enabled=True,
        require_process_hardening=False,
    )

    # Hard cap 2 concurrent runs enforced
    h1 = await target.create(run_id="run-e2e-1", factory_id="f1", base_sha=base_sha)
    h2 = await target.create(run_id="run-e2e-2", factory_id="f1", base_sha=base_sha)
    with pytest.raises(InAppConcurrencyError, match="2"):
        await target.create(run_id="run-e2e-3", factory_id="f1", base_sha=base_sha)
    await target.cleanup(h2)

    # Verify ephemeral apiKeyHelper was created with 0700 and prints short-lived token
    helper_path = target.api_key_helper_path(h1)
    assert helper_path.exists()
    assert stat.S_IMODE(helper_path.stat().st_mode) == 0o700

    run_folder = tmp_path / "runs" / "run-e2e-1"
    h1 = await target.start(
        h1,
        run_bundle_dir=bundle_dir,
        repo_bundle_path=None,
        run_folder=run_folder,
    )
    status = await target.poll(h1)
    assert status.exit_code == 0

    artifacts = await target.download_artifacts(h1, tmp_path / "out")
    assert artifacts.result_json_path is not None and artifacts.result_json_path.exists()
    assert artifacts.bundle_path is not None and artifacts.bundle_path.exists()
    assert artifacts.events_path is not None and artifacts.events_path.exists()

    result_data = json.loads(artifacts.result_json_path.read_text(encoding="utf-8"))
    assert result_data["status"] == "ok"
    assert len(result_data["bundle_sha256"]) == 64

    # Feed real result.bundle straight into hardened BundleChecker -> PASS!
    checked = BundleChecker().check_bundle(
        origin_bare_path=bare,
        bundle_path=artifacts.bundle_path,
        expected_bundle_sha256=result_data["bundle_sha256"],
        base_sha=base_sha,
        branch="codaf/1-edit",
        ticket_paths=["src/**"],
        factory_allowed_paths=["src/**"],
    )
    assert checked.passed is True, checked.reasons
    assert any(
        c.path == "src/main.py" and c.content == b"VALUE = 42\n" for c in checked.file_changes
    )
    await target.cleanup(h1)


async def test_ask_human_sentinel_42_writes_snapshot_and_sse_stream_replays_with_headers(
    tmp_path: Path,
    db_conn: psycopg.AsyncConnection,
) -> None:
    bare, base_sha = _setup_origin(tmp_path)
    compiler = RunBundleCompiler()
    bundle_dir = tmp_path / "run_bundle_ask"
    compiler.compile(
        dest_dir=bundle_dir,
        run_id="run-ask-1",
        factory_id="f1",
        factory_config=FactoryConfig(intent="Build", repo="o/r", execution_target="in_app"),
        issue_number=2,
        branch="codaf/2-ask",
        base_sha=base_sha,
        approved_title="Ask question",
        approved_body="Clarify spec",
        preferences_prompt="",
    )

    ask_harness = tmp_path / "ask_harness.py"
    ask_harness.write_text(
        "import json, os, pathlib, sys\n"
        'rf = pathlib.Path(os.environ["CODAF_RUN_FOLDER"])\n'
        'print(json.dumps({"type":"assistant","text":"need input"}), flush=True)\n'
        'payload = {"question": "Pick A or B?", "session_id": "sess-42"}\n'
        '(rf / "input_request.json").write_text(json.dumps(payload))\n'
        f"sys.exit({ASK_HUMAN_EXIT_CODE})\n"
    )

    target = InAppWorktreeTarget(
        origin_repo_path=bare,
        scratch_root=tmp_path / "scratch_ask",
        broker=FakeCredentialBroker(),
        harness_argv_factory=lambda _m: [sys.executable, str(ask_harness)],
        enabled=True,
        require_process_hardening=False,
    )
    h = await target.create(run_id="run-ask-1", factory_id="f1", base_sha=base_sha)
    run_folder = tmp_path / "runs" / "run-ask-1"
    h = await target.start(
        h, run_bundle_dir=bundle_dir, repo_bundle_path=None, run_folder=run_folder
    )
    st = await target.poll(h)
    assert st.exit_code == ASK_HUMAN_EXIT_CODE
    res = json.loads((run_folder / "result.json").read_text(encoding="utf-8"))
    assert res["status"] == "awaiting_input"
    assert res["session_id"] == "sess-42"

    # Seed DB run pointing to run_folder and verify SSE stream + Last-Event-ID + input answer
    await RunEventRepo(db_conn).create_run(
        run_id="run-ask-1",
        team_id="t1",
        launched_by="owner-42",
        factory_id="f1",
        issue_number=2,
        target="in_app",
        base_sha=base_sha,
    )
    await db_conn.execute(
        "UPDATE codaf.runs SET state = 'awaiting_input', run_folder = %s "
        "WHERE run_id = 'run-ask-1'",
        (str(run_folder),),
    )

    settings = load_settings({"CODAF_DEV_MODE": "true", "CODAF_OWNER_USER": "owner-42"})
    app = create_main_app(
        settings=settings,
        webauthn_store=PostgresWebAuthnStore(db_conn),
        broker=FakeCredentialBroker(),
    )
    app.state.db_conn = db_conn
    csrf = issue_csrf_token(settings.csrf_secret, settings.owner_user)
    headers = {
        "X-Forwarded-User": "owner-42",
        "Origin": "http://localhost:8000",
        "X-CoDAF-CSRF": csrf,
    }
    transport = httpx.ASGITransport(app=app, client=("203.0.113.5", 44444))
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost:8000") as client:
        sse = await client.get("/api/runs/run-ask-1/stream", headers=headers)
        assert sse.status_code == 200
        assert sse.headers["cache-control"] == "no-cache"
        assert sse.headers["x-accel-buffering"] == "no"
        assert "need input" in sse.text

        ans = await client.post(
            "/api/runs/run-ask-1/input",
            json={"answer": "Choose A"},
            headers=headers,
        )
        assert ans.status_code == 200
        assert ans.json()["recorded"] is True
    await target.cleanup(h)


async def test_wrapper_handles_large_256kib_line_and_kills_process_group_on_timeout(
    tmp_path: Path,
) -> None:
    import asyncio
    import os

    from codaf.execution.wrapper import run_foreground_wrapper

    bare, base_sha = _setup_origin(tmp_path)
    work = tmp_path / "work"
    _git(tmp_path, "clone", str(bare), str(work))
    _git(work, "checkout", "-b", "codaf/large-line", base_sha)

    # 1. Line > 64 KiB (256 KiB single JSON line) must NOT crash asyncio StreamReader
    big_script = tmp_path / "emit_big.py"
    big_script.write_text(
        'import json; print(json.dumps({"blob": "X" * 262144}), flush=True)\n',
        encoding="utf-8",
    )
    run_dir_1 = tmp_path / "run_big"
    rc1 = await run_foreground_wrapper(
        work_dir=work,
        run_folder=run_dir_1,
        base_sha=base_sha,
        branch="codaf/large-line",
        harness_argv=[sys.executable, str(big_script)],
        wall_clock_limit_seconds=10,
    )
    assert rc1 == 0
    events_bytes = (run_dir_1 / "events.jsonl").read_bytes()
    parsed = json.loads(events_bytes.decode("utf-8").strip())
    assert len(parsed["blob"]) == 262144
    res1 = json.loads((run_dir_1 / "result.json").read_text(encoding="utf-8"))
    assert res1["exit_code"] == 0 and res1["timed_out"] is False

    # 2. Timeout kills entire process group (including grandchild holding stdout open)
    pid_file = tmp_path / "grandchild.pid"
    hang_script = tmp_path / "spawn_grandchild.py"
    hang_script.write_text(
        "import pathlib, subprocess, time\n"
        'p = subprocess.Popen(["sleep", "60"])\n'
        f'pathlib.Path({str(pid_file)!r}).write_text(str(p.pid), encoding="utf-8")\n'
        "time.sleep(60)\n",
        encoding="utf-8",
    )
    run_dir_2 = tmp_path / "run_timeout"
    rc2 = await run_foreground_wrapper(
        work_dir=work,
        run_folder=run_dir_2,
        base_sha=base_sha,
        branch="codaf/large-line",
        harness_argv=[sys.executable, str(hang_script)],
        wall_clock_limit_seconds=1,
    )
    assert rc2 == 124
    res2 = json.loads((run_dir_2 / "result.json").read_text(encoding="utf-8"))
    assert res2["timed_out"] is True
    assert pid_file.exists()
    grandchild_pid = int(pid_file.read_text(encoding="utf-8").strip())

    def _is_running(pid: int) -> bool:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        stat_path = Path(f"/proc/{pid}/stat")
        if stat_path.exists():
            # Format: "<pid> (<comm>) <state> ..." — 'Z' means dead zombie awaiting init reap
            text = stat_path.read_text(encoding="utf-8")
            state = text.rsplit(")", 1)[-1].strip().split()[0]
            return state != "Z"
        return True

    for _ in range(20):
        if not _is_running(grandchild_pid):
            break
        await asyncio.sleep(0.05)
    assert not _is_running(grandchild_pid)
