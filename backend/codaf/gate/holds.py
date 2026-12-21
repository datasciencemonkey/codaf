"""Why a queued run has not started, in plain words (#302): ``RunView.held_reason``.

The worker keeps the hold of each queued run its last dispatch pass left queued
(``FactoryWorker.holds``); the Floor reads the install-level holds (GitHub, the sign-in, a
paused worker) per request, as it does ``needs_you``.
"""

from __future__ import annotations

from dataclasses import dataclass

from codaf.gate.evaluator import GateContext, GateDecision, TicketGateInput


@dataclass(frozen=True, slots=True)
class GateHold:
    check: str  # a Gate check name (``GateDecision.failed_check``) or a hold outside the Gate
    caption: str


def _duration(seconds: int) -> str:
    hours, minutes = divmod(max(0, seconds) // 60, 60)
    if hours and minutes:
        return f"{hours} h {minutes} min"
    return f"{hours} h" if hours else f"{max(1, minutes)} min"


def _issues(numbers: list[int]) -> str:
    tags = [f"#{n}" for n in numbers]
    if not tags:  # a custom Gate's dependency rule
        return "its dependencies"
    if len(tags) == 1:
        return f"issue {tags[0]}"
    return f"issues {', '.join(tags[:-1])} and {tags[-1]}"


def _usd(amount: float) -> str:
    return f"${amount:,.2f}"


def auth_runway_hold(ttl_seconds: int, limit_seconds: int) -> GateHold:
    """Gate #6: signed out (no time left), or the sign-in ends before the run's limit would."""
    if ttl_seconds <= 0:
        return GateHold("auth_runway", "Sign in to Databricks so this run can start.")
    return GateHold(
        "auth_runway",
        f"Sign in again so this run can start: your Databricks sign-in ends in"
        f" {_duration(ttl_seconds)}, before this run's {_duration(limit_seconds)} time limit.",
    )


def base_commit_hold(repo: str, branch: str) -> GateHold:
    """After the Gate: the default branch's commit could not be read yet (a transient error)."""
    return GateHold(
        "base_commit",
        f"Waiting to read the newest commit of {branch} on {repo}. It tries again every minute.",
    )


def sandbox_hold(name: str) -> GateHold:
    """After the Gate (#290): the owner's reusable Sandbox takes one run at a time."""
    return GateHold(
        "reusable_sandbox",
        f"Waiting for Sandbox {name}: another run is using it, or it is still being set up.",
    )


def gate_hold(decision: GateDecision, ticket: TicketGateInput, ctx: GateContext) -> GateHold:
    """The words for a Gate ``decision`` that did not allow ``ticket`` under ``ctx``."""
    check = str(decision.failed_check)
    if check == "human_approval":
        if not ticket.approved_by:
            return GateHold(check, "Waiting for your approval.")
        return GateHold(
            check, "Its ticket changed after you approved it. Approve it again so it can start."
        )
    if check == "dependencies":
        unmet = [n for n in ticket.depends_on if n not in ctx.satisfied_dependencies]
        return GateHold(check, f"Waiting for {_issues(unmet)} to be done first.")
    if check == "file_overlap":
        return GateHold(
            check,
            "Waiting for another run on this repo to finish: both may change the same files.",
        )
    if check == "concurrency":
        repo_full = ctx.active_factory_runs >= ctx.factory_max_concurrency
        where, active = (
            ("this repo", ctx.active_factory_runs) if repo_full
            else ("the app", ctx.active_industry_runs)
        )
        return GateHold(
            check, f"Waiting for a free slot: {where} already has {active} runs working, its limit."
        )
    if check == "spend_cap":
        repo_over = ctx.factory_today_spend_usd + ticket.est_usd > ctx.factory_daily_cap_usd
        where, spent, cap = (
            ("this repo's", ctx.factory_today_spend_usd, ctx.factory_daily_cap_usd) if repo_over
            else ("the app's", ctx.industry_today_spend_usd, ctx.industry_daily_cap_usd)
        )
        return GateHold(
            check,
            f"Waiting for tomorrow (UTC): about {_usd(ticket.est_usd)} more would pass {where}"
            f" daily spend cap of {_usd(cap)} ({_usd(spent)} spent today).",
        )
    if check == "auth_runway":
        return auth_runway_hold(ctx.remaining_auth_ttl_seconds, ctx.wall_clock_limit_seconds)
    return GateHold(check, decision.reason)
