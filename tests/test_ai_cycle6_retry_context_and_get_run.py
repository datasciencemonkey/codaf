"""TDD tests for Issue #71: bounded report.json, retry failure context, get_run tool & SKILL.md."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import httpx2
import psycopg

from codaf.a2ui.engine import A2UIEngine
from codaf.db.migrations import run_migrations
from codaf.db.repos import FactoryConfig, RunEventRepo
from codaf.execution.artifacts import safe_read_run_report
from codaf.execution.compiler import RunBundleCompiler
from codaf.execution.wrapper import run_foreground_wrapper
from codaf.llm.orchestrator import (
    BOUNDED_TOOL_NAMES,
    DEFAULT_ORCHESTRATOR_MODEL,
    AnthropicOrchestrator,
)
from codaf.protocols import FakeCredentialBroker


async def test_wrapper_writes_bounded_untrusted_report_json_and_compiler_injects_retry_context(
    tmp_path: Path,
) -> None:
    # Set up tiny git repo for wrapper test
    repo = tmp_path / "repo"
    repo.mkdir()
    git_env = {
        "PATH": "/usr/bin:/bin:/usr/local/bin",
        "HOME": str(repo),
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_AUTHOR_NAME": "Test",
        "GIT_AUTHOR_EMAIL": "t@example.com",
        "GIT_COMMITTER_NAME": "Test",
        "GIT_COMMITTER_EMAIL": "t@example.com",
    }
    git_bin = shutil.which("git") or "/usr/bin/git"
    subprocess.run([git_bin, "init", "-b", "main"], cwd=repo, env=git_env, check=True)  # noqa: S603
    (repo / "README.md").write_text("hi\n", encoding="utf-8")
    subprocess.run([git_bin, "add", "."], cwd=repo, env=git_env, check=True)  # noqa: S603
    subprocess.run([git_bin, "commit", "-m", "init"], cwd=repo, env=git_env, check=True)  # noqa: S603
    base_sha = subprocess.check_output(  # noqa: S603
        [git_bin, "rev-parse", "HEAD"], cwd=repo, env=git_env, text=True
    ).strip()
    subprocess.run([git_bin, "checkout", "-b", "codaf/t1"], cwd=repo, env=git_env, check=True)  # noqa: S603

    harness = tmp_path / "harness.py"
    harness.write_text(
        'import pathlib, subprocess, sys\n'
        'pathlib.Path("app.py").write_text("x = 1\\n")\n'
        'subprocess.run(["git", "add", "app.py"], check=True)\n'
        'subprocess.run(["git", "commit", "-m", "add app"], check=True)\n'
        'print(\'{"type":"summary","text":"Implemented app.py"}\', flush=True)\n',
        encoding="utf-8",
    )
    run_dir = tmp_path / "run_folder"
    rc = await run_foreground_wrapper(
        work_dir=repo,
        run_folder=run_dir,
        base_sha=base_sha,
        branch="codaf/t1",
        harness_argv=[sys.executable, str(harness)],
    )
    assert rc == 0
    assert (run_dir / "report.json").exists()
    assert (run_dir / "result.json").exists()
    report = safe_read_run_report(run_dir, allowed_root=tmp_path)
    assert report is not None
    assert report["status"] == "ok"
    assert report["commit_count"] == 1
    assert "app.py" in report["changed_files"]

    # Compiler injects bounded delimited previous-attempt failure context
    bundle_dir = tmp_path / "bundle"
    RunBundleCompiler().compile(
        dest_dir=bundle_dir,
        run_id="run-attempt-2",
        factory_id="f1",
        factory_config=FactoryConfig(intent="Build app", repo="org/repo"),
        issue_number=7,
        branch="codaf/i7",
        base_sha=base_sha,
        approved_title="Fix test",
        approved_body="Fix failing pytest",
        preferences_prompt="",
        parent_run_id="run-attempt-1",
        previous_attempt_context={
            "exit_code": 1,
            "summary": "BundleChecker rejected forbidden path .github/ci.yml",
            "report": {"changed_files": [".github/ci.yml"], "huge": "A" * 5000},
        },
    )
    instr = (bundle_dir / "instructions.md").read_text(encoding="utf-8")
    assert "<<<BEGIN_PREVIOUS_ATTEMPT>>>" in instr
    assert "<<<END_PREVIOUS_ATTEMPT>>>" in instr
    assert "run-attempt-1" in instr
    assert "BundleChecker rejected" in instr
    # Strictly bounded — 5000 'A's must be capped!
    assert "A" * 2500 not in instr


async def test_orchestrator_get_run_tool_and_skill_md_playbooks(
    db_conn: psycopg.AsyncConnection,
) -> None:
    assert "get_run" in BOUNDED_TOOL_NAMES
    await run_migrations(db_conn)
    await RunEventRepo(db_conn).create_run(
        run_id="run-inspect-99",
        team_id="t1",
        launched_by="owner-42",
        factory_id="f1",
        issue_number=12,
        target="sandbox",
        base_sha="abc123",
    )
    await db_conn.execute(
        """
        UPDATE codaf.runs
        SET state = 'needs_human',
            exit_code = 1,
            summary = 'Tests failed in test_auth.py',
            report_json = %s::jsonb
        WHERE run_id = 'run-inspect-99'
        """,
        (json.dumps({"changed_files": ["backend/auth.py"], "commit_count": 1}),),
    )

    seen_msgs: list[dict] = []

    def handler(req: httpx2.Request) -> httpx2.Response:
        body = json.loads(req.content.decode("utf-8"))
        seen_msgs.append(body)
        if len(seen_msgs) == 1:
            return httpx2.Response(
                200,
                json={
                    "id": "m1",
                    "type": "message",
                    "role": "assistant",
                    "model": DEFAULT_ORCHESTRATOR_MODEL,
                    "content": [
                        {
                            "type": "tool_use",
                            "id": "tu_get",
                            "name": "get_run",
                            "input": {"run_id": "run-inspect-99"},
                        }
                    ],
                    "stop_reason": "tool_use",
                    "stop_sequence": None,
                    "usage": {"input_tokens": 50, "output_tokens": 20},
                },
            )
        return httpx2.Response(
            200,
            json={
                "id": "m2",
                "type": "message",
                "role": "assistant",
                "model": DEFAULT_ORCHESTRATOR_MODEL,
                "content": [{"type": "text", "text": "Run failed in test_auth.py."}],
                "stop_reason": "end_turn",
                "stop_sequence": None,
                "usage": {"input_tokens": 90, "output_tokens": 15},
            },
        )

    orch = AnthropicOrchestrator(
        conn=db_conn,
        workspace_host="https://ws.cloud.databricks.com",
        a2ui_engine=A2UIEngine(workspace_host="ws.cloud.databricks.com"),
        broker=FakeCredentialBroker(),
        transport=httpx2.MockTransport(handler),
    )
    try:
        res = await orch.run_turn(
            owner_user="owner-42",
            mode="ask_genie",
            prompt="Why did run-inspect-99 fail?",
            obo_token="obo-1",
        )
        assert res.outcome == "ok"
        tool_result_str = json.dumps(seen_msgs[1]["messages"])
        assert "Tests failed in test_auth.py" in tool_result_str
        assert "backend/auth.py" in tool_result_str
    finally:
        await orch.aclose()

    skill_text = Path("skills/codaf/SKILL.md").read_text(encoding="utf-8")
    assert "--after" in skill_text and "--wait" in skill_text and "--stream" in skill_text
    assert "awaiting_input" in skill_text and "needs_human" in skill_text
