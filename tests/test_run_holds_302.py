"""TDD (#302): why the Gate holds a queued run, in plain words (``RunView.held_reason``).

The owner's run 06 sat "Queued · 1st in line" for minutes while Gate #6 held it: the sign-in had
less time left than the run's wall-clock limit. Every hold now carries a caption.
"""

from __future__ import annotations

from typing import Any

import pytest

from codaf.gate.evaluator import GateContext, GateEvaluator, TicketGateInput
from codaf.gate.holds import GateHold, auth_runway_hold, base_commit_hold, gate_hold, sandbox_hold

TICKET = TicketGateInput(
    factory_id="f1",
    issue_number=10,
    body_hash="h1",
    paths=["**"],
    depends_on=[12, 14],
    est_usd=5.0,
    approved_by="owner",
    approved_body_hash="h1",
    approved_paths=["**"],
    approved_depends_on=[12, 14],
)
CTX = GateContext(satisfied_dependencies={12, 14}, remaining_auth_ttl_seconds=50_000)


@pytest.mark.parametrize(
    ("ticket", "ctx", "check", "caption"),
    [
        ({"approved_by": None}, {}, "human_approval", "Waiting for your approval."),
        (
            {"body_hash": "h2"}, {}, "human_approval",
            "Its ticket changed after you approved it. Approve it again so it can start.",
        ),
        (
            {}, {"satisfied_dependencies": {14}}, "dependencies",
            "Waiting for issue #12 to be done first.",
        ),
        (
            {}, {"active_ticket_paths": [["src/**"]]}, "file_overlap",
            "Waiting for another run on this repo to finish: both may change the same files.",
        ),
        (
            {}, {"active_factory_runs": 4}, "concurrency",
            "Waiting for a free slot: this repo already has 4 runs working, its limit.",
        ),
        (
            {}, {"active_industry_runs": 10}, "concurrency",
            "Waiting for a free slot: the app already has 10 runs working, its limit.",
        ),
        (
            {}, {"factory_today_spend_usd": 22.0}, "spend_cap",
            "Waiting for tomorrow (UTC): about $5.00 more would pass this repo's daily spend cap"
            " of $25.00 ($22.00 spent today).",
        ),
        (
            {}, {"remaining_auth_ttl_seconds": 12_456}, "auth_runway",
            "Sign in again so this run can start: your Databricks sign-in ends in 3 h 27 min,"
            " before this run's 4 h time limit.",
        ),
    ],
)
def test_each_gate_check_holds_a_run_in_plain_words(
    ticket: dict[str, Any], ctx: dict[str, Any], check: str, caption: str
) -> None:
    t, c = TICKET.model_copy(update=ticket), CTX.model_copy(update=ctx)
    decision = GateEvaluator().evaluate(t, c)
    assert decision.failed_check == check

    hold = gate_hold(decision, t, c)
    assert (hold.check, hold.caption) == (check, caption)


@pytest.mark.parametrize(
    ("hold", "check", "caption"),
    [
        (auth_runway_hold(0, 14_400), "auth_runway",
         "Sign in to Databricks so this run can start."),  # signed out
        (base_commit_hold("acme/conn", "main"), "base_commit",
         "Waiting to read the newest commit of main on acme/conn. It tries again every minute."),
        (sandbox_hold("pf-box-1a2b"), "reusable_sandbox",  # #290: one run at a time
         "Waiting for Sandbox pf-box-1a2b: another run is using it, or it is still being set up."),
    ],
)
def test_the_holds_outside_the_gate_say_why(hold: GateHold, check: str, caption: str) -> None:
    assert (hold.check, hold.caption) == (check, caption)
