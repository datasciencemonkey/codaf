"""Auto-registered owner routes for partner validations (#374), in both editions.

They read and change only the validation record (``validation/record.py``). What an item's status,
the score, the stage and the next step are is always computed here on the server.
"""

from __future__ import annotations

from typing import Any, Final, Literal

from codaf.api.views import NextStepView, ValidationStage
from codaf.validation.record import Snapshot

# --- The stage and the next step --------------------------------------------------------------

_PROVE_STOPS = frozenset({"must_pass_failed", "must_pass_conflict", "score_too_low"})
_BAD = frozenset({"failed", "conflict"})
_UNPROVEN = frozenset({"open", "unclear", "claimed", "shown", "partly"})
_STEPS: Final[dict[str, tuple[Literal["you", "app", "databricks"], str]]] = {
    "describe_expectations": ("you", "Say in your own words what the integration should do."),
    "upload_demo": ("you", "Upload a recording that shows the product working with Databricks."),
    "upload_diagram": ("you", "Upload an architecture diagram of the integration."),
    "wait_for_files": ("app", "Your files are being checked."),
    "wait_for_demo": ("app", "Your demo is being read."),
    "confirm_points": ("you", "Confirm what the demo shows, or correct it."),
    "confirm_track": ("you", "Confirm the partner type. It decides which checklist applies."),
    "fix_item": ("you", "The evidence speaks against this item: {title}. Fix it or show more."),
    "prove_item": ("you", "Show more for this item: {title}."),
    "wait_for_checks": ("app", "Your evidence is being compared with the checklist."),
    "review_package": ("you", "Read exactly what will be sent, then approve it."),
    "send_package": ("you", "Send the package you approved."),
    "wait_for_databricks": (
        "databricks",
        "Ready for Databricks to review. A partner engineer makes the final decision.",
    ),
}


def _step(code: Any, item: Any = None) -> NextStepView:
    who, text = _STEPS[code]
    return NextStepView(
        code=code, who=who, text=text.format(title=item.title) if item else text,
        item_id=item.id if item else None,
    )


def stage_and_next_step(
    now: Snapshot, *, package_approved: bool = False
) -> tuple[ValidationStage, NextStepView]:
    """Where a validation stands, and the one thing to do next. Pure.

    The screens and the agent's state check both use this, so they never disagree.
    ``package_approved``: the owner approved the package as it would be built now.
    """
    if not now.is_open:
        return "send", _step("wait_for_databricks")
    if "expectations_not_confirmed" in now.stops:
        return "describe", _step("describe_expectations")

    states: dict[str, set[str]] = {}
    for file in now.files:
        states.setdefault(file["kind"], set()).add(file["state"])
    for kind in ("demo", "diagram"):
        if not states.get(kind, set()) & {"received", "checked"}:
            return "show", _step(f"upload_{kind}")
    # Work that waits for a time can wait for hours, so only this holds the owner up
    busy = {w["kind"] for w in now.work if w["state"] in ("ready", "running")}
    if any("checked" not in states[kind] for kind in ("demo", "diagram")):
        return "show", _step("wait_for_files")
    if "read_demo" in busy:
        return "show", _step("wait_for_demo")
    if any(p["state"] == "proposed" for p in now.points):
        return "show", _step("confirm_points")
    if "track_not_confirmed" in now.stops:
        return "show", _step("confirm_track")

    if _PROVE_STOPS & set(now.stops):
        must = [r for r in now.results if r.item.must_pass]
        rest = [r for r in now.results if r.item.proof and not r.item.must_pass]
        for r in must:
            if r.status in _BAD:
                return "prove", _step("fix_item", r.item)
        if busy:
            return "prove", _step("wait_for_checks")
        for r in must + rest:
            if r.status in _UNPROVEN:
                return "prove", _step("prove_item", r.item)
        # Only a failed item that is not must-pass can still hold the score down
        failed = next((r.item for r in rest if r.status in _BAD), None)
        return "prove", _step("fix_item" if failed else "wait_for_checks", failed)
    if busy:
        return "review", _step("wait_for_checks")
    if package_approved:
        return "send", _step("send_package")
    return "review", _step("review_package")
