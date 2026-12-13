"""Deterministic 6-Check Gate enforcing TOCTOU approval, deps, overlap, caps, spend & runway."""

from __future__ import annotations

import fnmatch
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, Field

IN_APP_HARD_CONCURRENCY_CAP = 2

SHARED_MANIFESTS: frozenset[str] = frozenset(
    {
        "pyproject.toml",
        "uv.lock",
        "frontend/package.json",
        "frontend/package-lock.json",
        "package-lock.json",
        "tests/conftest.py",
    }
)


def _norm_pattern(p: str) -> str:
    cleaned = p.strip().replace("\\", "/")
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    cleaned = cleaned.lstrip("/")
    if cleaned.endswith("/"):
        return cleaned + "**"
    return cleaned


def _patterns_intersect(a: str, b: str) -> bool:
    na, nb = _norm_pattern(a), _norm_pattern(b)
    if na == nb or na in {"**", "*"} or nb in {"**", "*"}:
        return True
    # Direct fnmatch both ways (catches glob vs concrete file)
    if fnmatch.fnmatch(na, nb) or fnmatch.fnmatch(nb, na):
        return True
    # Prefix containment for directory globs like `src/**` vs `src/sub/file.py` or `src/sub/**`
    pa = na.split("*", 1)[0].rstrip("/")
    pb = nb.split("*", 1)[0].rstrip("/")
    if pa and pb:
        if pa == pb or pa.startswith(pb + "/") or pb.startswith(pa + "/"):
            return True
    return False


def paths_overlap(
    paths_a: list[str],
    paths_b: list[str],
    *,
    serialize_shared_manifests: bool = True,
) -> bool:
    """Return True if any normalized path/glob in paths_a intersects paths_b."""
    if not paths_a or not paths_b:
        return False
    for pa in paths_a:
        na = _norm_pattern(pa)
        for pb in paths_b:
            nb = _norm_pattern(pb)
            if not serialize_shared_manifests and na in SHARED_MANIFESTS and nb in SHARED_MANIFESTS:
                continue
            if _patterns_intersect(na, nb):
                return True
    return False


class TicketGateInput(BaseModel):
    factory_id: str
    issue_number: int
    body_hash: str
    paths: list[str] = Field(default_factory=list)
    depends_on: list[int] = Field(default_factory=list)
    est_usd: float = 5.0
    approved_by: str | None = None
    approved_body_hash: str | None = None
    approved_paths: list[str] | None = None
    approved_depends_on: list[int] | None = None


class GateContext(BaseModel):
    execution_target: Literal["sandbox", "in_app"] = "sandbox"
    factory_max_concurrency: int = 4
    industry_max_concurrency: int = 10
    active_factory_runs: int = 0
    active_industry_runs: int = 0
    active_in_app_runs: int = 0
    active_ticket_paths: list[list[str]] = Field(default_factory=list)
    serialize_shared_manifests: bool = True
    factory_today_spend_usd: float = 0.0
    industry_today_spend_usd: float = 0.0
    factory_daily_cap_usd: float = 25.0
    industry_daily_cap_usd: float = 50.0
    wall_clock_limit_seconds: int = 14400
    remaining_auth_ttl_seconds: int = 21600
    satisfied_dependencies: set[int] = Field(default_factory=set)


@dataclass(frozen=True, slots=True)
class GateDecision:
    allowed: bool
    failed_check: str | None = None
    reason: str = "ok"


class GateEvaluator:
    """Deterministic 6-check dispatch Gate applied strictly in order before every run."""

    def evaluate(self, ticket: TicketGateInput, ctx: GateContext) -> GateDecision:
        # 1. Human approval (TOCTOU-safe binding to body_hash, paths, depends_on)
        if not ticket.approved_by:
            return GateDecision(False, "human_approval", "Ticket has not been approved by owner")
        if (
            ticket.approved_body_hash != ticket.body_hash
            or list(ticket.approved_paths or []) != list(ticket.paths)
            or list(ticket.approved_depends_on or []) != list(ticket.depends_on)
        ):
            return GateDecision(
                False,
                "human_approval",
                "Ticket modified after approval (TOCTOU mismatch); owner re-approval required",
            )

        # 2. Dependencies (must all be closed completed or merged PR)
        unmet = [n for n in ticket.depends_on if n not in ctx.satisfied_dependencies]
        if unmet:
            return GateDecision(
                False,
                "dependencies",
                f"Waiting on unsatisfied dependencies: {unmet}",
            )

        # 3. File overlap against active tickets in same factory
        for active_paths in ctx.active_ticket_paths:
            if paths_overlap(
                ticket.paths,
                active_paths,
                serialize_shared_manifests=ctx.serialize_shared_manifests,
            ):
                return GateDecision(
                    False,
                    "file_overlap",
                    "Declared paths overlap an active running ticket",
                )

        # 4. Concurrency caps (hard cap 2 for in_app)
        if (
            ctx.execution_target == "in_app"
            and ctx.active_in_app_runs >= IN_APP_HARD_CONCURRENCY_CAP
        ):
            return GateDecision(
                False,
                "concurrency",
                f"in_app hard concurrency cap ({IN_APP_HARD_CONCURRENCY_CAP}) reached",
            )
        if (
            ctx.active_factory_runs >= ctx.factory_max_concurrency
            or ctx.active_industry_runs >= ctx.industry_max_concurrency
        ):
            return GateDecision(False, "concurrency", "Factory or industry concurrency cap reached")

        # 5. Spend caps (factory soft cap + industry cap)
        if (
            ctx.factory_today_spend_usd + ticket.est_usd > ctx.factory_daily_cap_usd
            or ctx.industry_today_spend_usd + ticket.est_usd > ctx.industry_daily_cap_usd
        ):
            return GateDecision(False, "spend_cap", "Daily factory or industry spend cap exceeded")

        # 6. Auth runway >= factory wall_clock_limit
        if ctx.remaining_auth_ttl_seconds < ctx.wall_clock_limit_seconds:
            return GateDecision(
                False,
                "auth_runway",
                "Remaining Databricks auth TTL is below factory wall_clock_limit",
            )

        return GateDecision(True)
