"""TDD (#238): pf-guard refuses the owner's Omnigent REST API and CLI, never approvable.

The Sandbox's DEFAULT token is the owner's full, unscoped token, and only such a token reaches
Omnigent's REST API (no OAuth scope does), so an omni host needs it. That token also reaches the
owner's *other* Omnigent hosts, sessions and agent definitions (live, #199 and #238). This rule is
defense in depth only: a script the agent writes and runs is not seen by it (the judge is).
"""

from __future__ import annotations

from pathlib import Path

import pytest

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


def _call(tmp_path: Path, tool: str, tool_input: dict[str, str], judge: object) -> object:
    payload = {"hook_event_name": "PreToolUse", "tool_name": tool,
               "tool_input": tool_input, "cwd": "/repo"}
    return guard.evaluate(payload, guard_config(tmp_path), frozenset(), judge)


@pytest.mark.parametrize(
    "command",
    [
        "databricks api get /api/2.0/omnigent/v1/hosts",  # the API path
        "curl -s $H/api/2.0/omni%67ent/v1/sessions",  # only the decoded form names it
        "omnigent sessions list",  # the CLI, which uses the same DEFAULT profile
        "env -u X HOME=/tmp timeout -s KILL 30s /usr/local/bin/omnigent host",  # behind launchers
        "bash -lc 'omnigent sessions list'",  # a nested shell
        "for i in 1; do omnigent hosts; done",  # after a shell keyword
        "python3 -I -m omnigent.cli sessions list",
    ],
)
def test_the_omnigent_api_and_cli_are_never_allowed(tmp_path: Path, command: str) -> None:
    decision = _call(tmp_path, "Bash", {"command": command}, _NoJudge())
    assert not decision.allow
    assert decision.layer == "mandatory"
    assert decision.approvable is False
    assert "Omnigent" in decision.reason


@pytest.mark.parametrize(
    "command",
    [
        "grep -rn omnigent backend/",  # named, not run
        "git commit -m 'feat(omnigent): standby failover'",  # a word-inner parenthesis
        "git commit -m 'Omnigent host: restart'",  # prose: the binary is lowercase
        "grep -m 5 omnigent backend/",  # -m runs a module only after python
    ],
)
def test_naming_omnigent_still_reaches_the_judge(tmp_path: Path, command: str) -> None:
    judge = _AllowJudge()
    decision = _call(tmp_path, "Bash", {"command": command}, judge)
    assert decision.allow and judge.calls == 1


def test_only_shell_commands_count_as_running_the_cli(tmp_path: Path) -> None:
    judge = _AllowJudge()
    decision = _call(tmp_path, "mcp__docs__search", {"query": "omnigent sessions"}, judge)
    assert decision.allow and judge.calls == 1
