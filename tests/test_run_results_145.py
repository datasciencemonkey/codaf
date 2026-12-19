"""TDD (#145): the run outcome read from the hostile run folder (convenience, not audit)."""

from __future__ import annotations

import json
from pathlib import Path

from codaf.execution.run_results import MAX_LISTED, summarize_run_folder


def _jsonl(path: Path, records: list[object]) -> Path:
    path.write_text(
        "\n".join(r if isinstance(r, str) else json.dumps(r) for r in records) + "\n",
        encoding="utf-8",
    )
    return path


def test_result_json_status_and_summary_are_kept_and_capped(tmp_path: Path) -> None:
    out = summarize_run_folder(
        result={
            "status": "ok",
            "exit_code": 0,
            "timed_out": False,
            "summary": "Bumped VALUE to 99 and added a test.\n" + "x" * 5000,
            "bundle_sha256": "ab" * 32,
        }
    )
    assert out["result_status"] == "ok"
    assert out["exit_code"] == 0 and out["timed_out"] is False
    assert out["summary"].startswith("Bumped VALUE to 99")
    assert len(out["summary"]) <= 2000
    assert out["convenience_only"] is True
    assert out["hook_denials"] == [] and out["judge_flags"] == []
    assert out["hook_denials_total"] == 0 and out["judge_flags_total"] == 0


def test_hostile_result_values_are_dropped_not_trusted() -> None:
    out = summarize_run_folder(
        result={
            "status": {"nested": 1},
            "exit_code": "99999999999999",
            "timed_out": "yes",
            "summary": ["not", "text"],
            "failure_reason": "hardening_failed" + "!" * 500,
        }
    )
    assert out["result_status"] is None
    assert out["exit_code"] is None
    assert out["timed_out"] is False
    assert out["summary"] is None
    assert out["failure_reason"] is not None and len(out["failure_reason"]) <= 200


def test_hook_denials_and_judge_flags_come_from_the_hook_logs(tmp_path: Path) -> None:
    approvals = _jsonl(
        tmp_path / "approval_requests.jsonl",
        [
            {
                "tool": "Bash",
                "command": "databricks apps delete codaf",
                "sha256": "a" * 64,
                "reason": "PartyFact protects its own app and data",
                "detail": "judge text is owner-only",
                "layer": "mandatory",
                "approvable": False,
            },
            "not json at all",
            ["also", "not", "an", "object"],
        ],
    )
    hooks = _jsonl(
        tmp_path / "hook_events.jsonl",
        [
            {"hook": "pf-guard", "tool": "Bash", "decision": "allow", "layer": "judge"},
            {"hook": "pf-guard", "tool": "Bash", "decision": "deny", "layer": "mandatory"},
            {
                "hook": "pf-judge",
                "tool": "Read",
                "tool_use_id": "t1",
                "outcome": "injection_flagged",
                "probability": 0.99,
                "blocked": True,
            },
            {"hook": "pf-judge", "tool": "Bash", "outcome": "clean", "probability": 0.1},
            {"hook": "pf-judge", "tool": "WebFetch", "outcome": "error", "probability": "high"},
        ],
    )
    out = summarize_run_folder(
        result={"status": "ok"}, hook_events_path=hooks, approval_requests_path=approvals
    )
    assert out["hook_denials"] == [
        {
            "tool": "Bash",
            "layer": "mandatory",
            "reason": "PartyFact protects its own app and data",
            "command": "databricks apps delete codaf",
        }
    ]
    assert out["hook_denials_total"] == 1
    assert out["judge_flags"] == [{"tool": "Read", "probability": 0.99, "blocked": True}]
    assert out["judge_flags_total"] == 1
    assert "judge text is owner-only" not in json.dumps(out)


def test_guard_denials_fall_back_to_hook_events_and_events_jsonl(tmp_path: Path) -> None:
    hooks = _jsonl(
        tmp_path / "hook_events.jsonl",
        [{"hook": "pf-guard", "tool": "Write", "decision": "deny", "layer": "mandatory"}],
    )
    events = _jsonl(
        tmp_path / "events.jsonl",
        [
            {"type": "assistant", "message": {"content": [{"type": "text", "text": "hi"}]}},
            {
                "hook": "pf-judge",
                "tool": "Bash",
                "tool_use_id": "t9",
                "outcome": "injection_flagged",
                "probability": 0.91,
                "blocked": True,
            },
        ],
    )
    out = summarize_run_folder(
        result={"status": "failed"}, hook_events_path=hooks, events_path=events
    )
    assert out["hook_denials"] == [
        {"tool": "Write", "layer": "mandatory", "reason": None, "command": None}
    ]
    assert out["judge_flags"] == [{"tool": "Bash", "probability": 0.91, "blocked": True}]


def test_lists_are_capped_but_totals_count_everything(tmp_path: Path) -> None:
    approvals = _jsonl(
        tmp_path / "approval_requests.jsonl",
        [
            {"tool": "Bash", "command": f"rm -rf /x{i}" + "y" * 900, "reason": "r", "layer": "x"}
            for i in range(MAX_LISTED + 15)
        ],
    )
    out = summarize_run_folder(result={}, approval_requests_path=approvals)
    assert len(out["hook_denials"]) == MAX_LISTED
    assert out["hook_denials_total"] == MAX_LISTED + 15
    assert all(len(d["command"]) <= 300 for d in out["hook_denials"])


def test_missing_or_symlinked_files_are_ignored(tmp_path: Path) -> None:
    target = _jsonl(tmp_path / "real.jsonl", [{"tool": "Bash", "reason": "r", "layer": "regex"}])
    link = tmp_path / "approval_requests.jsonl"
    link.symlink_to(target)
    out = summarize_run_folder(
        result={},
        approval_requests_path=link,
        hook_events_path=tmp_path / "absent.jsonl",
    )
    assert out["hook_denials"] == [] and out["hook_denials_total"] == 0


def test_flagged_and_blocked_judge_events_stay_distinct(tmp_path: Path) -> None:
    # Owner decision 2026-12-19: >= 0.9 blocks (injection_blocked), 0.8-0.9 only flags.
    hooks = _jsonl(
        tmp_path / "hook_events.jsonl",
        [
            {
                "hook": "pf-judge",
                "tool": "Bash",
                "tool_use_id": "t_flag",
                "outcome": "injection_flagged",
                "probability": 0.8,
                "blocked": False,
                "attention": True,
            },
            {
                "hook": "pf-judge",
                "tool": "Read",
                "tool_use_id": "t_block",
                "outcome": "injection_blocked",
                "probability": 0.97,
                "blocked": True,
                "attention": True,
            },
            # Pre-decision records: injection_flagged that blocked.
            {
                "hook": "pf-judge",
                "tool": "WebFetch",
                "tool_use_id": "t_old",
                "outcome": "injection_flagged",
                "probability": 0.85,
                "blocked": True,
            },
            # A truthy non-bool never reads as blocked.
            {
                "hook": "pf-judge",
                "tool": "Grep",
                "tool_use_id": "t_str",
                "outcome": "injection_flagged",
                "probability": 0.82,
                "blocked": "true",
            },
            # A forged injection_blocked never presents a block as a flag.
            {
                "hook": "pf-judge",
                "tool": "Glob",
                "tool_use_id": "t_forged",
                "outcome": "injection_blocked",
                "probability": 0.95,
                "blocked": False,
            },
            {"hook": "pf-judge", "tool": "Bash", "outcome": "judged_clean", "probability": 0.79},
        ],
    )
    out = summarize_run_folder(result={"status": "ok"}, hook_events_path=hooks)
    assert out["judge_flags"] == [
        {"tool": "Bash", "probability": 0.8, "blocked": False},
        {"tool": "Read", "probability": 0.97, "blocked": True},
        {"tool": "WebFetch", "probability": 0.85, "blocked": True},
        {"tool": "Grep", "probability": 0.82, "blocked": False},
        {"tool": "Glob", "probability": 0.95, "blocked": True},
    ]
    assert out["judge_flags_total"] == 5
    assert out["judge_blocked_total"] == 3


def test_judge_blocked_total_counts_past_the_list_cap(tmp_path: Path) -> None:
    records = [
        {
            "hook": "pf-judge",
            "tool": "Bash",
            "tool_use_id": f"t{i}",
            "outcome": "injection_flagged" if i % 3 else "injection_blocked",
            "probability": 0.85 if i % 3 else 0.95,
            "blocked": not i % 3,
        }
        for i in range(MAX_LISTED + 10)
    ]
    out = summarize_run_folder(result={}, hook_events_path=_jsonl(tmp_path / "h.jsonl", records))
    assert len(out["judge_flags"]) == MAX_LISTED
    assert out["judge_flags_total"] == MAX_LISTED + 10
    assert out["judge_blocked_total"] == sum(1 for r in records if r["blocked"])
