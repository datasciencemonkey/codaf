"""Auto-registered owner routes for partner validations (#374), in both editions.

* ``GET``, ``PUT /api/validations/settings``: the private volume, the outbox and the warehouse.
* ``GET /api/validations`` lists the owner's validations; ``POST`` starts one.
* ``GET /api/validations/{id}`` is one validation with its newest cycle. Every write below it
  answers with the same ``ValidationView`` as it stands after the write.
* ``GET /api/validations/{id}/stream``: a ``changed`` frame when the page connects and whenever
  the validation changes after that (``api/_validation_signals.py``), plus a keepalive. It runs
  no query while it is open. The page reads the validation again on a frame.
* ``POST .../files`` streams the file to the owner's private volume, and only then records it.
  ``GET .../files/{file_id}/content`` plays a checked file back.
* ``GET .../package`` is exactly what would be sent. ``approve`` and ``send`` go through
  ``validation/package.py``, the one door to the outbox; only this module may import it.
* ``GET .../package/content`` is the package that was sent, for the partner to hand over (#515).
* ``POST .../questions`` takes what the partner copied in from Databricks after a send. It opens
  the next check, or adds to the open one. The app itself has no link to Databricks.
* ``POST .../check`` creates work for everything that is not settled. A change that creates work,
  or sets a date, wakes the background runner (``validation/runner.py``) once it is committed.

Volumes are read and written with the owner's own token, from the request.

Every handler passes the signed-in owner to the record (``validation/record.py``), which answers
``not_found`` for anything of anyone else's, exactly as for an id that does not exist. An item's
status, the score, the stage and the next step are computed here on the server; no request sets
one. A refusal is ``{"detail": {"code", "message"}}`` (``ANSWERS``), and never carries a database
error. Guarded like every route by ``TrustBoundaryMiddleware``.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import math
import os
import re
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Coroutine
from datetime import datetime
from functools import partial
from typing import Annotated, Any, BinaryIO, Final, Literal, TypeVar
from urllib.parse import quote

import psycopg
from fastapi import APIRouter, Depends, Header, Path, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from fastapi.routing import APIRoute
from fastapi.sse import EventSourceResponse, ServerSentEvent
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from starlette.requests import ClientDisconnect
from starlette.responses import StreamingResponse
from starlette.types import Receive, Scope, Send

from codaf.api import _validation_signals as signals
from codaf.api.views import (
    AlertView,
    ChecklistItemView,
    CitationView,
    ComparisonView,
    CopiedQuestionView,
    EvidenceView,
    FactView,
    FileView,
    MomentView,
    NextStepView,
    NotComparedView,
    PackageApprovalEndedView,
    PackageChangeView,
    PackageEarlierItemView,
    PackageEarlierView,
    PackageEvidenceView,
    PackageFactView,
    PackageFileView,
    PackageItemView,
    PackageLeftOutPointView,
    PackageManifestView,
    PackageNotRealView,
    PackagePagesView,
    PackagePageView,
    PackagePointView,
    PackageQuestionView,
    PackageView,
    PointView,
    RefusedFileView,
    SeenSecretView,
    Track,
    ValidationChangedView,
    ValidationCycleView,
    ValidationErrorView,
    ValidationFileKind,
    ValidationSettingsView,
    ValidationStage,
    ValidationSummaryView,
    ValidationsView,
    ValidationView,
    ValidationWorkView,
    View,
    WorkItemErrorView,
)
from codaf.db.pool import DbTarget, request_db_connection
from codaf.observability import emit_security_audit
from codaf.tasks import stop_tasks
from codaf.validation import compared, log_checks, package, record, rewording, volumes
from codaf.validation.file_checks import MAX_BYTES, MAX_DEMO_SECONDS, secret_in
from codaf.validation.gateway import AuthExpired, GatewayError, TemporaryFailure
from codaf.validation.log_checks import USER_AGENT_HELP
from codaf.validation.record import RecordError, Row, Snapshot
from codaf.validation.status import FILE_SOURCES, ItemResult

logger = logging.getLogger(__name__)

# --- The stage and the next step --------------------------------------------------------------

_PROVE_STOPS = frozenset(
    {"must_pass_failed", "must_pass_conflict", "question_unanswered", "score_too_low"}
)
_BAD = frozenset({"failed", "conflict"})
_UNPROVEN = frozenset({"open", "unclear", "claimed", "shown", "partly"})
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
    "confirm_points": ("you", "Confirm what the demo shows, or correct it."),
    "confirm_track": ("you", "Confirm the partner type. It decides which checklist applies."),
    "fix_item": (  # ``_fix`` has better words, by what it is that speaks against the item
        "you", "The evidence speaks against this item: {title}. It counts until you fix or remove"
        " it."
    ),
    "prove_item": ("you", "Show more for this item: {title}."),
    # Before either of the two above, while nobody said whether the item applies (#455)
    "answer_question": (
        "you", "Answer this first: {question} This item depends on it: {title}."
    ),
    # A question that the partner copied in (#451). Another one than the checklist's own, above
    "answer_databricks": (
        "you", "Answer the question you copied in from Databricks. It is about this item: {title}."
    ),
    "wait_for_checks": ("app", "Your evidence is being compared with the checklist."),
    "check_again": (
        "you",
        "A check did not finish. Check again. If that does not help, show it another way.",
    ),
    "review_facts": (
        "you", "Your answers rule out every item, so nothing can be checked. Go over them again."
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
_NO_WAREHOUSE = (
    "you", "No SQL warehouse is running, so your logs were not searched. Start one, then check"
    " again."
)
_WHY_FAILED: Final = {
    "needs_grant": (
        "you", "A check needs access that you do not have. Ask an admin for it, then check again."
    ),
    **dict.fromkeys(compared.NO_WAREHOUSE, _NO_WAREHOUSE),
}


def _trying_again(what: str, rows: list[Row]) -> tuple[Any, str]:
    """Words for rows that a temporary problem paused. The time is the stored one of the row that
    goes on first: how long its pause is in all, so that it stays true while it is on a page."""
    pauses = [(due, w["updated_at"]) for w in rows if (due := record.tries_again_at(w))]
    due, since = min(pauses, default=(None, None))
    minutes = math.ceil((due - since).total_seconds() / 60) if due and since else 0
    soon = "a minute" if minutes <= 1 else f"{minutes} minutes"
    return "app", (
        f"{what} hit a temporary problem. The app tries it again by itself within {soon}."
        " You don't need to do anything."
    )


def _step(code: Any, item: Any = None, words: tuple[Any, str] | None = None) -> NextStepView:
    who, text = words or _STEPS[code]
    return NextStepView(
        code=code, who=who, text=text.format(title=item.title) if item else text,
        item_id=item.id if item else None, fact_id=None, question_id=None, refused_file=None,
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


def _answer_databricks(now: Snapshot) -> NextStepView | None:
    """The first copied question without an answer. The words never repeat what was pasted: the
    agent reads them too."""
    asked = next((q for q in now.questions if q["answer"] is None), None)
    if asked is None:
        return None
    items = {r.item.id: r.item for r in now.results}
    item = items.get(asked["item_id"])
    title = _question_title(asked)
    words = _STEPS["answer_databricks"][1]
    if title is None:
        words = words.partition(" It is about")[0]
    step = NextStepView(
        code="answer_databricks", who="you", text=words.format(title=title),
        item_id=item.id if item else None, fact_id=None, question_id=asked["question_id"],
        refused_file=None,
    )
    return step


def _question_title(asked: Row) -> str | None:
    item_id = asked["item_id"]
    return package._item_of(asked["checklist"], item_id)["title"] if item_id else None


def _ask(now: Snapshot, result: ItemResult) -> NextStepView:
    """The first open question of an item that applies only if the answer is yes. A no takes the
    item away, so nothing else about the item is asked for before that."""
    fact_id = result.unanswered[0]
    questions = {f.id: f.question for f in now.checklist.facts} if now.checklist else {}
    who, text = _STEPS["answer_question"]
    return NextStepView(
        code="answer_question", who=who, item_id=result.item.id, fact_id=fact_id, question_id=None,
        text=text.format(question=questions[fact_id], title=result.item.title), refused_file=None,
    )


_FIX_FILE = "A file you uploaded speaks against this item: {title}. It counts until you remove it."
_FIX_FILES = (
    "Files you uploaded speak against this item: {title}. They count until you remove them."
)
_FIX_CODE = "Your code speaks against this item: {title}. Fix it, then check your latest code."
_FIX_LOGS = (
    "Your logs speak against this item: {title}. Fix it, run the product again, then check your"
    f" logs. What it did in the last {log_checks.WINDOW.days} days counts."
)
_FIX_SET_UP = (
    "What is set up in your workspace speaks against this item: {title}. Change it, then check"
    " your logs."
)


def _fix(now: Snapshot, item: Any) -> NextStepView:
    """What clears this item: more proof beside what speaks against it never does (#439). The words
    name no file: the agent reads them, and a name is the partner's."""
    against = [o for o in compared.counting(now)
               if o["item_id"] == item.id and o["observation"] == "contradicts"]
    logs = [o for o in against if o["source"] == "log"]
    # An uploaded bundle is a file to remove; its next version is another upload
    code = [o for o in against if o["source"] == "repo" and not now.cycle["source_file_id"]]
    files = len(against) - len(logs) - len(code)
    check = log_checks.CHECKS.get(item.id)
    logs_words = _FIX_LOGS if check is None or check.tables else _FIX_SET_UP
    found = [(name, words) for name, there, words in (
        ("your files", files, _FIX_FILES if files > 1 else _FIX_FILE),
        ("your code", code, _FIX_CODE),
        ("your logs", logs, logs_words),
    ) if there]
    if len(found) < 2:
        return _step("fix_item", item, ("you", found[0][1]) if found else None)
    *first, last = (name for name, _ in found)
    return _step("fix_item", item, ("you", (
        f"{', '.join(first).capitalize()} and {last} speak against this item: {{title}}."
        " Each of them counts until you fix or remove it."
    )))


_ANOTHER_NAME = (
    " The name of your product was not found in what you recorded. If a recording shows another"
    " product, remove it under Your files and upload the right one. If your product has another"
    " name there, just go on, and say so in your description."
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
    not name it, so one clip that does is enough. Any telling word of either name counts. It is
    asked once: the first answer about a moment of a clip that is still here is the answer to this.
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


def _about(now: Snapshot, result: ItemResult) -> NextStepView:
    """What to do about an item: whether it applies comes first."""
    if result.unanswered:
        return _ask(now, result)
    return _fix(now, result.item) if result.status in _BAD else _step("prove_item", result.item)


def _comparing(now: Snapshot) -> tuple[Any, str] | None:
    if now.comparison is None:
        return None
    done, total = now.comparison
    who, text = _STEPS["wait_for_checks"]
    return who, f"{text} {done} of {total} item{'s' if total != 1 else ''} done."


_READERS = ("read_demo", *record.EVIDENCE_KINDS)


def _readers(now: Snapshot, state: str) -> list[Row]:
    """The reader rows in this state that have no newer row, and read what counts now."""
    return [w for w in compared.newest_rows(now)
            if w["state"] == state and w["kind"] in _READERS]


def _missed(now: Snapshot, rows: list[Row]) -> list[tuple[Row, str, str]]:
    """What failed or paused readers were to look at and could still prove: row, item, source."""
    kinds = {f["file_id"]: f["kind"] for f in now.files}
    # Any clip is watched like a demo, whatever it was uploaded as
    sources = {"repo_review": "repo", "log_check": "log", "match_evidence": "demo"}
    unmet = {r.item.id: {s for group in r.unmet for s in group} for r in now.results
             if r.status in _UNPROVEN}
    return [
        (w, item_id, source)
        for w in rows
        # What it did answer, it would only answer the same
        for item_id in compared.owed(now, w["kind"], w["input"], w.get("work_id"))
        if (source := sources.get(w["kind"])
            or record.FILE_SOURCE.get(kinds.get(w["input"]["file_id"], ""), ""))
        in unmet.get(item_id, ())
    ]


_ANOTHER_WAY = (
    "you", "A check for this item failed twice, so show it another way: {title}."
)
# A pause without a warehouse lasts up to 21 minutes, and the owner may have none to start. So it
# never holds the step: the owner is told, and goes on
_WAREHOUSE = frozenset(compared.NO_WAREHOUSE)
_LOGS_OR_ANOTHER_WAY = (
    "you", "Your logs were not searched, because no SQL warehouse is running. Start one, then"
    " check your logs, or show this item another way: {title}."
)
_ANOTHER_ONE = {
    "demo": "upload another recording", "diagram": "upload another diagram",
    "document": "upload another file", "repo": "point to another public repository",
    "log": "check your logs again later",
}
# What to do when the owner cannot do what a failed check needs
_NOT_POSSIBLE = " If that is not possible, check again anyway, and then"
_GOES_ON = f"{_NOT_POSSIBLE} the app goes on without it."
_SENDS_WITHOUT = f"{_NOT_POSSIBLE} you can still send. The package says what was not compared."
_BY_HAND = (
    " If that does not help, press \u201cAdd something we missed\u201d under Your demo, and say"
    " what it shows."
)


def _check_again(failed: list[Row], or_else: str = "") -> NextStepView:
    """``or_else`` follows a reason that the owner may not be able to do anything about."""
    why = next((_WHY_FAILED[w["error_code"]] for w in failed
                if w.get("error_code") in _WHY_FAILED), None)
    return _step("check_again", words=(why[0], why[1] + or_else) if why else None)


def _given_up(now: Snapshot, work: Row, item_id: str) -> bool:
    """Whether the step goes on without this look at the item: no warehouse runs, or two tries in a
    row failed. The owner asked for the second one, and the check may never work."""
    if work["error_code"] in _WAREHOUSE:
        return True
    tries = 0
    for w in reversed(compared.live_rows(now)):  # newest first
        if (
            w["kind"] != work["kind"] or w["state"] == "cancelled"
            or w["input"].get("file_id") != work["input"].get("file_id")
            or item_id not in (w["input"].get("item_ids") or ())
        ):
            continue
        if w["state"] != "failed":
            break
        tries += 1
    return tries >= 2


def _next_to_show(now: Snapshot, unproven: list[ItemResult], rows: list[Row]) -> NextStepView:
    """The next item to show. ``rows``: the failed and paused readers that were given up."""
    failed: dict[str, dict[str, Row]] = {}  # by item and source
    for w, item_id, source in _missed(now, rows):
        failed.setdefault(item_id, {})[source] = w

    def untried(r: ItemResult) -> set[str]:
        return {source for group in r.unmet for source in group} - {*failed.get(r.item.id, ())}

    # What the partner has only told us comes late: asking for it again leads nowhere. Last is what
    # nothing but the failed checks can show
    first = min(unproven, key=lambda r: (not untried(r), r.status == "claimed"))
    tried = failed.get(first.item.id, {})
    if first.unanswered or not tried:
        return _about(now, first)
    if untried(first):
        no_warehouse = any(w["error_code"] in _WAREHOUSE for w in tried.values())
        return _step(
            "prove_item", first.item, _LOGS_OR_ANOTHER_WAY if no_warehouse else _ANOTHER_WAY)
    if {w["error_code"] for w in tried.values()} <= {*_WHY_FAILED} - _WAREHOUSE:
        return _check_again([*tried.values()])
    helps = [
        "start a SQL warehouse and check your logs" if w["error_code"] in _WAREHOUSE
        else "ask an admin for the access that is missing, then check again"
        if w["error_code"] in _WHY_FAILED else _ANOTHER_ONE[source]
        for source, w in tried.items()
    ]
    return _step("prove_item", first.item, ("you", (
        "Every check that can show this item failed: {title}. What can help:"
        f" {', or '.join(dict.fromkeys(helps))}."
    )))


def has_open_place(now: Snapshot) -> bool:
    """A file seems to show a password or a token, and the partner said nothing about it (#510)."""
    return bool(package.open_places(now))


_LOOK_FIRST: Final = (
    "you", "One of your files seems to show a password or a token. Look at it, then approve the"
    " package.",
)


def _review(now: Snapshot) -> NextStepView:
    """The package, with a word about logs that no warehouse was there to search."""
    row = next((
        m["row"] for m in compared.not_compared(now)
        if m["source"] == "log" and m["row"] and m["row"]["error_code"] in _WAREHOUSE
    ), None)
    step = _step("review_package")
    if row is not None:
        step.text += (
            " Your logs were not searched, because no SQL warehouse is running. If you can start"
            " one, " + ("check again under Prove first." if row["state"] == "failed" else
                        "the app then searches them by itself within 15 minutes.")
            + " Or go on: the package says that they were not searched."
        )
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


def _check_note(now: Snapshot) -> str | None:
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


_KIND_WORDS = {
    "demo": "a recording", "diagram": "a diagram", "document": "a file", "repo": "your code",
    "log": "your logs",
}


def _never_compared(now: Snapshot) -> NextStepView | None:
    """Evidence that could still speak against an item must not go out without a word (#377).

    One more try by the owner. If that fails too, they may send, and the package says what was
    not compared. The words name no file: the agent reads them, and a name is the partner's.
    """
    missing = [
        # Logs with no rows yet keep looking for a day, and hold nothing up. Neither do logs with
        # no warehouse to search them: ``_review`` says so
        m for m in compared.not_compared(now) if not m["row"] or not (
            m["row"]["error_code"] in _WAREHOUSE
            or m["row"]["state"] == "waiting" and not m["row"]["error_code"])
    ]
    rows = {m["row"]["work_id"]: m["row"] for m in missing if m["row"]}
    paused = [w for w in rows.values() if w["state"] == "waiting"]
    if any(w.get("waiting_for") == "owner" for w in paused):
        return _step("wait_for_checks", words=_SIGN_IN_AGAIN)
    if paused:
        if any(w["error_code"] in _WHY_FAILED for w in paused):
            return _check_again(paused, _SENDS_WITHOUT)
        return _step("wait_for_checks", words=_trying_again("Comparing your evidence", paused))
    again = [m for m in missing if m["tries"] < 2]
    if not again:
        return None
    failed = [m["row"] for m in again if m["row"] and m["row"]["error_code"] in _WHY_FAILED]
    if failed:
        return _check_again(failed, _SENDS_WITHOUT)
    what = [words for source, words in _KIND_WORDS.items()
            if any(m["source"] == source for m in again)]
    one = len(what) == 1 and what != [_KIND_WORDS["log"]]
    items = len({m["item_id"] for m in again})
    return _step("check_again", words=("you", (
        f"{' and '.join(what).capitalize()} {'was' if one else 'were'} not compared"
        f" with {items} checklist item{'s' if items != 1 else ''}. Check again. If that does not"
        " help, you can still send, and the package says what was not compared."
    )))


def _asked_otherwise(now: Snapshot) -> NextStepView | None:
    """The partner's words changed since the answers, which could be others now. Only when no
    comparison goes on, or waits to."""
    if any(w["kind"] in record.EVIDENCE_KINDS and (
        w["state"] in ("ready", "running") or w["state"] == "waiting" and w["error_code"]
    ) for w in compared.live_rows(now)):
        return None
    items = len(compared.could_differ(now))
    return _step("check_again", words=("you", (
        "Your description or a moment you added changed after your evidence was compared, so the"
        f" answer for {items} checklist item{'s' if items != 1 else ''} could be different now."
        " Check again."
    ))) if items else None


def _looking_again(now: Snapshot) -> NextStepView | None:
    """What the logs and the code say is from an earlier check, and this one has not looked yet."""
    rows = compared.unfinished(now)
    if not rows:
        return None
    if any(w["waiting_for"] == "owner" for w in rows):
        return _step("wait_for_checks", words=_SIGN_IN_AGAIN)
    if any(w["state"] in ("ready", "running") for w in rows):
        return _step("wait_for_checks", words=_comparing(now))
    return _step("wait_for_checks", words=_trying_again("Comparing your evidence", rows))


def _is_from_before(now: Snapshot, item: Any) -> tuple[bool, list[Row]]:
    """Whether all that speaks against an item is what an earlier check read in the logs or the
    code, and the rows that failed to look again only once."""
    against = [o for o in compared.counting(now)
               if o["item_id"] == item.id and o["observation"] == "contradicts"]
    if not all(o["source"] in ("log", "repo") and o["evidence"].get("from_check")
               for o in against):
        return False, []
    sources = {o["source"] for o in against}
    return True, [
        m["row"] for m in compared.not_compared(now) if m["item_id"] == item.id
        and m["source"] in sources and m["row"] and m["row"]["state"] == "failed"
        and m["tries"] < 2
    ]


def _also_paused(now: Snapshot, step: NextStepView) -> NextStepView:
    """While only something else is busy, say as well that the comparison is paused."""
    rows = [w for w in _readers(now, "waiting")
            if w["error_code"] and w["kind"] in record.EVIDENCE_KINDS]
    if not rows or any(
        w["state"] in ("ready", "running") and w["kind"] in record.EVIDENCE_KINDS
        for w in compared.live_rows(now)
    ):
        return step
    signed_out = any(w.get("waiting_for") == "owner" for w in rows)
    if signed_out:
        words = _SIGN_IN_AGAIN[1]
    elif any(w["error_code"] in _WHY_FAILED for w in rows):  # somebody has to do something
        words = _check_again(rows).text
    else:
        words = _trying_again("Comparing your evidence", rows)[1]
    return step.model_copy(update={"text": f"{step.text} {words}"})


def stage_and_next_step(
    now: Snapshot, *, package_approved: bool = False
) -> tuple[ValidationStage, NextStepView]:
    """Where a validation stands, and the one thing to do next. Pure.

    The screens and the agent's state check both use this, so they never disagree.
    ``package_approved``: the owner approved the package as it would be built now.
    """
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
    # Work that waits for a time can wait for hours, so only this holds the owner up
    # Another try without a warehouse is over in seconds, and must not take away what is on the page
    busy = {w["kind"] for w in work
            if w["state"] in ("ready", "running") and w["error_code"] not in _WAREHOUSE}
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
        return "show", _also_paused(now, _step("wait_for_files"))
    if "read_demo" in signed_out:
        return "show", _step("wait_for_demo", words=_SIGN_IN_AGAIN)
    if "read_demo" in busy:
        return "show", _also_paused(now, _step("wait_for_demo"))
    failed = _readers(now, "failed")
    # A row that waits without an error found no logs yet: that can take a day
    paused = [w for state in ("waiting", "ready", "running") for w in _readers(now, state)
              if w["error_code"] and (state == "waiting" or w["error_code"] in _WAREHOUSE)]
    # Points added by hand do as well, so an unreadable demo never holds the owner up for good
    unread = [w for w in paused if w["kind"] == "read_demo"]
    if not now.points and not now.can_send and unread:
        return "show", _step("wait_for_demo", words=_trying_again("Reading your demo", unread))
    if not now.points and not now.can_send and any(w["kind"] == "read_demo" for w in failed):
        step = _check_again([w for w in failed if w["kind"] == "read_demo"], _BY_HAND)
        if _BY_HAND not in step.text:
            step.text = f"Your demo could not be read. Check again.{_BY_HAND}"
        return "show", step
    if any(p["state"] == "proposed" for p in now.points):
        step = _step("confirm_points")
        if _not_named(now):
            step.text += _ANOTHER_NAME
        return "show", step
    if "track_not_confirmed" in now.stops:
        return "show", _step(
            "confirm_track", words=_SUGGESTION_COMES if "propose_track" in busy else None
        )

    if asked := _answer_databricks(now):
        return "prove", _also_paused(now, asked)
    if _PROVE_STOPS & set(now.stops):
        must = [r for r in now.results if r.item.must_pass]
        rest = [r for r in now.results if r.item.proof and not r.item.must_pass]
        for r in must:
            if r.status in _BAD and r.unanswered:
                return "prove", _ask(now, r)
        if step := _asked_otherwise(now):  # it may be how the owner fixed one
            return "prove", step
        looks = _looking_again(now)
        for r in must:
            if r.status in _BAD:
                before, failed_once = _is_from_before(now, r.item)
                if before and looks:
                    continue  # it may be fixed already
                return "prove", _check_again(failed_once) if failed_once else _fix(now, r.item)
        if looks and any(r.status in _BAD for r in must):
            return "prove", looks
        if signed_out:
            return "prove", _step("wait_for_checks", words=_SIGN_IN_AGAIN)
        if busy:
            return "prove", _also_paused(now, _step("wait_for_checks", words=_comparing(now)))
        unproven = [r for r in must + rest if r.status in _UNPROVEN]
        # What was tried twice in vain holds nothing up
        waits, broken = (
            [w for w, item_id, _ in _missed(now, rows) if not _given_up(now, w, item_id)]
            for rows in (paused, failed)
        )
        if waits or broken:
            # The answer to an open question needs none of these checks, and a no can save them
            first = min(unproven, key=lambda r: r.status == "claimed")
            if first.unanswered:
                return "prove", _ask(now, first)
        if waits:
            if any(w["error_code"] in _WHY_FAILED for w in waits):
                return "prove", _check_again(waits, _GOES_ON)
            return "prove", _step(
                "wait_for_checks", words=_trying_again("Comparing your evidence", waits))
        if broken:
            return "prove", _check_again(broken, _GOES_ON)
        if unproven:
            return "prove", _next_to_show(now, unproven, paused + failed)
        # Only a failed item that is not must-pass can still hold the score down, or no item at all
        bad = next((r for r in rest if r.status in _BAD), None)
        return "prove", _about(now, bad) if bad else _step("review_facts")
    if busy:
        return "review", _also_paused(now, _step("wait_for_checks", words=_comparing(now)))
    if step := _looking_again(now):
        return "review", step
    look = ("review", _step("review_package", words=_LOOK_FIRST)) if has_open_place(now) else None
    if package_approved:
        return look or ("send", _step("send_package"))
    if step := _never_compared(now) or _asked_otherwise(now):
        return "review", step
    return look or ("review", _review(now))


def sent_path(now: Snapshot) -> str | None:
    """Where the package that was sent is: a file in the partner's own outbox. An approved row can
    have a path too, from a send that failed."""
    row = now.package
    return row["outbox_path"] if row is not None and row["state"] == "written" else None


def sent_sha256(now: Snapshot) -> str | None:
    """The fingerprint of the file at ``sent_path``, from when it was written."""
    row = now.package
    return row["zip_sha256"] if row is not None and row["state"] == "written" else None


# --- Views ------------------------------------------------------------------------------------

_V = TypeVar("_V", bound=View)
_T = TypeVar("_T")


def _at(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _parts(model: type[_V], rows: Any) -> list[_V]:
    """The rows that have the model's shape. Readers write evidence from model output, so one bad
    row must not take the page down."""
    good = []
    for row in rows if isinstance(rows, list) else []:
        if isinstance(row, dict):
            try:
                good.append(model.model_validate({k: row.get(k) for k in model.model_fields}))
            except ValidationError:
                continue
    return good


def _strings(value: Any) -> list[str]:
    return [v for v in value if isinstance(v, str)] if isinstance(value, list) else []


def _one(value: Any, kind: type) -> Any:
    # A boolean is an int to Python, but no page number or row count
    good = isinstance(value, kind) and (kind is bool or not isinstance(value, bool))
    return value if good else None


def _moments(value: Any) -> list[MomentView]:
    """The moments that are sent (``package.moment_times``), with what was seen at them."""
    return [
        MomentView(
            **times, what=_one(m.get("what"), str) or "", on_screen=_one(m.get("on_screen"), str)
        )
        for m in (value if isinstance(value, list) else [])
        if (times := package.moment_times(m)) is not None
    ]


def _evidence_view(row: Row) -> EvidenceView:
    source, subject, given = row["source"], row["subject"], row["evidence"]
    return EvidenceView(
        source=source,
        answer=row["observation"],
        observed_at=row["observed_at"].isoformat(),
        file_id=subject if source in FILE_SOURCES else None,
        commit_sha=subject if source == "repo" else None,
        words=_one(given.get("words"), str),
        from_check=_one(given.get("from_check"), int),
        reasoning=_one(given.get("reasoning"), str),
        citations=_parts(CitationView, given.get("citations")),
        not_read=_strings(given.get("not_read")),
        moments=_moments(given.get("moments")),
        sound_read=_one(given.get("sound_read"), bool),
        labels=_strings(given.get("labels")),
        page=_one(given.get("page"), int),
        log_window=subject if source == "log" else None,
        log_rows=_one(given.get("row_count"), int),
    )


def _evidence(now: Snapshot) -> dict[str, list[EvidenceView]]:
    """Per item, the answers its status rests on."""
    shown: dict[str, list[EvidenceView]] = {}
    for row in compared.counting(now):
        shown.setdefault(row["item_id"], []).append(_evidence_view(row))
    return shown


def _progress(now: Snapshot, *, package_approved: bool = False) -> dict[str, Any]:
    stage, next_step = stage_and_next_step(now, package_approved=package_approved)
    verified, total = now.progress
    said = now.validation
    return {
        "validation_id": said["validation_id"],
        "partner_name": said["partner_name"],
        "product_name": said["product_name"],
        "created_at": said["created_at"].isoformat(),
        "track": said["track"],
        "stage": stage,
        "next_step": next_step,
        "score": now.score,
        "can_send": now.can_send and now.is_open,
        "items_verified": verified,
        "items_total": total,
        "cycle_number": now.cycle["number"],
        "sent_at": _at(now.cycle["sent_at"]),
    }


def summary_view(now: Snapshot, *, package_approved: bool = False) -> ValidationSummaryView:
    return ValidationSummaryView(
        **_progress(now, package_approved=package_approved), open_alerts=len(now.alerts)
    )


def _stops(now: Snapshot) -> list[Any]:
    return [*now.stops, *([] if now.is_open else ["already_sent"])]


# The record's own words for the yearly check, as the API says them. The page calls it that (#531),
# and never a renewal
_ALERT_KINDS = {"renewal_started": "new_check_started", "lapsed": "time_to_check_again"}


def _origin(origin: str) -> Literal["first", "repeated"]:
    """What started a repeated check is no part of it: the alert says that it is the yearly one."""
    return "first" if origin == "first" else "repeated"


def validation_view(
    now: Snapshot, *, package_approved: bool = False, leftover: str | None = None
) -> ValidationView:
    said, cycle, checklist = now.validation, now.cycle, now.checklist
    evidence = _evidence(now)
    unanswered: Row = {"value": None, "reason": None, "answered_at": None}
    progress = _progress(now, package_approved=package_approved)
    own_look = record.need_own_look(now.points)
    return ValidationView(
        **progress,
        track_confirmed_at=_at(said["track_confirmed_at"]),
        proposed_track=said["proposed_track"],
        proposed_track_reason=said["proposed_track_reason"],
        expectations=said["expectations"],
        expectations_confirmed_at=_at(said["expectations_confirmed_at"]),
        user_agent_product=said["user_agent_product"],
        stops=_stops(now),
        comparison=ComparisonView(
            items_compared=now.comparison[0], items_to_compare=now.comparison[1]
        ) if now.comparison else None,
        not_compared=[
            NotComparedView(**n) for n in compared.by_evidence(compared.not_compared(now))
        ],
        check_note=None if asks_for_check(progress["next_step"]) else _check_note(now),
        demo_limit_s=MAX_DEMO_SECONDS,
        demo_left_s=now.demo_seconds_left,
        package_path=sent_path(now),
        package_sha256=sent_sha256(now),
        told_databricks_at=_at(cycle["told_at"]),
        outbox_leftover=leftover,
        cycle=ValidationCycleView(
            cycle_id=cycle["cycle_id"],
            number=cycle["number"],
            origin=_origin(cycle["origin"]),
            is_open=now.is_open,
            started_at=cycle["started_at"].isoformat(),
            checklist=cycle["checklist"],
            checklist_status=checklist.status if checklist else None,
            checklist_changed=now.checklist_changed,
            repo=cycle["repo"],
            source_file_id=cycle["source_file_id"],
            commit_sha=cycle["commit_sha"],
        ),
        items=[
            ChecklistItemView(
                item_id=r.item.id, title=r.item.title, why=r.item.why, ask=r.item.ask,
                source_url=r.item.source_url, must_pass=r.item.must_pass, who=r.item.who,
                status=r.status, applies_when=list(r.item.applies_when),
                unmet=[list(group) for group in r.unmet],
                evidence=evidence.get(r.item.id, []),
            )
            for r in now.results
        ],
        facts=[
            FactView(
                fact_id=f.id, question=f.question, value=answer["value"], reason=answer["reason"],
                answered_at=_at(answer["answered_at"]),
            )
            for f in (checklist.facts if checklist else ())
            for answer in (now.facts.get(f.id, unanswered),)
        ],
        points=[
            PointView(**{
                **{k: p.get(k) for k in PointView.model_fields},
                "edited": record.was_edited(p), "read_as": record.read_as(p),
                "answered": record.was_answered(p),
                "clip_withdrawn": record.clip_withdrawn(p, now.files),
                "own_look": p["point_id"] in own_look,
            })
            for p in now.points
        ],
        questions=[
            CopiedQuestionView(
                title=_question_title(q),
                **{k: q[k] for k in ("question_id", "item_id", "words", "answer", "after_check")},
            )
            for q in now.questions
        ],
        last_sent_check=cycle["last_sent"],
        files=[
            FileView(**{**{k: f[k] for k in FileView.model_fields},
                        "received_at": f["received_at"].isoformat()})
            for f in now.files
        ],
        work=[
            ValidationWorkView(
                work_id=w["work_id"], kind=w["kind"], state=w["state"],
                waiting_for=w["waiting_for"], file_id=w["input"].get("file_id"),
                error_code=w["error_code"], updated_at=w["updated_at"].isoformat(),
                needs=(w["input"].get("needs") or {}).get("statement"),
                failed_items=[
                    WorkItemErrorView(item_id=i, error_code=code)
                    for i, code in (w["input"].get("failed_items") or {}).items()
                ] or None,
                tries_again_at=_at(record.tries_again_at(w)),
            )
            for w in now.work
        ],
        alerts=[
            AlertView(
                alert_id=a["alert_id"], item_id=a["item_id"],
                kind=_ALERT_KINDS.get(a["kind"], a["kind"]),
                created_at=a["created_at"].isoformat(),
            )
            for a in now.alerts
        ],
    )


def _manifest_view(manifest: dict[str, Any]) -> PackageManifestView:
    """The manifest itself, for the screen: nothing in here comes from anywhere else."""

    def files(rows: list[Row]) -> list[PackageFileView]:
        return [
            PackageFileView(**{k: f.get(k) for k in PackageFileView.model_fields}) for f in rows
        ]

    claims = {c["item_id"]: c for c in manifest["claims"]}
    return PackageManifestView(
        **{k: manifest[k] for k in (
            "partner_name", "product_name", "track", "cycle_number", "score", "expectations",
            "commit_sha", "app_version", "validation_id", "cycle_id",
        )},
        # Older manifests in the record also say what started a repeated check
        origin=_origin(manifest["origin"]),
        format_version=manifest["format"],
        checklist=manifest["checklist"]["id"],
        checklist_sha256=manifest["checklist"]["sha256"],
        files=files(manifest["files"]),
        removed_files=files(manifest["withdrawn_files"]),
        not_compared=[NotComparedView(**n) for n in manifest["not_compared"]]
        if "not_compared" in manifest else None,
        earlier_contradictions=[
            PackageEarlierView(
                check_number=e["check"],
                items=[
                    PackageEarlierItemView(
                        item_id=i["id"],
                        **{k: i[k] for k in ("title", "must_pass", "moments")},
                    )
                    for i in e["items"]
                ],
                **{k: e[k] for k in ("source", "file_id", "name", "sha256", "commit_sha", "why")},
            )
            for e in manifest["earlier_contradictions"]
        ] if "earlier_contradictions" in manifest else None,
        points=[
            # An older package does not say whether a point was edited
            PackagePointView(**{k: p.get(k) for k in PackagePointView.model_fields})
            for p in manifest["points"]
        ],
        left_out_points=[PackageLeftOutPointView(**p) for p in manifest["left_out_points"]]
        if "left_out_points" in manifest else None,
        questions=[
            PackageQuestionView(**q) for q in manifest["questions_copied_by_partner"]
        ] if "questions_copied_by_partner" in manifest else None,
        not_real=[
            PackageNotRealView(**r) for r in manifest["partner_says_not_real"]
        ] if "partner_says_not_real" in manifest else None,
        pages=PackagePagesView(**manifest["pages"]) if "pages" in manifest else None,
        facts=[
            PackageFactView(fact_id=f["id"], value=f["value"], reason=f["reason"])
            for f in manifest["facts"]
        ],
        items=[
            PackageItemView(
                item_id=i["id"], title=i["title"], must_pass=i["must_pass"], status=i["status"],
                claim=claims.get(i["id"], {}).get("words"),
                claim_from_check=claims.get(i["id"], {}).get("from_check"),
                unanswered=i.get("unanswered"),
                evidence=[
                    PackageEvidenceView(
                        source=e["source"], answer=e["observation"], file_id=e.get("file_id"),
                        moments=e.get("moments", []), from_check=e.get("from_check"),
                        found_before_rewording=e.get("found_before_rewording"),
                    )
                    for e in i["evidence"]
                ],
            )
            for i in manifest["items"]
        ],
    )


def _settings_view(row: Row, deploy: dict[str, str | None]) -> ValidationSettingsView:
    private = deploy["private_override"] or row["private_volume"]
    outbox = deploy["outbox_override"] or row["outbox_volume"]
    return ValidationSettingsView(
        private_volume=private,
        outbox_volume=outbox,
        warehouse_id=row["warehouse_id"],
        set_by_deploy=[
            *(["private_volume"] if deploy["private_override"] else []),  # type: ignore[list-item]
            *(["outbox_volume"] if deploy["outbox_override"] else []),  # type: ignore[list-item]
        ],
        ready=bool(private and outbox),
    )


# --- Refusals ---------------------------------------------------------------------------------

_TEXTS = {
    "partner_name": "The partner name",
    "product_name": "The product name",
    "expectations": "The description",
    "reason": "The reason",
    "claim": "The answer",
    "question": "The question",
    "reply": "Your answer",
    "file_name": "The file name",
    "title": "The title",
    "detail": "The detail",
}
_TOO_LARGE = {
    "demo": "Split the video into shorter clips, or export it at a lower resolution.",
    "diagram": "Export it at a lower resolution.",
    "other": "Split it, or export it with smaller pictures.",
    "repo_bundle": "Give the public repository instead.",
}
# Each keeps a copy of the package on the app's disk (``package.MAX_ZIP_BYTES``) until it ends
MAX_DOWNLOADS = 2
# Each code's HTTP status, and what to do about it. The record's codes, then this module's own.
ANSWERS: Final[dict[str, tuple[int, str]]] = {
    **{f"{k}_empty": (422, f"{v} is empty. Fill it in and try again.") for k, v in _TEXTS.items()},
    **{
        f"{k}_too_long": (422, f"{v} is too long. Shorten it and try again.")
        for k, v in _TEXTS.items()
    },
    **{
        f"{k}_invalid": (422, f"{v} has characters that cannot be saved. Type it again.")
        for k, v in _TEXTS.items()
    },
    **{
        f"{kind}_too_large": (
            422, f"This file is over the limit of {MAX_BYTES[kind] // 1_000_000} MB. {advice}"
        )
        for kind, advice in _TOO_LARGE.items()
    },
    **{code: (422, words) for code, words in USER_AGENT_HELP.items()},
    "not_found": (
        404, "Nothing here has that id. Go back to your validations and open it again."
    ),
    "fact_not_found": (404, "This checklist does not ask that question. Reload the page."),
    "item_not_found": (404, "This checklist has no such item for you to answer. Reload the page."),
    # The outbox is the partner's own, so not "sent" (#464)
    "no_open_cycle": (
        409, "A package of this check is already in your outbox. Start a new check to change"
        " anything."
    ),
    "nothing_sent": (
        409, "No package was put in your outbox yet, so there is nothing for Databricks to ask"
        " about. Do that first."
    ),
    "not_the_last_sent": (
        409, "This page is not about the last package that was put in your outbox. Reload it."
    ),
    "nothing_to_download": (
        409, "No package of this check is in your outbox, so there is nothing to download. Reload"
        " the page."
    ),
    "package_altered": (
        409, "The file in your outbox is not the package you approved any more, so it was not"
        " downloaded. Do not hand it over. Start a new check to make a new package."
    ),
    "package_gone": (
        409, "The package is no longer in your outbox, so it cannot be downloaded. Put it back, or"
        " start a new check to make a new one."
    ),
    "download_busy": (
        409, f"{MAX_DOWNLOADS} downloads are still running. One that broke off can count for up to"
        f" {package.READ_SECONDS / 60:.0f} minutes. Try again after that."
    ),
    "copy_not_stored": (
        503, "The app could not store the copy that it checks first, so nothing was downloaded."
        " Its disk may be full. Try again later."
    ),
    "not_a_package": (
        409, "The app has no valid place for this package in its records, so nothing was"
        " downloaded. Start a new check to make a new package."
    ),
    "too_many_questions": (
        409, f"One check can answer {record.MAX_QUESTIONS} questions. Put some of them together,"
        " or remove one."
    ),
    "track_not_confirmed": (409, "Confirm the partner type first."),
    "validation_exists": (
        409, "There is already a validation for this product and partner type. Open that one."
    ),
    "no_demo_time_left": (
        409, f"Your recordings may be {MAX_DEMO_SECONDS // 60} minutes long together, and they are."
        " Remove one to make room for another."
    ),
    "duplicate_file": (409, "This file is already here. Choose another one."),
    "volumes_not_set": (409, "Choose the private volume and the outbox volume in settings first."),
    "not_private_volume": (409, "Files can only be stored in the private volume. Upload it again."),
    "volume_role_conflict": (
        409, "One of these volumes was already used for the other role. Choose another volume."
    ),
    "outbox_not_empty": (
        409, "The volume for approved packages has something else in it, maybe your uploads, so it"
        " is not used. Choose a new or empty volume for them. If the deployment set it, ask"
        " whoever deployed this app."
    ),
    "outbox_too_full": (
        409, "The volume for approved packages has too many files to look through, so it is not"
        " used. Choose a new or empty volume for them."
    ),
    "outbox_not_listed": (
        409, "The app could not look inside the volume for approved packages, so it is not used."
        " Ask its owner for READ VOLUME and WRITE VOLUME, or choose another volume."
    ),
    "outbox_not_found": (
        409, "The volume for approved packages is not there, or you cannot see it. Create it"
        " first, or choose another volume."
    ),
    "private_not_empty": (
        409, "The volume for your uploads has something else in it, maybe approved packages, so it"
        " is not used. Choose a new or empty volume, or the one your uploads were in before. If"
        " the deployment set it, ask whoever deployed this app."
    ),
    "private_too_full": (
        409, "The app could not look through all of the volume for your uploads, so it is not used."
        " Choose another volume that is new or empty. If the deployment set it, ask whoever"
        " deployed this app."
    ),
    "private_not_listed": (
        409, "The app could not look inside the volume for your uploads, so it is not used. Ask"
        " its owner for READ VOLUME and WRITE VOLUME, or choose another volume."
    ),
    "private_not_found": (
        409, "The volume for your uploads is not there, or you cannot see it. Create it first, or"
        " choose another volume."
    ),
    "private_no_answer": (
        503, "The volume for your uploads did not answer in time, so it is not used yet. Try again"
        " in a minute, or choose another volume."
    ),
    "same_volume": (422, "The private volume and the outbox must be two different volumes."),
    "bad_volume_path": (422, "Write the volume as /Volumes/<catalog>/<schema>/<volume>."),
    "unknown_track": (422, "Choose one of the partner types on the screen."),
    "bad_user_agent": (
        422, "Use up to 128 letters, digits, dots, dashes or underscores, without a version."
    ),
    "reason_needed": (422, "Say why this does not apply. The partner engineer will read it."),
    "one_source_needed": (422, "Choose either a repository or an uploaded git bundle."),
    "bad_repo": (422, "Give a public GitHub repository, such as owner/name."),
    "source_unchanged": (
        409, "This code is saved already, so nothing changed, and newer commits are not looked at."
        " To have your newest code read, choose \"Check my latest code\". It starts a new check."
    ),
    "bad_commit": (422, "Give the full 40-character commit id."),
    "bad_file_kind": (422, "Choose what the file is: a demo, a diagram, a git bundle or other."),
    "points_changed": (
        409, "Some of these moments changed or were answered since you saw them, so nothing was"
        " saved. Look at the list again."
    ),
    "point_needs_look": (
        409, "One of these moments shows what looks like a password or a token, so nothing was"
        " saved. Answer that one by itself."
    ),
    "bad_start": (422, "Give the start time in seconds, zero or more."),
    "cannot_send": (409, "This is not ready to send. Finish what the checklist still needs."),
    # ``package.SecretFound`` has better words: which kind, and where
    "secret_found": (
        409, "Something in the package looks like a password or a token. Take it out, then approve"
        " the package again."
    ),
    "not_approved": (409, "Review the package and approve it before you send it."),
    "package_changed": (
        409, "Something changed since the package was approved. Review it and approve it again."
    ),
    "package_not_named": (
        422, "Nothing was sent, because this page is out of date. Reload it, read the package and"
        " send it again."
    ),
    "outbox_changed": (
        409, "The outbox volume changed since the package was approved. Approve it again."
    ),
    "file_changed": (
        409, "A file in the private volume is no longer the one that was checked."
        " Remove it and upload it again."
    ),
    "package_too_large": (
        409, "The files are too large to send together. Remove one, or upload smaller files."
    ),
    "bad_file_id": (409, "A file cannot be packaged. Remove it and upload it again."),
    "duplicate_entry": (
        409, "Two files would have the same name in the package. Remove one and upload it again."
    ),
    "outside_outbox": (
        409, "The outbox volume changed while this was being sent, so nothing was sent. Send the"
        " package again."
    ),
    "outbox_timeout": (503, "The outbox took too long to answer. Send the package again."),
    "busy": (409, "Another change to this validation is not finished. Try again in a minute."),
    "settings_missing": (500, "The settings could not be read. Restart the app."),
    "set_by_deploy": (
        409, "The deployment sets this volume, so it cannot be changed here."
    ),
    "upload_timeout": (
        422, "The upload took too long. Use a faster connection, or upload a smaller file."
    ),
    "upload_cut_off": (422, "The upload stopped before its end. Upload the file again."),
    "file_not_checked": (409, "This file cannot be opened, because it did not pass a check yet."),
    "bad_range": (416, "The file is shorter than that. Open it again from the start."),
    "sign_in_expired": (409, "Your sign-in to Databricks has expired. Reload the page."),
    "storage_no_access": (
        409, "You do not have access to this volume. Ask its owner for READ VOLUME and WRITE"
        " VOLUME."
    ),
    "storage_not_found": (
        409, "The volume, or the file in it, is not there. Check the volumes in settings, or"
        " upload the file again."
    ),
    "storage_unavailable": (503, "The volume did not answer. Try again in a minute."),
    "storage_refused": (500, "The volume refused the request. Check the volumes in settings."),
    "invalid_request": (422, "The request could not be read. Check what you entered."),
    "database_unavailable": (503, "The database cannot be reached. Try again in a minute."),
    "internal_error": (500, "Something went wrong. Try again."),
}


# Pydantic's errors for text that does not match the id pattern, or is not valid Unicode
_NOT_AN_ID = frozenset({"string_pattern_mismatch", "string_unicode"})


def _storage_code(error: GatewayError) -> str:
    """The refusal for a volume that did not do what was asked."""
    if isinstance(error, AuthExpired):
        return "sign_in_expired"
    if isinstance(error, TemporaryFailure):
        return "storage_unavailable"
    # Over its own recorded size: not the file that was checked
    return {"http_403": "storage_no_access", "http_404": "storage_not_found",
            "too_large": "file_changed"}.get(error.code, "storage_refused")


_POINTS_FIRST = (
    "A moment of your demo still needs your answer. Confirm what the demo shows, or correct it,"
    " then approve the package."
)


_LOOKING_AGAIN = (
    "Your logs or your code are still being looked at again in this check. What an earlier check"
    " found there can have changed, so approve the package once that is done. It holds you up only"
    " once: if it cannot be done, you can go on without it."
)


def _refusal(code: str, *, words: str | None = None, **more: Any) -> JSONResponse:
    if code not in ANSWERS:
        logger.error("No answer for the refusal %s", code)
        code = "internal_error"
    status, message = ANSWERS[code]
    return JSONResponse(
        {"detail": {"code": code, "message": words or message, **more}}, status_code=status
    )


# The database undid the whole change and says so. psycopg files both under ``OperationalError``,
# with the lost connections that leave it open whether the change was stored.
_UNDONE = (psycopg.errors.DeadlockDetected, psycopg.errors.LockNotAvailable)


class _Route(APIRoute):
    """Answers a refusal in this API's one shape, which the app-wide handlers would turn into a
    string. Neither what was sent nor what the database said is repeated."""

    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handle = super().get_route_handler()

        async def answer(request: Request) -> Response:
            try:
                return await handle(request)
            except package.CannotSend as exc:
                words = (
                    _POINTS_FIRST if "points_not_confirmed" in exc.stops
                    else _LOOKING_AGAIN if exc.stops == ["still_checking"] else None
                )
                return _refusal(exc.code, words=words, stops=exc.stops)
            except package.SecretFound as exc:
                return _refusal(exc.code, words=exc.words)
            except RecordError as exc:
                return _refusal(exc.code)
            except GatewayError as exc:
                logger.warning("A volume request failed: %s", exc.code)
                return _refusal(_storage_code(exc))
            except RequestValidationError as exc:
                # An id no route could have given out is not found, like any other wrong id
                errors = exc.errors()
                wrong_id = any(e["loc"][0] == "path" for e in errors) or all(
                    e["loc"] == ("body", "file_id") and e["type"] in _NOT_AN_ID for e in errors
                )
                return _refusal("not_found" if wrong_id else "invalid_request")
            except _UNDONE as exc:
                logger.warning("A validation request lost its lock (%s)", type(exc).__name__)
                return _refusal("busy")
            except psycopg.Error as exc:
                logger.error("Validation request failed in the database (%s)", type(exc).__name__)
                down = isinstance(exc, psycopg.OperationalError)
                return _refusal("database_unavailable" if down else "internal_error")

        return answer


# --- Routes -----------------------------------------------------------------------------------

router = APIRouter(
    prefix="/api/validations", tags=["validations"], route_class=_Route,
    responses={code: {"model": ValidationErrorView} for code in (404, 409, 422, 500, 503)},
)
_ID = r"^[A-Za-z0-9._-]{1,128}$"
Id = Annotated[str, Path(pattern=_ID)]
AlertId = Annotated[int, Path(ge=1, le=2**63 - 1)]
UPLOAD_SECONDS = 900.0  # for a whole file: the largest needs about 1 Mbit/s
_BINARY: Final = {"schema": {"type": "string", "format": "binary"}}


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ValidationSettingsBody(_Body):
    private_volume: str
    outbox_volume: str
    warehouse_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{1,64}$")


class NewValidationBody(_Body):
    partner_name: str = Field(description="At most 80 characters")
    product_name: str = Field(description="At most 120 characters")


class ExpectationsBody(_Body):
    text: str = Field(description="At most 8000 characters")


class TrackBody(_Body):
    track: Track


class UserAgentBody(_Body):
    product: str = Field(description="The User-Agent as it is sent, such as Acme_Sync/1.2")


class FactBody(_Body):
    value: bool
    reason: str | None = Field(default=None, description="Needed when value is false")


class PointBody(_Body):
    title: str = Field(description="At most 200 characters")
    detail: str | None = Field(default=None, description="At most 2000 characters")
    file_id: str | None = Field(
        default=None, pattern=_ID, description="The demo that shows it"
    )
    start_s: float | None = None


class PointAnswerBody(_Body):
    state: Literal["confirmed", "dismissed"]
    title: str | None = Field(default=None, description="Left out: unchanged")
    detail: str | None = Field(
        default=None,
        description="Left out: unchanged, but a new title for what a demo shows also replaces the"
        " longer text of the demo's reader",
    )


class PointAnswersBody(_Body):
    """The points that were on the screen and had no answer. All of them are saved, or none."""

    state: Literal["confirmed", "proposed"] = Field(
        description="proposed: take it back, for those not answered otherwise since"
    )
    point_ids: list[Annotated[str, Field(pattern=_ID)]] = Field(min_length=1, max_length=1000)


class SourceBody(_Body):
    """A public GitHub repo, or an uploaded git bundle. One of the two."""

    repo: str | None = None
    commit_sha: str | None = Field(default=None, description="Left out: the repo's newest commit")
    file_id: str | None = Field(default=None, pattern=_ID)


class ClaimBody(_Body):
    words: str = Field(description="At most 4000 characters")


class CopiedQuestionBody(_Body):
    words: str = Field(description="As the partner pasted it. At most 4000 characters")
    item_id: str | None = Field(default=None, description="Left out: not about one item")


class CopiedQuestionsBody(_Body):
    questions: list[CopiedQuestionBody] = Field(description="At most 20 for one check")


class QuestionAnswerBody(_Body):
    answer: str = Field(description="At most 4000 characters")


class ToldBody(_Body):
    check: int = Field(description="cycle_number of the validation on the screen", ge=1, le=10**6)
    told: bool = Field(description="False takes it back")


class ApprovePackageBody(_Body):
    manifest_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class SeenSecretBody(_Body):
    """One row of ``seen_secrets``, as it was shown, and what the partner says about it."""

    file_id: str = Field(pattern=_ID)
    start_s: int | None = Field(ge=0, le=2**31 - 1)
    page: int | None = Field(ge=1, le=2**31 - 1)
    kinds: list[Annotated[str, Field(max_length=64)]] = Field(min_length=1, max_length=50)
    not_real: bool = Field(description="False takes it back")


class SendPackageBody(_Body):
    manifest_sha256: str | None = Field(
        default=None, pattern=r"^[0-9a-f]{64}$",
        description="Always send it: the hash of the package on the screen. Another approval may"
        " have replaced that one, and without it the send is refused",
    )


def _owner(request: Request) -> str:
    return str(request.scope["state"]["owner_user"])


async def _owned(validation_id: Id, request: Request) -> None:
    """Refuses a validation that is not the owner's, for routes that call no record function."""
    async with request_db_connection(request) as conn:
        assert conn is not None
        await record.get_validation(conn, validation_id, owner=_owner(request))


def _deploy(request: Request) -> dict[str, str | None]:
    """The volumes the deployment set, which win over the saved settings."""
    settings = request.app.state.settings
    return {
        "private_override": settings.validation_private_volume,
        "outbox_override": settings.validation_outbox_volume,
    }


def _access(request: Request) -> dict[str, str]:
    """The workspace, and the owner's own token for it. Without one a volume says "sign in"."""
    host = (os.environ.get("DATABRICKS_HOST") or "").strip()
    return {
        "host": host if "://" in host else f"https://{host}",
        "token": request.headers.get("x-forwarded-access-token", "").strip(),
    }


async def _outbox(db: DbTarget, request: Request) -> str | None:
    """The outbox in use, or None while none is set."""
    return _deploy(request)["outbox_override"] or (await record.get_settings(db))["outbox_volume"]


async def _package_approved(db: DbTarget, now: Snapshot, request: Request) -> bool:
    """For ``stage_and_next_step``. ``now`` must hold what each observation cites."""
    if now.package is None or now.package["state"] != "approved":
        return False
    return package.is_approved(
        now, await _outbox(db, request), await package.approved_manifest(db, now)
    )


async def _view(db: DbTarget, validation_id: str, request: Request) -> ValidationView:
    now = await record.get_validation(db, validation_id, owner=_owner(request))
    unsent = await record.unsent_packages(db, validation_id, owner=_owner(request))
    left = package.leftover_packages(
        now, unsent, await _outbox(db, request), await package.approved_manifest(db, now)
    ) if unsent else []
    return validation_view(
        now, package_approved=await _package_approved(db, now, request),
        leftover=left[0]["outbox_path"] if left else None,
    )


# Changes that neither create work nor set a date, so they give the runner no reason to look
_NO_WORK = frozenset({
    record.mark_alert_seen, record.add_claim, record.answer_question, record.remove_question,
    record.set_told,
})


def _wake_runner(request: Request, reason: str) -> None:
    """Call it after the commit: the runner looks at once, and must find what was written."""
    runner = getattr(request.app.state, "validation_runner", None)
    if runner is not None:
        runner.kick(reason)


async def _changed(request: Request, validation_id: str) -> None:
    """After every committed change: tell the open pages, and take back a package that a failed
    send may have left in the outbox, if it is no longer what the owner approved.

    The change itself stands whatever happens here. What could not be removed shows in the view.
    """
    signals.changed(validation_id)
    owner = _owner(request)
    async with request_db_connection(request) as conn:
        assert conn is not None
        if not await record.unsent_packages(conn, validation_id, owner=owner):
            return
        outbox = await _outbox(conn, request)
    try:
        cleared = await package.take_back(
            request.app.state.db_pool, validation_id, owner=owner, outbox=outbox,
            remove=partial(package.remove_from_outbox, **_access(request)),
        )
    except (RecordError, psycopg.Error) as exc:
        logger.warning("Unsent packages were not looked at: %s", type(exc).__name__)
        return
    if cleared:
        emit_security_audit(
            "validation_package_taken_back", actor=owner, details={"validation_id": validation_id}
        )


async def _write(
    request: Request, change: Callable[..., Awaitable[Any]], validation_id: str,
    *args: Any, **given: Any,
) -> ValidationView:
    """Make one change as the owner, and return the validation after it."""
    async with request_db_connection(request) as conn:
        assert conn is not None
        await change(conn, validation_id, *args, **given, owner=_owner(request))
    if change not in _NO_WORK:
        _wake_runner(request, "the owner changed something")
    await _changed(request, validation_id)
    async with request_db_connection(request) as conn:
        assert conn is not None
        return await _view(conn, validation_id, request)


@router.get("/settings", response_model=ValidationSettingsView)
async def get_settings(request: Request) -> ValidationSettingsView:
    async with request_db_connection(request) as conn:
        assert conn is not None
        return _settings_view(await record.get_settings(conn), _deploy(request))


@router.put("/settings", response_model=ValidationSettingsView)
async def put_settings(body: ValidationSettingsBody, request: Request) -> ValidationSettingsView:
    owner, deploy = _owner(request), _deploy(request)
    for asked, fixed in (
        (body.private_volume, deploy["private_override"]),
        (body.outbox_volume, deploy["outbox_override"]),
    ):
        if fixed is not None and record.parse_volume(asked) != fixed:
            raise RecordError("set_by_deploy")
    async with request_db_connection(request) as conn:
        assert conn is not None
        await record.check_volume_roles(conn, body.private_volume, body.outbox_volume)
        in_use = await record.is_private(conn, body.private_volume)
        known = await record.is_outbox(conn, body.outbox_volume)
    if not in_use:
        await volumes.check_private(body.private_volume, **_access(request))
    if not known:
        await volumes.check_outbox(body.outbox_volume, **_access(request))
    async with request_db_connection(request) as conn:
        assert conn is not None
        saved = await record.put_settings(conn, **body.model_dump(), updated_by=owner)
    emit_security_audit("validation_settings_changed", actor=owner)
    return _settings_view(saved, deploy)


@router.get("", response_model=ValidationsView)
async def list_validations(request: Request) -> ValidationsView:
    async with request_db_connection(request) as conn:
        assert conn is not None
        found = await record.list_validations(conn, owner=_owner(request))
        cards = []
        for now in found:
            approved = False
            if now.package is not None and now.package["state"] == "approved":
                # The list leaves out what each observation cites, which an approval covers
                now = await record.get_validation(
                    conn, now.validation["validation_id"], owner=_owner(request)
                )
                approved = await _package_approved(conn, now, request)
            cards.append(summary_view(now, package_approved=approved))
    return ValidationsView(validations=cards)


@router.post("", response_model=ValidationView, status_code=201)
async def create_validation(body: NewValidationBody, request: Request) -> ValidationView:
    owner = _owner(request)
    async with request_db_connection(request) as conn:
        assert conn is not None
        new = await record.create_validation(conn, **body.model_dump(), launched_by=owner)
        return validation_view(await record.get_validation(conn, new, owner=owner))


@router.get("/{validation_id}", response_model=ValidationView)
async def get_validation(validation_id: Id, request: Request) -> ValidationView:
    async with request_db_connection(request) as conn:
        assert conn is not None
        return await _view(conn, validation_id, request)


@router.get(
    "/{validation_id}/stream", response_class=EventSourceResponse, dependencies=[Depends(_owned)]
)
async def stream_validation(validation_id: Id) -> AsyncIterator[ValidationChangedView]:
    """FastAPI adds the keepalive, so this only ever wakes for a change."""
    frame = ServerSentEvent(
        data=ValidationChangedView(validation_id=validation_id), event="changed"
    )
    with signals.listen(validation_id) as change:
        # The first frame covers whatever changed between the page's read and this connection
        while True:
            yield frame  # type: ignore[misc]
            await change.wait()
            change.clear()


@router.post("/{validation_id}/cycles", response_model=ValidationView, status_code=201)
async def open_cycle(
    validation_id: Id, request: Request,
    everything: Annotated[
        bool, Query(description="Compare all evidence again, also what did not change")
    ] = False,
) -> ValidationView:
    """What a "Check my latest code" button calls: start a new round of checking.

    Saving the same repo again keeps the commit that was reviewed, so this is how a newer commit is
    looked at. The new cycle keeps the files, confirmed points, facts, repo, what the partner said,
    and the answers that count. The logs are searched again and the newest commit is looked up, and
    nothing can be sent before that. An unsent cycle is closed.
    """
    return await _write(request, record.open_resubmit, validation_id, everything=everything)


@router.post("/{validation_id}/questions", response_model=ValidationView, status_code=201)
async def add_questions(
    validation_id: Id, body: CopiedQuestionsBody, request: Request
) -> ValidationView:
    """What Databricks asked after a send, as the partner copied it in. Opens a new check for it,
    or adds to the open one."""
    return await _write(
        request, record.add_questions, validation_id,
        [q.model_dump() for q in body.questions],
    )


@router.put("/{validation_id}/questions/{question_id}", response_model=ValidationView)
async def answer_question(
    validation_id: Id, question_id: Id, body: QuestionAnswerBody, request: Request
) -> ValidationView:
    return await _write(request, record.answer_question, validation_id, question_id, body.answer)


@router.delete("/{validation_id}/questions/{question_id}", response_model=ValidationView)
async def remove_question(
    validation_id: Id, question_id: Id, request: Request
) -> ValidationView:
    return await _write(request, record.remove_question, validation_id, question_id)


@router.put("/{validation_id}/told", response_model=ValidationView)
async def tell_databricks(
    validation_id: Id, body: ToldBody, request: Request
) -> ValidationView:
    """The partner's own word that they told Databricks of the package in their outbox. The app
    tells nobody, and cannot see if it is so."""
    return await _write(request, record.set_told, validation_id, body.check, body.told)


@router.post("/{validation_id}/alerts/{alert_id}/seen", response_model=ValidationView)
async def mark_alert_seen(
    validation_id: Id, alert_id: AlertId, request: Request
) -> ValidationView:
    return await _write(request, record.mark_alert_seen, validation_id, alert_id)


@router.put("/{validation_id}/expectations", response_model=ValidationView)
async def confirm_expectations(
    validation_id: Id, body: ExpectationsBody, request: Request
) -> ValidationView:
    """A small change keeps the answers that are settled (#514). The judge can take some seconds, so
    the text is saved and told before that, and told again if there is a verdict."""
    async with request_db_connection(request) as conn:
        assert conn is not None
        await record.confirm_expectations(conn, validation_id, body.text, owner=_owner(request))
    _wake_runner(request, "the owner changed something")
    await _changed(request, validation_id)
    if await rewording.judge_saved(
        partial(request_db_connection, request), validation_id, owner=_owner(request),
        ask=partial(rewording.judge, **_access(request)),
    ):
        await _changed(request, validation_id)
    async with request_db_connection(request) as conn:
        assert conn is not None
        return await _view(conn, validation_id, request)


@router.put("/{validation_id}/track", response_model=ValidationView)
async def confirm_track(validation_id: Id, body: TrackBody, request: Request) -> ValidationView:
    """Changing it once evidence was read closes the cycle and opens one on the new checklist."""
    return await _write(request, record.confirm_track, validation_id, body.track)


@router.put("/{validation_id}/user-agent", response_model=ValidationView)
async def set_user_agent(
    validation_id: Id, body: UserAgentBody, request: Request
) -> ValidationView:
    """Takes the whole User-Agent and answers with the product found in it, for the owner to see."""
    try:
        product, _ = log_checks.parse_user_agent(body.product)
    except log_checks.PermanentFailure as exc:
        raise RecordError(exc.code) from None
    return await _write(request, record.set_user_agent, validation_id, product)


@router.put("/{validation_id}/facts/{fact_id}", response_model=ValidationView)
async def set_fact(
    validation_id: Id, fact_id: Id, body: FactBody, request: Request
) -> ValidationView:
    return await _write(
        request, record.set_fact, validation_id, fact_id, body.value, body.reason
    )


@router.post(
    "/{validation_id}/files", response_model=ValidationView, status_code=201,
    dependencies=[Depends(_owned)],
    openapi_extra={
        "requestBody": {"required": True, "content": {"application/octet-stream": _BINARY}}
    },
)
async def upload_file(
    validation_id: Id,
    kind: Annotated[ValidationFileKind, Query()],
    name: Annotated[str, Query(description="At most 255 characters")],
    request: Request,
) -> ValidationView:
    """The body is the file itself. It goes straight to the private volume, never to this app's
    disk, and is recorded once all of it is there."""
    owner, deploy, access = _owner(request), _deploy(request), _access(request)
    cap = MAX_BYTES[kind]
    # Only to answer sooner: what counts is the bytes that arrive
    declared = request.headers.get("content-length", "")
    if declared.isdecimal() and int(declared[:20]) > cap:
        raise RecordError(f"{kind}_too_large")
    if found := secret_in(name):  # the name is stored and sent too (#444)
        raise package.SecretFound(
            found, "The file's name", "Rename the file and upload it again."
        )
    volumes.check_access(**access)
    # The settings route looked at a saved volume. This is the only look at a deployment's own
    fixed = deploy["private_override"]
    if fixed and not await record.is_private(request.app.state.db_pool, fixed):
        await volumes.check_private(fixed, **access)
    async with request_db_connection(request) as conn:
        assert conn is not None
        # The last refusal that leaves both volumes free to change roles
        private, stored_id = await record.before_upload(
            conn, validation_id, name=name, owner=owner, **deploy
        )
    file_id = uuid.uuid4().hex
    path = volumes.private_path(private, stored_id, file_id)
    try:
        async with asyncio.timeout(UPLOAD_SECONDS):
            size, sha256 = await volumes.upload(
                request.stream(), private_volume=private, path=path, cap=cap, **access
            )
    except TimeoutError:
        raise RecordError("upload_timeout") from None
    except ClientDisconnect:
        raise RecordError("upload_cut_off") from None  # nobody is left to read this
    except GatewayError as exc:
        if exc.code == "too_large":
            raise RecordError(f"{kind}_too_large") from None
        raise
    try:
        async with request_db_connection(request) as conn:
            assert conn is not None
            await record.receive_file(
                conn, validation_id, file_id=file_id, kind=kind, name=name, media_type=None,
                size_bytes=size, sha256=sha256, volume_path=path, owner=owner, **deploy,
            )
    except (RecordError, psycopg.Error) as exc:
        # After a lost connection the row may be there, and it must not point at nothing
        if isinstance(exc, _UNDONE) or not isinstance(exc, psycopg.OperationalError):
            await volumes.remove(path, **access)
        raise
    # The file has its row now, so nothing below may remove it
    _wake_runner(request, "a file arrived")
    await _changed(request, validation_id)
    async with request_db_connection(request) as conn:
        assert conn is not None
        return await _view(conn, validation_id, request)


@router.delete("/{validation_id}/files/{file_id}", response_model=ValidationView)
async def remove_file(validation_id: Id, file_id: Id, request: Request) -> ValidationView:
    """Withdraw a file: it stays listed as removed, and stops counting."""
    return await _write(request, record.remove_file, validation_id, file_id)


# What the page itself may show. Everything else is a download.
_INLINE = frozenset({"video/mp4", "video/quicktime", "video/webm", "image/png", "image/jpeg"})
_RANGE_RE = re.compile(r"bytes=([0-9]*)-([0-9]*)")


def _span(asked: str | None, size: int) -> tuple[int, int] | None:
    """The first and last byte of a Range header; None for the whole file, which is also the
    answer to anything that is not one well-formed range. ``bad_range`` past the file's end."""
    match = _RANGE_RE.fullmatch((asked or "").strip())
    if match is None or match.group(0) == "bytes=-":
        return None
    # A number this long is past any file, and int() refuses a longer one
    first, last = (int(n[:20]) if n else None for n in match.groups())
    if first is None:
        assert last is not None
        first, last = max(size - last, 0) if last else size, None
    if last is not None and last < first:
        return None
    if first >= size:
        raise RecordError("bad_range")
    return first, size - 1 if last is None else min(last, size - 1)


@router.get(
    "/{validation_id}/files/{file_id}/content", response_class=Response,
    responses={
        200: {"content": {"application/octet-stream": _BINARY}},
        206: {"description": "Partial Content",
              "content": {"application/octet-stream": _BINARY}},
        416: {"model": ValidationErrorView},
    },
)
async def get_file_content(
    validation_id: Id,
    file_id: Id,
    request: Request,
    range_header: Annotated[
        str | None, Header(alias="Range", description="One range, to seek in a video")
    ] = None,
) -> Response:
    """A checked file, from the private volume. A long range is answered with its first part."""
    async with request_db_connection(request) as conn:
        assert conn is not None
        file = await record.get_file(conn, validation_id, file_id, owner=_owner(request))
    if file["state"] != "checked":
        raise RecordError("file_not_checked")
    path, size, media_type = file["volume_path"], file["size_bytes"], file["media_type"]
    shown = "inline" if media_type in _INLINE else "attachment"
    headers = {
        "Accept-Ranges": "bytes",
        "Cache-Control": "private, no-store",
        "Content-Disposition": f"{shown}; filename*=UTF-8''{quote(file['name'], safe='')}",
        "X-Content-Type-Options": "nosniff",
    }
    try:
        span = _span(range_header, size)
    except RecordError as exc:
        refused = _refusal(exc.code)
        refused.headers["Content-Range"] = f"bytes */{size}"
        return refused
    if span is not None:
        part = await volumes.read_range(path, *span, **_access(request))
        headers["Content-Range"] = f"bytes {span[0]}-{span[0] + len(part) - 1}/{size}"
        return Response(part, status_code=206, media_type=media_type, headers=headers)
    chunks = volumes.download(path, cap=size, **_access(request))
    first = await anext(chunks, b"")  # so that a refusal is still an answer

    async def body() -> AsyncIterator[bytes]:
        async with contextlib.aclosing(chunks):
            yield first
            async for chunk in chunks:
                yield chunk

    headers["Content-Length"] = str(size)
    return StreamingResponse(body(), media_type=media_type, headers=headers)


@router.post("/{validation_id}/points", response_model=ValidationView, status_code=201)
async def add_point(validation_id: Id, body: PointBody, request: Request) -> ValidationView:
    return await _write(request, record.add_point, validation_id, **body.model_dump())


@router.put("/{validation_id}/points", response_model=ValidationView)
async def answer_points(
    validation_id: Id, body: PointAnswersBody, request: Request
) -> ValidationView:
    """Confirm several points at once, or take that back. ``points_changed``: nothing was saved."""
    return await _write(request, record.answer_points, validation_id, **body.model_dump())


@router.put("/{validation_id}/points/{point_id}", response_model=ValidationView)
async def answer_point(
    validation_id: Id, point_id: Id, body: PointAnswerBody, request: Request
) -> ValidationView:
    return await _write(
        request, record.update_point, validation_id, point_id, **body.model_dump()
    )


@router.put("/{validation_id}/source", response_model=ValidationView)
async def set_source(validation_id: Id, body: SourceBody, request: Request) -> ValidationView:
    """Saving the same repo again changes nothing, and is refused as ``source_unchanged`` so that
    the owner hears it. To review newer code, open a new cycle."""

    async def change(*args: Any, **given: Any) -> None:
        if not await record.set_source(*args, **given):
            raise RecordError("source_unchanged")

    return await _write(request, change, validation_id, **body.model_dump())


@router.post("/{validation_id}/items/{item_id}/claim", response_model=ValidationView)
async def add_claim(
    validation_id: Id, item_id: Id, body: ClaimBody, request: Request
) -> ValidationView:
    """What the partner says about an item. It earns no points; Databricks will check it."""
    return await _write(request, record.add_claim, validation_id, item_id, body.words)


@router.post(
    "/{validation_id}/check", response_model=ValidationView, dependencies=[Depends(_owned)]
)
async def check(validation_id: Id, request: Request) -> ValidationView:
    """Check everything in the open cycle that is not settled yet. It runs in the background; work
    that paused after an error is tried now."""
    return await _write(request, record.request_check, validation_id)


async def _package_view(db: DbTarget, validation_id: str, request: Request) -> PackageView:
    owner = _owner(request)
    now = await record.get_validation(db, validation_id, owner=owner)
    row, state, ended = now.package, "draft", None
    if row is not None and row["state"] == "written":
        state = "written"
        manifest = await record.get_manifest(db, row["package_id"], owner=owner)
        sha256 = row["manifest_sha256"]
    else:
        if now.checklist is None or now.validation["expectations"] is None:
            raise package.CannotSend(now.stops)
        manifest, sha256 = package.build_manifest(now)
        approved = await package.approved_manifest(db, now)
        if approved is not None and await _package_approved(db, now, request):
            state = "approved"
            manifest, sha256 = package.as_approved(now, approved)
        elif approved is not None:
            # With what describes the app as it was, or an update would be named for nothing
            changed = package.changes(approved, package.as_approved(now, approved)[0])
            moved = package.outbox_changed(now, await _outbox(db, request))
            if changed or moved:
                ended = PackageApprovalEndedView(
                    app_version=approved["app_version"], outbox_changed=moved,
                    changes=[
                        PackageChangeView(**{"hides_secret": False, **change}) for change in changed
                    ],
                )
    settled = row if row is not None and state != "draft" else {}
    return PackageView(
        state=state,  # type: ignore[arg-type]
        manifest=_manifest_view(manifest),
        manifest_sha256=sha256,
        can_send=now.can_send and now.is_open,
        stops=_stops(now),
        approval_ended=ended,
        seen_secrets=None if state == "written" else [
            SeenSecretView(**seen) for seen in package.seen_secrets(now)
        ],
        pages=[PackagePageView(entry=name, html=page) for name, page in pages.items()]
        if (pages := package.pages_of(manifest)) is not None else None,
        summary=package.summary_of(manifest),  # type: ignore[arg-type]
        approved_at=_at(settled.get("approved_at")),
        # On an approved row it is when a write began that did not end well
        written_at=_at(settled.get("written_at")) if state == "written" else None,
        package_path=sent_path(now),
        package_sha256=sent_sha256(now),
    )


async def _after_package(
    validation_id: str, event: str, request: Request, **details: str
) -> PackageView:
    await _changed(request, validation_id)
    emit_security_audit(
        event, actor=_owner(request), details={"validation_id": validation_id, **details})
    async with request_db_connection(request) as conn:
        assert conn is not None
        return await _package_view(conn, validation_id, request)


@router.get("/{validation_id}/package", response_model=PackageView)
async def get_package(validation_id: Id, request: Request) -> PackageView:
    async with request_db_connection(request) as conn:
        assert conn is not None
        return await _package_view(conn, validation_id, request)


DOWNLOAD_SECONDS = 1800.0  # for the way to the browser: the largest needs about 1.4 Mbit/s
DOWNLOAD_NAME = "validation-package.zip"  # the screen's message names it (``HandOver.tsx``)
_downloads = 0


class _Download(StreamingResponse):
    """A checked copy, on its way to the browser. However that ends, the copy goes, and the place
    is free again."""

    def __init__(self, copy: BinaryIO) -> None:
        async def pieces() -> AsyncIterator[bytes]:
            while piece := await package._in_thread(copy.read, package.WRITE_CHUNK_BYTES):
                yield piece

        self._copy = copy
        size = os.fstat(copy.fileno()).st_size
        super().__init__(pieces(), media_type="application/zip", headers={
            "Cache-Control": "private, no-store",
            "Content-Disposition": f'attachment; filename="{DOWNLOAD_NAME}"',
            "Content-Length": str(size),
            "X-Content-Type-Options": "nosniff",
        })

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        global _downloads
        try:
            async with asyncio.timeout(DOWNLOAD_SECONDS):
                await super().__call__(scope, receive, send)
        except TimeoutError:
            # The server closes the connection, so the browser knows that it is not all of it
            logger.warning("A download took too long and was stopped")
        finally:
            _downloads -= 1
            self._copy.close()


async def _while_there(request: Request, work: Coroutine[Any, Any, _T]) -> _T | None:
    """What ``work`` gives, or None if the browser, or the proxy for it, went away first. Then
    ``work`` is stopped, so that a new try does not wait for it."""

    async def gone() -> None:
        while (await request.receive())["type"] != "http.disconnect":
            pass

    working, leaving = asyncio.create_task(work), asyncio.create_task(gone())
    try:
        await asyncio.wait({working, leaving}, return_when=asyncio.FIRST_COMPLETED)
        return working.result() if working.done() else None
    finally:
        await stop_tasks((working, leaving))


@router.get(
    "/{validation_id}/package/content", response_class=Response,
    responses={200: {"content": {"application/zip": _BINARY}}},
)
async def download_package(
    validation_id: Id,
    request: Request,
    sha256: Annotated[
        str, Query(pattern=r"^[0-9a-f]{64}$", description="package_sha256 of the page. It only"
                   " refuses: what is read is the package of this validation's newest check")
    ],
) -> Response:
    """The package that was sent, for the partner to hand over. It is read as the owner, and all
    of it is compared with what was approved before the browser gets any of it."""
    global _downloads
    owner = _owner(request)
    async with request_db_connection(request) as conn:
        assert conn is not None
        now = await record.get_validation(conn, validation_id, owner=owner)
    path, sent = sent_path(now), sent_sha256(now)
    if path is None or sent is None or now.package is None:
        raise RecordError("nothing_to_download")
    if sha256 != sent:
        raise RecordError("not_the_last_sent")
    if _downloads >= MAX_DOWNLOADS:
        raise RecordError("download_busy")
    _downloads += 1
    details = {"validation_id": validation_id, "package_id": now.package["package_id"]}
    try:
        copy = await _while_there(request, package.read_sent(path, sent, **_access(request)))
        if copy is None:
            _downloads -= 1
            return Response(status_code=503)  # nobody is left to read this
    except BaseException as exc:
        _downloads -= 1
        if isinstance(exc, RecordError):
            emit_security_audit(
                "validation_package_download_refused", actor=owner,
                details={**details, "reason": exc.code},
            )
        raise
    emit_security_audit("validation_package_download", actor=owner, details=details)
    return _Download(copy)


@router.put(
    "/{validation_id}/package/seen-secret", response_model=PackageView,
    dependencies=[Depends(_owned)],
)
async def answer_seen_secret(
    validation_id: Id, body: SeenSecretBody, request: Request
) -> PackageView:
    """The partner looked at what reads like a token in a file, and says it is not a real one. The
    package says that they did. For this file and this place only."""
    async with request_db_connection(request) as conn:
        assert conn is not None
        await package.answer_seen(
            conn, validation_id, **body.model_dump(), owner=_owner(request), **_deploy(request)
        )
    return await _after_package(
        validation_id, "validation_seen_secret_answered", request, file_id=body.file_id,
        answer="not_real" if body.not_real else "taken_back",
    )


@router.post(
    "/{validation_id}/package/approve", response_model=PackageView, dependencies=[Depends(_owned)]
)
async def approve_package(
    validation_id: Id, body: ApprovePackageBody, request: Request
) -> PackageView:
    """Approve the manifest that was shown; refused if it is no longer the same."""
    async with request_db_connection(request) as conn:
        assert conn is not None
        await package.approve(
            conn, validation_id, body.manifest_sha256, owner=_owner(request), **_deploy(request)
        )
    return await _after_package(validation_id, "validation_package_approved", request)


@router.post(
    "/{validation_id}/package/send", response_model=PackageView, dependencies=[Depends(_owned)]
)
async def send_package(
    validation_id: Id, request: Request, body: SendPackageBody | None = None
) -> PackageView:
    """Write the approved package to the outbox, if it is the one the caller names."""
    if body is None or body.manifest_sha256 is None:
        raise RecordError("package_not_named")
    pool, deploy, access = request.app.state.db_pool, _deploy(request), _access(request)
    await _changed(request, validation_id)  # what an earlier try left, before the new one goes out
    # The writer is bound to the outbox in use now; ``send`` holds and checks its own reading of it
    outbox = await _outbox(pool, request)
    if outbox is None:
        raise RecordError("volumes_not_set")
    # Before the first write there: the deployment may have set it, or files came since it was saved
    if not await record.is_outbox(pool, outbox):
        await volumes.check_outbox(outbox, **access)
    await package.send(
        pool, validation_id, body.manifest_sha256, owner=_owner(request), **deploy,
        read_private=partial(volumes.download, **access),
        write_outbox=partial(package.write_outbox, outbox=outbox, **access),
    )
    _wake_runner(request, "a package was sent")  # it set the dates of the next check
    return await _after_package(validation_id, "validation_package_sent", request)
