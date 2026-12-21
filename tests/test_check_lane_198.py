"""scripts/check_lane.py (#198): a factory PR branch touches only its lane's paths."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest
from scripts.check_lane import lane_of, main, violations

FIXTURES = Path(__file__).parent / "fixtures" / "contract-compat"


@pytest.mark.parametrize(
    ("branch", "lane"),
    [
        ("factory/code-a-f/fe-issue-201-floor-shell", "fe"),
        ("factory/code-a-f/be-issue-200-cleanup-a", "be"),
        ("factory/code-a-f/contract-issue-198-floorplan-contract", "contract"),
        # Not a lane branch: main, or the pre-lane factory naming
        ("main", None),
        ("factory/code-a-f/issue-187-skills", None),
    ],
)
def test_lane_of_branch(branch: str, lane: str | None) -> None:
    assert lane_of(branch) == lane


@pytest.mark.parametrize(
    ("lane", "path", "allowed"),
    [
        ("fe", "frontend/src/floor/Floor.tsx", True),
        ("fe", "tests/test_e2e_floor_cuj.py", True),
        ("fe", "docs/superpowers/specs/floorplan.md", True),
        ("fe", "tests/test_runs_api_triage.py", False),
        ("be", "backend/codaf/worker/loop.py", True),
        ("be", "frontend/src/App.tsx", False),
        ("be", "shared/openapi.json", False),
        ("be", "scripts/check_contract_compat.py", False),  # #204: the gate is contract-owned
        ("contract", "shared/events.schema.json", True),
        ("contract", "scripts/export_openapi.py", True),
        ("contract", "backend/codaf/worker/loop.py", False),
    ],
)
def test_lane_paths(lane: str, path: str, allowed: bool) -> None:
    assert (violations(lane, [path]) == []) is allowed


def test_main_is_a_no_op_without_a_lane_branch(monkeypatch: pytest.MonkeyPatch) -> None:
    # A push to main (or any non-PR run) has no GITHUB_HEAD_REF: nothing is checked, not even git
    monkeypatch.delenv("GITHUB_HEAD_REF", raising=False)
    assert main(["--base", "does-not-exist"]) == 0


def _git(repo: Path, *args: str) -> None:
    identity = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
                "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com"}
    subprocess.run(  # noqa: S603
        ["git", "-C", str(repo), *args],  # noqa: S607
        check=True,
        capture_output=True,
        env={**os.environ, **identity},
    )


@pytest.mark.parametrize(("contract", "status"), [("additive", 0), ("breaking", 1)])
def test_be_branch_carries_a_regenerated_contract_only_when_additive(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, contract: str, status: int
) -> None:
    # #204: scripts/check_contract_compat.py decides, against the real git history
    openapi = tmp_path / "shared" / "openapi.json"
    openapi.parent.mkdir()
    openapi.write_bytes((FIXTURES / "base.json").read_bytes())
    _git(tmp_path, "init", "-q", "-b", "main")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "--no-gpg-sign", "-m", "base")
    _git(tmp_path, "switch", "-q", "-c", "pr")
    openapi.write_bytes((FIXTURES / f"{contract}.json").read_bytes())
    _git(tmp_path, "commit", "-q", "--no-gpg-sign", "-am", contract)
    monkeypatch.chdir(tmp_path)
    assert main(["--branch", "factory/code-a-f/be-issue-1-x", "--base", "main"]) == status
