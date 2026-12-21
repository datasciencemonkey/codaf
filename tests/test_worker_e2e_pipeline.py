"""TDD tests for the compiled run bundle and the standalone codaf_wrapper CLI (#55, #65).

The worker loop (Gate -> Sandbox -> BundleChecker -> publish) is `test_worker_publish_145.py`.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from codaf.db.repos import FactoryConfig
from codaf.execution.codaf_wrapper import main as wrapper_cli_main
from codaf.execution.compiler import RunBundleCompiler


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


def test_compiled_bundle_carries_skills_paths_ask_protocol_and_http_mcp_config(
    tmp_path: Path,
) -> None:
    bundle_dir = tmp_path / "bundle"
    RunBundleCompiler().compile(
        dest_dir=bundle_dir,
        run_id="run-e2e-55",
        factory_id="f-e2e",
        factory_config=FactoryConfig(
            intent="Deliver verified Python fixes",
            repo="datasciencemonkey/codaf",
            allowed_paths=["src/**"],
            skills=["superpowers", "tdd"],
            mcp_services=["system.ai.genie_one_mcp"],
        ),
        issue_number=55,
        branch="codaf/55-run-e2e-55",
        base_sha="0" * 40,
        approved_title="Bump VALUE to 99",
        approved_body="Ship #55",
        preferences_prompt="",
        workspace_host="https://ws.cloud.databricks.com",
    )
    instr_text = (bundle_dir / "instructions.md").read_text(encoding="utf-8")
    assert "superpowers" in instr_text
    assert "input_request.json" in instr_text
    # #239: claude no longer loads the repo's CLAUDE.md / AGENTS.md as memory
    assert "`CLAUDE.md` or `AGENTS.md`" in instr_text
    assert "src/**" in instr_text
    mcp_cfg = json.loads((bundle_dir / "mcp.json").read_text(encoding="utf-8"))
    assert mcp_cfg["mcpServers"]["system.ai.genie_one_mcp"]["type"] == "http"
    assert mcp_cfg["mcpServers"]["system.ai.genie_one_mcp"]["url"].startswith(
        "https://ws.cloud.databricks.com/ai-gateway/mcp-services/"
    )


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
