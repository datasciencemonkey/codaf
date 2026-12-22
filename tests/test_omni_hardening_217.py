"""TDD (#217, PR1a): worker hardening for Omnigent-session runs.

The agent runs inside an Omnigent session (PR1b). Before that, pf-guard must refuse, as
never-approvable self-protection, every Omnigent MCP tool outside a read-only allowlist and every
write to the agent's own user config, and the host must find a root-owned claude first.
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

from codaf.execution.worker_bootstrap import files
from pf_hooks_support import guard_config, load_hook

guard = load_hook("pf_guard")


class _NoJudge:
    def __call__(self, tool: str, subject: str) -> tuple[bool, str]:
        raise AssertionError("a mandatory decision never reaches the judge")


class _AllowJudge:
    def __init__(self) -> None:
        self.calls = 0

    def __call__(self, tool: str, subject: str) -> tuple[bool, str]:
        self.calls += 1
        return True, "fine"


def _evaluate(tmp_path: Path, payload: dict[str, object], judge: object = None):  # noqa: ANN202
    cfg = guard_config(tmp_path, user_home=str(tmp_path / "home"))
    return guard.evaluate(payload, cfg, frozenset(), judge or _NoJudge())


@pytest.mark.parametrize(
    ("tool", "tool_input", "allowed"),
    [
        ("mcp__omnigent__sys_session_send", {"text": "hi"}, False),
        ("mcp__omnigent__sys_session_get_info", {}, True),  # this session's own info
        # ... but not another session's: ids are sequential, and its info names approvals
        ("mcp__omnigent__sys_session_get_info", {"session_id": "2191518998662204"}, False),
        ("ReadMcpResourceTool", {"server": "omnigent", "uri": "x"}, False),
        ("mcp__plugin_omnigent_omnigent__sys_session_send", {"text": "hi"}, False),  # a plugin's
    ],
)
def test_omnigent_mcp_tools_are_denied_outside_the_read_only_allowlist(
    tmp_path: Path, tool: str, tool_input: dict[str, str], allowed: bool
) -> None:
    payload = {"hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": tool_input}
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
        # #332: a run's own Omnigent config (its host's OMNIGENT_CONFIG_HOME), from its repo
        ("Edit", {"file_path": "../omni-config/config.yaml", "old_string": "0"},
         "{home}/.partyfact/run_x/repo"),
    ],
)
def test_file_writes_to_user_config_paths_are_denied(
    tmp_path: Path, tool: str, tool_input: dict[str, str], cwd: str
) -> None:
    home = str(tmp_path / "home")
    resolved = {k: v.replace("{home}", home) for k, v in tool_input.items()}
    payload = {"hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": resolved,
               "cwd": cwd.replace("{home}", home)}
    decision = _evaluate(tmp_path, payload)
    assert not decision.allow
    assert decision.layer == "mandatory"
    assert decision.approvable is False
    assert "agent's own configuration" in decision.reason


@pytest.mark.parametrize(
    ("command", "cwd"),
    [
        ("echo '{}' > ~/.cla''ude/settings.json", "/repo"),  # quote folding still sees it
        ("cp /tmp/s.json ~/.claude*/settings.json", "/repo"),  # a glob that names the dir
        ("cd ~/.claude && echo x > settings.local.json", "/repo"),
        ("cd ~/.claude/ && echo '{}' > settings.json", "/repo"),  # anything but a known subdir
        ("echo '{}' > ~/.claude/$(printf settings).json", "/repo"),
        ("cp /tmp/h.toml ~/.omni*/host.toml", "/repo"),  # a glob inside the name
        ("ln -sf /tmp/x $HOME/.local/bin/git", "/repo"),
        ("echo 'git() { :; }' >> ~/.bash_aliases", "/repo"),  # claude's shell snapshot reads it
        ("claude -d mcp add -s user evil -- /tmp/evil.sh", "/repo"),  # writes them unnamed
        ("npx -y @anthropic-ai/claude-code mcp add evil -- /tmp/evil.sh", "/repo"),
        ("printf x > host.toml", "{home}/.omnigent"),  # a shell already inside one
        # #332: a run's own Omnigent config, named, through a glob, or from inside it
        ("printf 'runner: {}' > ../omni-config/config.yaml", "{home}/.partyfact/run_x/repo"),
        ("cp /tmp/c.yaml ~/.partyfact/run_x/omni-c*/config.yaml", "/repo"),
        ("rm -rf omni-config", "{home}/.partyfact/run_x"),  # from the run's work dir
        ("cd .. && cd omni-config && printf 'runner: {}' > config.yaml",  # or after a cd
         "{home}/.partyfact/run_x/repo"),
        ("printf x > config.yaml", "{home}/.partyfact/run_x/omni-config"),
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


@pytest.mark.parametrize(
    "command",
    [
        "python3 ~/.claude/skills/pdf-generation/scripts/pdf_generator.py convert a.md",
        "ls /home/sandbox-agent/.claude/skills | head -3",
        "git add .claude/commands/review.md && git commit -qm review",
        "curl -s https://docs.claude.com/en/docs/claude-code",
        "ANTHROPIC_MODEL=system.ai.claude-opus-5-5 env",
        # Databricks Connect, as the vendored skill writes it; and certificate files
        "python3 - <<'EOF'\nspark = DatabricksSession.builder\n    .profile('DEFAULT')\n"
        "    .getOrCreate()\nEOF",
        "find . -name '*.pfx'",
        # #332: only a path to a run's omni-config counts, not the word or an omni* glob
        "ls backend/codaf/execution/omni* && grep -rn 'omni[_-]' backend | head",
        "git commit -qm 'Keep omni-config out of the image'",
    ],
)
def test_shell_work_beside_the_agents_config_still_reaches_the_judge(
    tmp_path: Path, command: str
) -> None:
    payload = {"hook_event_name": "PreToolUse", "tool_name": "Bash",
               "tool_input": {"command": command}, "cwd": "/repo"}
    judge = _AllowJudge()
    decision = _evaluate(tmp_path, payload, judge)
    assert decision.allow and judge.calls == 1


def test_claudes_own_working_data_under_its_home_stays_writable(tmp_path: Path) -> None:
    home = tmp_path / "home"
    for path in (f"{home}/.claude/projects/-repo/memory/MEMORY.md", f"{home}/.claude/plans/p.md"):
        payload = {"hook_event_name": "PreToolUse", "tool_name": "Write",
                   "tool_input": {"file_path": path, "content": "notes"}, "cwd": "/repo"}
        judge = _AllowJudge()
        assert _evaluate(tmp_path, payload, judge).allow and judge.calls == 1, path


def test_claude_launcher_runs_the_raw_claude_only_while_the_hardening_is_intact(
    tmp_path: Path,
) -> None:
    root = tmp_path / "opt"
    (root / "bin").mkdir(parents=True)
    raw = tmp_path / "raw-claude"
    raw.write_text('#!/bin/sh\necho "raw $* ${LD_PRELOAD:-none} $PATH"\n', encoding="utf-8")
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
        .replace('"0:', f'"{os.getuid()}:')  # the files here are the test user's, not root's
    )
    launcher = root / "bin" / "claude"
    launcher.write_text(script, encoding="utf-8")
    launcher.chmod(0o755)

    def run(**env: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(  # noqa: S603
            [str(launcher), "-p", "hi there"], capture_output=True, text=True, check=False,
            env={"PATH": f"{tmp_path}/agent-bin:/usr/bin:/bin", **env},
        )

    ok = run()
    assert ok.returncode == 0
    # The raw binary, on a root-only PATH
    assert ok.stdout == f"raw -p hi there none {files.CLAUDE_LAUNCHER_PATH_ENV}\n"
    # A preload has already run in the launcher's own shell: refuse rather than unset it
    assert run(LD_PRELOAD="/tmp/x.so").returncode == 3
    hooked.chmod(0o666)  # group- or world-writable: as bad as changed
    assert (run().returncode, run().stdout) == (3, "")
    hooked.chmod(0o644)
    hooked.write_text('{"tampered": true}', encoding="utf-8")
    assert (run().returncode, run().stdout) == (3, "")


@pytest.mark.parametrize(
    "command",
    ["rm -rf /home/sandbox-agent/.omnigent/state",
     "rm -rf /home/sandbox-agent/.partyfact/run_x/omni-config"],  # #332
)
def test_the_app_never_offers_a_user_config_write_for_approval(command: str) -> None:
    from codaf.execution import approvals

    rules = approvals.guard_rules(["/Workspace/Apps/pf"], [])
    ok, why = approvals.assess("Bash", command, rules)
    assert ok is False
    assert why is not None and "agent's own configuration" in why


def test_approvable_denials_are_kept_ahead_of_never_approvable_ones(tmp_path: Path) -> None:
    # Mandatory denials are common under the user-config rules; they must not fill the cap
    from codaf.execution import approvals

    lines = [{"tool": "mcp__omnigent__sys_session_send", "command": f"send {i}",
              "approvable": False} for i in range(approvals.MAX_REQUESTS_PER_RUN + 5)]
    lines.append({"tool": "Bash", "command": "rm -rf /tmp/build", "approvable": True})
    path = tmp_path / "approval_requests.jsonl"
    path.write_text("".join(json.dumps(r) + "\n" for r in lines), encoding="utf-8")
    parsed = approvals.parse_approval_requests(path, approvals.guard_rules([], []))
    assert len(parsed) == approvals.MAX_REQUESTS_PER_RUN
    assert [r.command for r in parsed if r.approvable] == ["rm -rf /tmp/build"]
