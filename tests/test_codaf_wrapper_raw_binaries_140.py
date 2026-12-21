"""TDD (#140): the Sandbox wrapper launches the raw agent binaries with the §7.3 recipes."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from codaf.execution import codaf_wrapper, omni
from codaf.execution.worker_bootstrap import files
from codaf.interfaces.worker import (
    AGENT_BINARIES,
    BOOTSTRAP_SENTINEL_PATH,
    CLAUDE_MANAGED_SETTINGS_DROPIN,
    CLAUDE_SKILLS_PLUGIN_DIR,
    CODEX_REQUIREMENTS_PATH,
    AgentHarness,
)


def test_wrapper_constants_match_the_interfaces() -> None:
    # The wrapper is uploaded alone (stdlib only), so it repeats these values.
    assert codaf_wrapper.CLAUDE_BINARY == AGENT_BINARIES[AgentHarness.CLAUDE]
    assert codaf_wrapper.CODEX_BINARY == AGENT_BINARIES[AgentHarness.CODEX]
    assert codaf_wrapper.INSTALLED_MANIFEST == files.INSTALLED_MANIFEST_PATH
    assert codaf_wrapper.HARDENING_FILES == (
        BOOTSTRAP_SENTINEL_PATH,
        files.INSTALLED_MANIFEST_PATH,
        CLAUDE_MANAGED_SETTINGS_DROPIN,
        CODEX_REQUIREMENTS_PATH,
    )
    assert codaf_wrapper.CODEX_HOME_DIRNAME == files.CODEX_HOME_RELATIVE
    assert codaf_wrapper.CLAUDE_SKILLS_PLUGIN_DIR == CLAUDE_SKILLS_PLUGIN_DIR
    assert codaf_wrapper.OMNI_SESSION_HANDOFF_FILE == omni.SESSION_HANDOFF_FILE  # #253


def test_claude_argv_uses_the_raw_binary_and_stream_json() -> None:
    argv = codaf_wrapper.build_harness_argv({"harness": "claude"}, "do the task")
    # #239: like the omni session, only managed settings load (no user, project or local
    # settings) and no MCP server from a repo's .mcp.json (verified live,
    # project-knowhow/headless-isolation-239.md).
    assert argv == [
        "/usr/local/libexec/claude",
        "-p",
        "do the task",
        "--output-format",
        "stream-json",
        "--verbose",
        "--setting-sources=",
        "--strict-mcp-config",
        # the worker skills, which --setting-sources= no longer loads from ~/.claude/skills
        "--plugin-dir",
        "/home/sandbox-agent/.pf-skills-plugin",
        "--permission-mode",
        "bypassPermissions",
    ]


def test_codex_argv_uses_the_raw_binary_and_pinned_model() -> None:
    argv = codaf_wrapper.build_harness_argv({"harness": "codex"}, "do the task")
    assert argv == [
        "/usr/local/libexec/codex-package/bin/codex",
        "exec",
        "--json",
        "--skip-git-repo-check",
        "-s",
        "danger-full-access",
        "-m",
        "system.ai.gpt-5-6-sol",
        "-c",
        'approval_policy="never"',
        "do the task",
    ]


def test_codex_model_can_be_pinned_by_the_manifest_but_must_be_a_plain_name() -> None:
    argv = codaf_wrapper.build_harness_argv(
        {"harness": "codex", "model": "system.ai.gpt-6"}, "x"
    )
    assert argv[argv.index("-m") + 1] == "system.ai.gpt-6"
    argv = codaf_wrapper.build_harness_argv({"harness": "codex", "model": "-c evil"}, "x")
    assert argv[argv.index("-m") + 1] == "system.ai.gpt-5-6-sol"


def test_agent_env_keeps_the_real_home_and_sets_codex_home(tmp_path: Path) -> None:
    env = codaf_wrapper.agent_env(tmp_path / "repo", "codex", tmp_path / "run")
    home = os.path.expanduser("~")
    assert env["HOME"] == home
    assert env["CODEX_HOME"] == f"{home}/.pfx"
    assert env["CODAF_RUN_FOLDER"] == str(tmp_path / "run")
    assert env["PF_REPO_DIR"] == str(tmp_path / "repo")
    assert env["GIT_CONFIG_GLOBAL"] == "/dev/null"
    assert "CODEX_HOME" not in codaf_wrapper.agent_env(tmp_path, "claude", tmp_path)


def test_hardening_check_requires_root_owned_unwritable_files(tmp_path: Path) -> None:
    mine = tmp_path / "x"
    mine.write_text("x")
    assert codaf_wrapper.hardening_present((str(mine),)) is False
    assert codaf_wrapper.hardening_present((str(tmp_path / "missing"),)) is False
    if os.getuid() != 0:
        assert codaf_wrapper.hardening_present(("/etc/hostname",)) is True


def _manifest(tmp_path: Path, **extra: object) -> Path:
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    manifest = {"base_sha": "0" * 40, "branch": "b", "harness": "claude", **extra}
    (bundle / "manifest.json").write_text(json.dumps(manifest))
    (bundle / "instructions.md").write_text("do it")
    return bundle / "manifest.json"


def test_raw_launch_without_hardening_fails_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(codaf_wrapper, "HARDENING_FILES", (str(tmp_path / "missing"),))
    monkeypatch.setenv("CODAF_RUN_FOLDER", str(tmp_path / "run"))
    rc = codaf_wrapper.run_manifest(_manifest(tmp_path), work_dir=tmp_path / "repo")
    assert rc == codaf_wrapper.HARDENING_MISSING_EXIT_CODE
    result = json.loads((tmp_path / "run" / "result.json").read_text())
    assert result["status"] == "failed"
    assert result["failure_reason"] == "hardening_failed"


def test_agent_stdin_is_closed_so_codex_exec_never_waits_on_it(tmp_path: Path) -> None:
    # Streaming exec keeps the wrapper's stdin open (live, #140); the agent must not inherit it.
    reader = [sys.executable, "-c", "import sys; sys.stdin.read(); print('stdin-closed')"]
    manifest = _manifest(tmp_path, harness_argv=reader)
    proc = subprocess.Popen(  # noqa: S603
        [sys.executable, codaf_wrapper.__file__, "--manifest", str(manifest),
         "--work-dir", str(tmp_path / "repo")],
        stdin=subprocess.PIPE,  # held open, like the streaming exec FIFO
        env={
            **os.environ,
            "CODAF_RUN_FOLDER": str(tmp_path / "run"),
            codaf_wrapper.ALLOW_UNHARDENED_ENV: "1",
        },
    )
    try:
        proc.wait(timeout=20)
    finally:
        proc.kill()
    assert "stdin-closed" in (tmp_path / "run" / "events.jsonl").read_text()


@pytest.mark.skipif(os.getuid() == 0, reason="needs a non-root test user")
def test_installed_manifest_detects_tampering_and_non_root_files(tmp_path: Path) -> None:
    import hashlib

    good = hashlib.sha256(Path("/etc/hostname").read_bytes()).hexdigest()
    manifest = tmp_path / "installed.sha256"
    manifest.write_text(f"{good}  /etc/hostname\n")
    assert codaf_wrapper.installed_files_intact(str(manifest)) is True
    manifest.write_text(f"{'0' * 64}  /etc/hostname\n")
    assert codaf_wrapper.installed_files_intact(str(manifest)) is False
    mine = tmp_path / "mine"
    mine.write_text("x")
    digest = hashlib.sha256(b"x").hexdigest()
    manifest.write_text(f"{digest}  {mine}\n")
    assert codaf_wrapper.installed_files_intact(str(manifest)) is False
    manifest.write_text("")
    assert codaf_wrapper.installed_files_intact(str(manifest)) is False


def test_dispatcher_codex_argv_already_writable_and_passed_through_unchanged() -> None:
    # #145: agent_argv() now carries -s danger-full-access itself (codex exec is read-only
    # without it, verified live in #140), so the wrapper's stopgap insertion is gone and the
    # dispatcher's argv runs exactly as built.
    from codaf.execution.sandbox import agent_argv
    from codaf.interfaces.worker import (
        AGENT_BINARIES,
        REQUIRED_PREFLIGHT_CHECKS,
        AgentHarness,
        PreflightCheck,
        PreparedWorker,
        WorkerAttempt,
    )

    attempt = WorkerAttempt(
        run_id="run_1",
        attempt_id="att-1",
        sandbox_id="s",
        harness=AgentHarness.CODEX,
        workspace_host="https://ws.example.com",
        run_folder="/Workspace/Users/o@example.com/.partyfact/runs/run_1",
    )
    checks = tuple(PreflightCheck(n, True) for n in REQUIRED_PREFLIGHT_CHECKS)
    dispatcher = agent_argv(
        PreparedWorker(attempt, checks, AGENT_BINARIES[AgentHarness.CODEX]), "do it"
    )
    assert dispatcher[2:6] == ["--json", "--skip-git-repo-check", "-s", "danger-full-access"]
    argv = codaf_wrapper.build_harness_argv({"harness_argv": dispatcher}, "ignored")
    assert argv == dispatcher
    assert argv.count("-s") == 1
    explicit = [codaf_wrapper.CODEX_BINARY, "exec", "-s", "workspace-write", "x"]
    assert codaf_wrapper.build_harness_argv({"harness_argv": explicit}, "") == explicit
    assert not hasattr(codaf_wrapper, "ensure_codex_can_write")


def test_dispatcher_raw_argv_still_gets_the_agent_env_and_hardening_gate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(codaf_wrapper, "HARDENING_FILES", (str(tmp_path / "missing"),))
    monkeypatch.setenv("CODAF_RUN_FOLDER", str(tmp_path / "run"))
    raw = [codaf_wrapper.CLAUDE_BINARY, "-p", "x"]
    rc = codaf_wrapper.run_manifest(_manifest(tmp_path, harness_argv=raw), work_dir=tmp_path / "r")
    assert rc == codaf_wrapper.HARDENING_MISSING_EXIT_CODE


@pytest.mark.parametrize("program", ["/usr/local/bin/claude", "codex", "/usr/local/bin/ug"])
def test_any_agent_program_is_gated(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, program: str
) -> None:
    monkeypatch.setattr(codaf_wrapper, "HARDENING_FILES", (str(tmp_path / "missing"),))
    monkeypatch.setenv("CODAF_RUN_FOLDER", str(tmp_path / "run"))
    manifest = _manifest(tmp_path, harness_argv=[program, "-p", "x"])
    assert codaf_wrapper.run_manifest(manifest, work_dir=tmp_path / "r") == 3


@pytest.mark.parametrize(
    "argv",
    [
        ["/bin/sh", "-c", "/usr/local/libexec/claude -p x"],
        ["/usr/bin/env", "/usr/local/libexec/claude", "-p", "x"],
        [sys.executable, "-c", "print('any program')"],
    ],
)
def test_every_launch_is_gated_unless_tests_opt_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, argv: list[str]
) -> None:
    monkeypatch.setattr(codaf_wrapper, "HARDENING_FILES", (str(tmp_path / "missing"),))
    monkeypatch.delenv(codaf_wrapper.ALLOW_UNHARDENED_ENV, raising=False)
    monkeypatch.setenv("CODAF_RUN_FOLDER", str(tmp_path / "run"))
    manifest = _manifest(tmp_path, harness_argv=argv)
    assert codaf_wrapper.run_manifest(manifest, work_dir=tmp_path / "r") == 3
