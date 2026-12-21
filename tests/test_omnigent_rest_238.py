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


def _bash(tmp_path: Path, command: str, judge: object) -> object:
    payload = {"hook_event_name": "PreToolUse", "tool_name": "Bash",
               "tool_input": {"command": command}, "cwd": "/repo"}
    return guard.evaluate(payload, guard_config(tmp_path), frozenset(), judge)


@pytest.mark.parametrize(
    "command",
    [
        "databricks api get /api/2.0/omnigent/v1/hosts",  # the API path
        "curl -s \"$H/api/2.0/omn''igent/v1/agents\"",  # quote folding still sees it
        "curl -s $H/api/2.0%2Fomnigent/v1/sessions",  # and percent-encoding
        "omnigent sessions list",  # the CLI, which uses the same DEFAULT profile
        "env HOME=/tmp timeout 30 /usr/local/bin/omnigent host --server x",  # behind launchers
        "python3 -m omnigent sessions list",
    ],
)
def test_the_omnigent_api_and_cli_are_never_allowed(tmp_path: Path, command: str) -> None:
    decision = _bash(tmp_path, command, _NoJudge())
    assert not decision.allow
    assert decision.layer == "mandatory"
    assert decision.approvable is False
    assert "Omnigent" in decision.reason


@pytest.mark.parametrize(
    "command",
    [
        "grep -rn omnigent backend/",  # a repo that mentions Omnigent is still workable
        "cat docs/omnigent.md | head",
    ],
)
def test_mentioning_omnigent_still_reaches_the_judge(tmp_path: Path, command: str) -> None:
    judge = _AllowJudge()
    decision = _bash(tmp_path, command, judge)
    assert decision.allow and judge.calls == 1


def test_the_app_never_offers_an_omnigent_call_for_approval() -> None:
    from codaf.execution import approvals

    rules = approvals.guard_rules(["/Workspace/Apps/pf"], [])
    ok, why = approvals.assess("Bash", "databricks api get /api/2.0/omnigent/v1/hosts", rules)
    assert ok is False
    assert why is not None and "Omnigent" in why


def test_the_judge_knows_the_omnigent_api() -> None:
    assert "/api/2.0/omnigent" in guard.JUDGE_SYSTEM
