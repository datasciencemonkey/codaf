"""Where a validation stands, and the one thing to do next (#513).

Pure functions over a ``record.Snapshot``: no database, no request. The screens, the list and the
agent get it through ``api/validations.py``, which adds what only ``package.py`` knows. This module
may not import that one: it is the door out, and only the owner's request handler may open it.

The partner gives three things: what they say, the demo and the diagram (#567). So the only steps
are those, waits, the partner type, the review and the send. What the app saw in the demo is no
step: it is compared at once, and the partner may correct it. Nothing asks for an item, an answer,
code or logs, and what was not compared is a sentence at the review.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable
from typing import Any, Final, Literal

from codaf.api.views import NextStepView, RefusedFileView, ValidationStage
from codaf.validation import compared, record
from codaf.validation.file_checks import MAX_DEMO_SECONDS
from codaf.validation.record import Row, Snapshot

_STEPS: Final[dict[str, tuple[Literal["you", "app", "databricks"], str]]] = {
    "describe_expectations": ("you", "Say in your own words what the integration should do."),
    "upload_demo": ("you", "Upload a recording that shows the product working with Databricks."),
    "upload_diagram": ("you", "Upload an architecture diagram of the integration."),
    # In place of the two above, while a file that was refused is all there is (#511). Its name and
    # the reason are in ``refused_file``: the agent reads these words, and a name can say anything
    "refused_demo": (
        "you", "Your recording could not be used. Upload another one that shows the product working"
        " with Databricks."
    ),
    "refused_diagram": (
        "you", "Your diagram could not be used. Upload another one of the integration's"
        " architecture."
    ),
    "wait_for_files": ("app", "Your files are being checked."),
    "wait_for_demo": ("app", "Your demo is being read."),
    "confirm_track": ("you", "Confirm the partner type. It decides which checklist applies."),
    "wait_for_checks": ("app", "Your evidence is being compared with the checklist."),
    "check_again": (
        "you",
        "Your file could not be checked. Check again. If that does not help, upload it again.",
    ),
    "review_package": ("you", "Read exactly what will be sent, then approve it."),
    "send_package": ("you", "Send the package you approved."),
    # Nothing tells Databricks, so it is still the partner's turn, until a receipt exists (#381).
    # The app cannot see if they did, so this has to stay true if they have (#511)
    "wait_for_databricks": (
        "you",
        "Your package was put in your outbox. Tell your Databricks partner contact that it is"
        " ready, if you have not yet.",
    ),
    # By their own word only: never that Databricks has it
    "told_databricks": (
        "databricks",
        "You said that you told Databricks about your package. There is nothing more to do here"
        " for now.",
    ),
}


# In place of a step's own words, when there is a reason the owner should know
_SIGN_IN_AGAIN = (
    "you", "Your sign-in to Databricks has expired, so this is paused. Reload the page to go on."
)
_SUGGESTION_COMES = (
    "you", "Confirm the partner type. A suggestion will be here in a few seconds, or choose now."
)
_NEEDS_GRANT = (
    "you", "A check needs access that you do not have. Ask an admin for it, then check again."
)


def _soon(rows: list[Row]) -> str:
    """How long the pause of the row that goes on first is in all, as it is stored, so that it
    stays true while it is on a page."""
    pauses = [(due, w["updated_at"]) for w in rows if (due := record.tries_again_at(w))]
    due, since = min(pauses, default=(None, None))
    minutes = math.ceil((due - since).total_seconds() / 60) if due and since else 0
    return "a minute" if minutes <= 1 else f"{minutes} minutes"


def _trying_again(what: str, rows: list[Row]) -> tuple[Any, str]:
    """Words for rows that a temporary problem paused."""
    return "app", (
        f"{what} hit a temporary problem. The app tries it again by itself within {_soon(rows)}."
        " You don't need to do anything."
    )


def _step(code: Any, words: tuple[Any, str] | None = None) -> NextStepView:
    who, text = words or _STEPS[code]
    return NextStepView(
        code=code, who=who, text=text, item_id=None, fact_id=None, question_id=None,
        refused_file=None,
    )


def _upload(now: Snapshot, kind: str) -> NextStepView:
    """The first file of this kind, or another one if the newest was refused: that one is named,
    or the partner would think that it was lost."""
    refused = [f for f in now.files if f["kind"] == kind and f["state"] == "rejected"]
    if not refused:
        return _step(f"upload_{kind}")
    step = _step(f"upload_{kind}", words=_STEPS[f"refused_{kind}"])
    return step.model_copy(update={"refused_file": RefusedFileView(
        **{k: refused[-1][k] for k in ("file_id", "name", "reject_code")},
        demo_limit_s=MAX_DEMO_SECONDS)})


_ANOTHER_NAME = (
    " The name of your product was not found in what you recorded. If a recording shows another"
    " product, remove it under Your files and upload the right one. If your product has another"
    " name there, just go on, and say so in your description."
)
# The same at the review, where Approve has to stay near on a phone (#512)
_ANOTHER_NAME_SHORT = (
    " The name of your product was not found in your recording. If it is the wrong recording,"
    " remove it under Your files."
)
# Words that many product names have, so that they do not tell one product from another
_ANY_PRODUCT = frozenset(
    "databricks the and for with app apps application data cloud connector connect integration"
    " platform server service services software tool tools suite solution analytics agent sync"
    " mcp api sdk inc llc ltd gmbh corp company labs technologies systems".split()
)


def _not_named(now: Snapshot) -> bool:
    """Whether nothing read in a demo names the product or the partner.

    It is only ever a question: a product can be renamed or have two names, and a short clip need
    not name it, so one clip that does is enough. Any telling word of either name counts. The first
    answer about a moment of a clip that is still here is the answer to this.
    """
    read = [p for p in now.points
            if p.get("source") == "demo" and p.get("file_id") in now.basis.checked_files]
    if any(p["state"] != "proposed" for p in read):
        return False

    def words(text: Any) -> list[str]:
        return re.findall(r"[^\W_]+", str(text or "").casefold())

    shown = "".join(
        word for p in read for part in ("title", "detail", "evidence_text")
        for word in words(p.get(part))
    )
    product, partner = (words(now.validation[k]) for k in ("product_name", "partner_name"))
    telling = {w for w in product + partner if len(w) > 2 and w not in _ANY_PRODUCT}
    return bool(shown) and not any(w in shown for w in {*telling, "".join(product)})


def _check_again(failed: list[Row]) -> NextStepView:
    needs_grant = any(w["error_code"] == "needs_grant" for w in failed)
    return _step("check_again", words=_NEEDS_GRANT if needs_grant else None)


def _comparing(now: Snapshot) -> tuple[Any, str]:
    """What the app does, and why in a check after the first (#464): it owes a new look
    (``compared.unfinished``), and nothing can be approved before it. Not what opened it: a new
    check and the yearly date in an open one owe the same. Then the count, while there is one."""
    who, text = _STEPS["wait_for_checks"]
    if compared.unfinished(now):
        text = text.removesuffix(".") + " again before you can approve the package."
    if now.comparison is not None:
        done, total = now.comparison
        text += f" {done} of {total} item{'s' if total != 1 else ''} done."
    return who, text


_READERS = ("read_demo", *record.EVIDENCE_KINDS)


def _readers(now: Snapshot, state: str) -> list[Row]:
    """The reader rows in this state that have no newer row, and read what counts now."""
    return [w for w in compared.newest_rows(now)
            if w["state"] == state and w["kind"] in _READERS]


_SEEN_EARLY = (
    "One of your files seems to show a password or a token. Under Your files you see where. If it"
    " is real, make it invalid now. "
)
_LOOK_FIRST: Final = (
    "you", "One of your files seems to show a password or a token. Look at it, then approve the"
    " package.",
)


def _not_compared(now: Snapshot) -> str:
    """What could still be compared, in one sentence at the review. It holds nothing, and the
    package says it too. Short: Approve has to stay near on a phone (#512). Nobody is asked for logs
    that have no rows yet, or no warehouse to run on. What failed twice is not named again, because
    the check may never work."""
    missing = [
        m for m in compared.not_compared(now) if not m["row"] or not (
            m["row"]["error_code"] in compared.NO_WAREHOUSE
            or m["row"]["state"] == "waiting" and not m["row"]["error_code"])
    ]
    paused = [m["row"] for m in missing if m["row"] and m["row"]["state"] == "waiting"]
    # Nothing is compared with a demo before it was read
    paused += [w for w in _readers(now, "waiting") if w["kind"] == "read_demo"]
    if any(w.get("waiting_for") == "owner" for w in paused):
        return " Some of your evidence waits for a new sign-in. Reload the page, or go on."
    if paused:
        return (" Some of your evidence is not compared yet. The app tries again by itself within"
                f" {_soon(paused)}. You can wait, or go on.")
    if any(m["tries"] < 2 for m in missing):
        return " Some of your evidence was not compared. You can check again, or go on."
    return ""


def _asked_otherwise(now: Snapshot) -> str:
    """The partner's words changed since the answers, which could be others now. Only when no
    comparison goes on, or waits to."""
    if any(w["kind"] in record.EVIDENCE_KINDS and (
        w["state"] in ("ready", "running") or w["state"] == "waiting" and w["error_code"]
    ) for w in compared.live_rows(now)) or not compared.could_differ(now):
        return ""
    return " Your words changed after the comparison. You can check again, or go on."


def _review(now: Snapshot) -> NextStepView:
    """The package, with a word about what the partner could still do. Nothing of it is needed."""
    step = _step("review_package")
    step.text += _not_compared(now) or _asked_otherwise(now)
    if _not_named(now):
        step.text += _ANOTHER_NAME_SHORT
    if any(q["answer"] is None for q in now.questions):
        step.text += " A question you copied in from Databricks has no answer yet."
    return step


def _log_items_failed(now: Snapshot) -> bool:
    """Whether a search of the logs could not be made for an item that still counts. Another one
    can work, for example once an admin gave access, so Check is the thing to do."""
    return any(
        w["kind"] == "log_check"
        and set(compared.owed(now, w["kind"], w["input"], w.get("work_id")))
        & set(w["input"].get("item_ids", ()) if w["state"] == "failed"
              else w["input"].get("failed_items") or ())
        for w in _readers(now, "failed") + _readers(now, "waiting")
    )


def check_note(now: Snapshot) -> str | None:
    would = record.check_would(now) if now.observations else None
    if would is None or would - {"log_check"} or _log_items_failed(now):
        return None
    return (
        "Nothing else changed since the last check, so checking again only searches your logs"
        " again." if would else
        "Nothing changed since the last check, so checking again would give the same answers."
    ) + " Upload another file, correct a moment or change an answer first."


def asks_for_check(step: NextStepView) -> bool:
    """Whether the step's own words ask for "Check again". Then the page has to offer it, whatever
    step it is (#531): a note in its place would leave the partner with nothing to press."""
    return re.search(r"\bcheck again\b", step.text, re.IGNORECASE) is not None


def stage_and_next_step(
    now: Snapshot, *, package_approved: bool, has_open_place: Callable[[Snapshot], bool],
) -> tuple[ValidationStage, NextStepView]:
    """Where a validation stands, and the one thing to do next. Pure.

    The screens and the agent's state check both use this, so they never disagree.
    ``package_approved``: the owner approved the package as it would be built now.
    ``has_open_place``: whether a file seems to show a password or a token that the partner said
    nothing about (#510). It is told at once, before whatever the step is (#525).
    """
    stage, step = _stands(
        now, package_approved=package_approved, has_open_place=has_open_place)
    if now.is_open and step.text != _LOOK_FIRST[1] and has_open_place(now):
        step = step.model_copy(update={"text": _SEEN_EARLY + step.text})
    return stage, step


def _stands(
    now: Snapshot, *, package_approved: bool, has_open_place: Callable[[Snapshot], bool],
) -> tuple[ValidationStage, NextStepView]:
    if not now.is_open:
        words = _STEPS["told_databricks"] if now.cycle["told_at"] else None
        return "send", _step("wait_for_databricks", words=words)
    if "expectations_not_confirmed" in now.stops:
        return "describe", _step("describe_expectations")

    states: dict[str, set[str]] = {}
    for file in now.files:
        states.setdefault(file["kind"], set()).add(file["state"])
    for kind in ("demo", "diagram"):
        if not states.get(kind, set()) & {"received", "checked"}:
            return "show", _upload(now, kind)
    work = compared.live_rows(now)
    busy = {w["kind"] for w in work if w["state"] in ("ready", "running")}
    # Work that waits for a sign-in goes on only when the owner does something
    signed_out = {w["kind"] for w in work if w.get("waiting_for") == "owner"}
    being_checked = {
        w["input"].get("file_id"): w for w in work
        if w["kind"] == "check_file" and w["state"] in ("ready", "running", "waiting")
    }
    unchecked = [kind for kind in ("demo", "diagram") if "checked" not in states[kind]]
    for kind in unchecked:
        if not any(f["file_id"] in being_checked for f in now.files
                   if f["kind"] == kind and f["state"] == "received"):
            return "show", _check_again([
                w for w in work if w["kind"] == "check_file" and w["state"] == "failed"
            ][-1:])
    if unchecked:
        if "check_file" in signed_out:
            return "show", _step("wait_for_files", words=_SIGN_IN_AGAIN)
        paused = all(w["state"] == "waiting" for w in being_checked.values())
        if paused:
            return "show", _step("wait_for_files", words=_trying_again(
                "Checking your file", list(being_checked.values())))
        return "show", _step("wait_for_files")
    if "read_demo" in signed_out:
        return "show", _step("wait_for_demo", words=_SIGN_IN_AGAIN)
    if "read_demo" in busy:
        return "show", _step("wait_for_demo")
    look = ("review", _step("review_package", words=_LOOK_FIRST)) if has_open_place(now) else None
    if package_approved:
        return look or ("send", _step("send_package"))
    if "track_not_confirmed" in now.stops:
        step = _step("confirm_track", words=_SUGGESTION_COMES if "propose_track" in busy else None)
        if _not_named(now):
            step.text += _ANOTHER_NAME
        return "show", step
    if rows := compared.being_read(now):
        return "review", _wait(now, rows)
    return look or ("review", _review(now))


def _wait(now: Snapshot, rows: list[Row]) -> NextStepView:
    """For what a send waits for (``compared.being_read``)."""
    if any(w["waiting_for"] == "owner" for w in rows):
        return _step("wait_for_checks", words=_SIGN_IN_AGAIN)
    if not any(w["state"] in ("ready", "running") for w in rows):
        return _step("wait_for_checks", words=_trying_again("Comparing your evidence", rows))
    if all(w["kind"] == "check_file" for w in rows):
        return _step("wait_for_files")
    return _step("wait_for_checks", words=_comparing(now))
