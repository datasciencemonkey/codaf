"""scripts/check_lane.py (#198): a factory PR branch touches only its lane's paths."""

from __future__ import annotations

import pytest
from scripts.check_lane import lane_of, main, violations


@pytest.mark.parametrize(
    ("branch", "lane"),
    [
        ("factory/code-a-f/fe-issue-201-floor-shell", "fe"),
        ("factory/code-a-f/be-issue-200-cleanup-a", "be"),
        ("factory/code-a-f/contract-issue-198-floorplan-contract", "contract"),
        # Not a lane branch: main, a human branch, the pre-lane factory naming
        ("main", None),
        ("release/1.0.0", None),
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
        ("fe", "project-knowhow/floor-shell-201.md", True),
        ("fe", "tests/test_runs_api_triage.py", False),
        ("fe", "backend/codaf/api/runs.py", False),
        ("fe", "shared/openapi.json", False),
        ("be", "backend/codaf/worker/loop.py", True),
        ("be", "tests/test_gate_and_worker.py", True),
        ("be", "frontend/src/App.tsx", False),
        ("be", "shared/openapi.json", False),
        ("contract", "shared/events.schema.json", True),
        ("contract", "backend/codaf/api/views.py", True),
        ("contract", "scripts/export_openapi.py", True),
        ("contract", "tests/test_contract_drift_198.py", True),
        ("contract", "backend/codaf/worker/loop.py", False),
        ("contract", "frontend/src/api/schema.gen.ts", False),
    ],
)
def test_lane_paths(lane: str, path: str, allowed: bool) -> None:
    assert (violations(lane, [path]) == []) is allowed


def test_main_is_a_no_op_without_a_lane_branch(monkeypatch: pytest.MonkeyPatch) -> None:
    # A push to main (or any non-PR run) has no GITHUB_HEAD_REF: nothing is checked, not even git
    monkeypatch.delenv("GITHUB_HEAD_REF", raising=False)
    assert main(["--base", "does-not-exist"]) == 0
