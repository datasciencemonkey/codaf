"""TDD (#217, PR1a): worker hardening for Omnigent-session runs.

The agent runs inside an Omnigent session (PR1b). Before that, pf-guard must refuse, as
never-approvable self-protection, every Omnigent MCP tool outside a read-only allowlist and every
write to the agent's own user config, and the host must find a root-owned claude first.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from codaf.execution.worker_bootstrap import files
from pf_hooks_support import guard_config, load_hook

guard = load_hook("pf_guard")


class _NoJudge:
    def __call__(self, tool: str, subject: str) -> tuple[bool, str]:
        raise AssertionError("a mandatory decision never reaches the judge")


def _evaluate(tmp_path: Path, payload: dict[str, object]):  # noqa: ANN202
    cfg = guard_config(tmp_path, user_home=str(tmp_path / "home"))
    return guard.evaluate(payload, cfg, frozenset(), _NoJudge())


@pytest.mark.parametrize(
    ("tool", "allowed"),
    [("mcp__omnigent__sys_session_send", False), ("mcp__omnigent__sys_session_get_info", True)],
)
def test_omnigent_mcp_tools_are_denied_outside_the_read_only_allowlist(
    tmp_path: Path, tool: str, allowed: bool
) -> None:
    payload = {"hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": {"text": "hi"}}
    decision = _evaluate(tmp_path, payload)
    assert decision.allow is allowed
    if not allowed:
        assert decision.layer == "mandatory"
        assert decision.approvable is False
        assert "Omnigent" in decision.reason


@pytest.mark.parametrize(
    ("tool", "tool_input", "cwd"),
    [
        # under the user's home: ~/.claude/**
        ("Write", {"file_path": "{home}/.claude/settings.json", "content": "{}"}, "/"),
        # ~/.claude.json (and its backups)
        ("Edit", {"file_path": "{home}/.claude.json.backup", "old_string": "a"}, "/"),
        # a repo's .claude/settings*.json, relative to the cwd
        ("Write", {"file_path": ".claude/settings.local.json", "content": "{}"}, "/repo"),
        # .mcp.json anywhere, through a patch
        ("apply_patch", {"input": "*** Begin Patch\n*** Add File: sub/.mcp.json\n"}, "/repo"),
    ],
)
def test_file_writes_to_user_config_paths_are_denied(
    tmp_path: Path, tool: str, tool_input: dict[str, str], cwd: str
) -> None:
    home = str(tmp_path / "home")
    resolved = {k: v.replace("{home}", home) for k, v in tool_input.items()}
    payload = {"hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": resolved,
               "cwd": cwd}
    decision = _evaluate(tmp_path, payload)
    assert not decision.allow
    assert decision.layer == "mandatory"
    assert decision.approvable is False
    assert "agent's own configuration" in decision.reason


@pytest.mark.parametrize(
    ("command", "cwd"),
    [
        ("echo '{}' > ~/.cla''ude/settings.json", "/repo"),  # quote folding still sees it
        ("ln -sf /tmp/x $HOME/.local/bin/git", "/repo"),
        ("printf x > host.toml", "{home}/.omnigent"),  # a shell already inside one
    ],
)
def test_shell_commands_on_user_config_paths_are_denied(
    tmp_path: Path, command: str, cwd: str
) -> None:
    payload = {
        "hook_event_name": "PreToolUse",
        "tool_name": "Bash",
        "tool_input": {"command": command},
        "cwd": cwd.replace("{home}", str(tmp_path / "home")),
    }
    decision = _evaluate(tmp_path, payload)
    assert not decision.allow
    assert decision.layer == "mandatory"
    assert decision.approvable is False


def test_claude_launcher_runs_the_raw_claude_only_while_the_hardening_is_intact(
    tmp_path: Path,
) -> None:
    root = tmp_path / "opt"
    (root / "bin").mkdir(parents=True)
    raw = tmp_path / "raw-claude"
    raw.write_text('#!/bin/sh\necho "raw $*"\n', encoding="utf-8")
    raw.chmod(0o755)
    hooked = root / "hooks.json"
    hooked.write_text("{}", encoding="utf-8")
    digest = subprocess.run(  # noqa: S603
        ["/usr/bin/sha256sum", str(hooked)], capture_output=True, text=True, check=True  # noqa: S607
    ).stdout
    (root / "installed.sha256").write_text(digest, encoding="utf-8")
    (root / "bootstrap.done").write_text("a1", encoding="utf-8")
    script = (
        files.CLAUDE_LAUNCHER_SCRIPT.decode()
        .replace(files.CLAUDE_RAW_BINARY, str(raw))
        .replace("/opt/partyfact", str(root))
    )
    launcher = root / "bin" / "claude"
    launcher.write_text(script, encoding="utf-8")
    launcher.chmod(0o755)

    def run() -> subprocess.CompletedProcess[str]:
        return subprocess.run(  # noqa: S603
            [str(launcher), "-p", "hi there"], capture_output=True, text=True, check=False
        )

    ok = run()
    assert (ok.returncode, ok.stdout) == (0, "raw -p hi there\n")
    hooked.write_text('{"tampered": true}', encoding="utf-8")
    refused = run()
    assert refused.returncode == 3
    assert refused.stdout == ""


def test_the_app_never_offers_a_user_config_write_for_approval() -> None:
    from codaf.execution import approvals

    rules = approvals.guard_rules(["/Workspace/Apps/pf"], [])
    ok, why = approvals.assess("Bash", "rm -rf /home/sandbox-agent/.omnigent/state", rules)
    assert ok is False
    assert why is not None and "agent's own configuration" in why
