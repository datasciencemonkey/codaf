"""TDD (#145): /api/runs carries each run's results for the results view."""

from __future__ import annotations

import json
from typing import Any

import psycopg
import pytest

import codaf.api.runs as runs_api
from codaf.interfaces.credentials import CredentialKind, CredentialUnavailableError
from test_runs_api_triage import _get, _insert_run

PR = "https://github.com/acme/connector/pull/7"


async def _results_event(db: psycopg.AsyncConnection, run_id: str, data: dict[str, Any]) -> None:
    await db.execute(
        """
        INSERT INTO codaf.events (team_id, launched_by, factory_id, run_id, source, type, data)
        VALUES ('t1', 'owner-42', 'f1', %s, 'run_folder', 'run_results', %s::jsonb)
        """,
        (run_id, json.dumps(data)),
    )


def _by_id(body: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {r["run_id"]: r["results"] for r in body["runs"]}


class _SignedOut:
    kind = CredentialKind.SECURE_CODE

    async def is_available(self) -> bool:
        return False

    async def access_token(self) -> str:
        raise CredentialUnavailableError(CredentialKind.SECURE_CODE, "signed out")


async def test_each_run_reports_its_outcome(db_conn: psycopg.AsyncConnection) -> None:
    await _insert_run(
        db_conn, "r_pr", state="in_review", summary="Opened PR #7", pr_url=PR, issue_number=1
    )
    await _results_event(
        db_conn,
        "r_pr",
        {
            "result_status": "ok",
            "summary": "Bumped VALUE.",
            "hook_denials": [{"tool": "Bash", "layer": "mandatory", "reason": "r", "command": "c"}],
            "hook_denials_total": 3,
            "judge_flags": [{"tool": "Read", "probability": 0.99, "blocked": True}],
            "judge_flags_total": 1,
            "convenience_only": True,
        },
    )
    await _insert_run(
        db_conn, "r_none", state="needs_human", summary="No changes: nothing", issue_number=2
    )
    await _insert_run(
        db_conn,
        "r_hard",
        state="failed",
        summary="hardening_failed: sudo still allowed",
        issue_number=3,
    )
    await _insert_run(
        db_conn, "r_fail", state="failed", summary="Launch failed: boom", issue_number=4
    )
    await _insert_run(db_conn, "r_live", state="running", issue_number=5)
    await _insert_run(
        db_conn, "r_wrap", state="needs_human", summary="Run finished with status", issue_number=6
    )
    await _results_event(db_conn, "r_wrap", {"failure_reason": "hardening_failed"})

    resp = await _get(db_conn, "/api/runs")
    assert resp.status_code == 200
    res = _by_id(resp.json())

    pr = res["r_pr"]
    assert pr["outcome"] == "pr_opened"
    assert pr["summary"] == "Bumped VALUE." and pr["result_status"] == "ok"
    assert pr["reason"] is None and pr["sign_in_required"] is False
    assert pr["hook_denials_total"] == 3 and len(pr["hook_denials"]) == 1
    assert pr["judge_flags"] == [{"tool": "Read", "probability": 0.99, "blocked": True}]
    assert pr["recorded"] is True and pr["convenience_only"] is True

    assert res["r_none"]["outcome"] == "no_changes"
    assert res["r_hard"]["outcome"] == "hardening_failed"
    assert res["r_hard"]["reason"] == "hardening_failed: sudo still allowed"
    assert res["r_fail"]["outcome"] == "failed"
    assert res["r_fail"]["reason"] == "Launch failed: boom"
    assert res["r_live"]["outcome"] == "in_progress" and res["r_live"]["recorded"] is False
    assert res["r_live"]["hook_denials"] == [] and res["r_live"]["judge_flags"] == []
    assert res["r_wrap"]["outcome"] == "hardening_failed"

    single = (await _get(db_conn, "/api/runs/r_pr")).json()
    assert single["results"]["outcome"] == "pr_opened"


async def test_a_signed_out_mid_run_asks_to_sign_in_instead_of_waiting(
    db_conn: psycopg.AsyncConnection, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(runs_api, "secure_code_credential_provider", lambda broker: _SignedOut())
    await _insert_run(db_conn, "r_live", state="running", issue_number=7)
    await _insert_run(db_conn, "r_disp", state="dispatched", issue_number=8)
    await _insert_run(db_conn, "r_done", state="in_review", pr_url=PR, issue_number=9)
    res = _by_id((await _get(db_conn, "/api/runs")).json())
    assert res["r_live"]["sign_in_required"] is True
    assert res["r_live"]["outcome"] == "sign_in_required"
    assert res["r_disp"]["sign_in_required"] is True
    assert res["r_done"]["sign_in_required"] is False
    assert res["r_done"]["outcome"] == "pr_opened"


async def test_a_hostile_results_event_never_breaks_the_list(
    db_conn: psycopg.AsyncConnection,
) -> None:
    await _insert_run(db_conn, "r_bad", state="needs_human", summary="x", issue_number=10)
    await _results_event(
        db_conn,
        "r_bad",
        {"summary": {"html": "<b>"}, "hook_denials": "nope", "judge_flags": [1, "x"]},
    )
    res = _by_id((await _get(db_conn, "/api/runs")).json())["r_bad"]
    assert res["summary"] is None
    assert res["hook_denials"] == [] and res["judge_flags"] == []


async def test_agent_written_report_text_cannot_pick_the_outcome(
    db_conn: psycopg.AsyncConnection,
) -> None:
    # runs.summary is the worker's; report_json.summary is the agent's (display fallback only).
    await _insert_run(
        db_conn,
        "r_spoof",
        state="needs_human",
        report={"summary": "No changes: hardening_failed, nothing to see"},
        issue_number=41,
    )
    await _insert_run(db_conn, "r_queued", state="queued", issue_number=42)
    res = _by_id((await _get(db_conn, "/api/runs")).json())
    assert res["r_spoof"]["outcome"] == "needs_human"
    assert res["r_spoof"]["reason"] is None
    assert res["r_queued"]["outcome"] == "queued"


async def test_judge_blocked_total_is_carried_and_bounded(
    db_conn: psycopg.AsyncConnection,
) -> None:
    flags = [
        {"tool": "Bash", "probability": 0.8, "blocked": False},
        {"tool": "Read", "probability": 0.97, "blocked": True},
    ]
    await _insert_run(db_conn, "r_ok", state="in_review", pr_url=PR, issue_number=11)
    await _results_event(
        db_conn,
        "r_ok",
        {"judge_flags": flags, "judge_flags_total": 30, "judge_blocked_total": 12},
    )
    # Hostile totals: more blocked than flags, and fewer blocked than listed.
    await _insert_run(db_conn, "r_hi", state="in_review", pr_url=PR, issue_number=12)
    await _results_event(
        db_conn, "r_hi", {"judge_flags": flags, "judge_flags_total": 2, "judge_blocked_total": 9}
    )
    await _insert_run(db_conn, "r_lo", state="in_review", pr_url=PR, issue_number=13)
    await _results_event(
        db_conn, "r_lo", {"judge_flags": flags, "judge_flags_total": 2, "judge_blocked_total": 0}
    )
    # Recorded before the decision (no field): every judge flag then was a block, so unlisted
    # flags count as blocked, never as "flagged, not blocked".
    await _insert_run(db_conn, "r_old", state="in_review", pr_url=PR, issue_number=14)
    await _results_event(db_conn, "r_old", {"judge_flags": flags[1:], "judge_flags_total": 1})
    await _insert_run(db_conn, "r_old_many", state="in_review", pr_url=PR, issue_number=15)
    await _results_event(
        db_conn, "r_old_many", {"judge_flags": [flags[1]] * 20, "judge_flags_total": 25}
    )
    res = _by_id((await _get(db_conn, "/api/runs")).json())
    assert res["r_ok"]["judge_flags"] == flags
    assert (res["r_ok"]["judge_flags_total"], res["r_ok"]["judge_blocked_total"]) == (30, 12)
    assert res["r_hi"]["judge_blocked_total"] == 1
    assert res["r_lo"]["judge_blocked_total"] == 1
    assert res["r_old"]["judge_blocked_total"] == 1
    assert res["r_old_many"]["judge_blocked_total"] == 25
    assert res["r_ok"]["judge_flags"][0]["blocked"] is False
