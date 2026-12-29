"""Where a validation stands, and the one thing to do next (#513).

Pure functions over a ``record.Snapshot``: no database, no request. The screens, the list and the
agent get it through ``api/validations.py``, which adds what only ``package.py`` knows. This module
may not import that one: it is the door out, and only the owner's request handler may open it.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable
from typing import Any, Final, Literal

from codaf.api.views import NextStepView, RefusedFileView, ValidationStage
from codaf.validation import compared, log_checks, record
from codaf.validation.file_checks import MAX_DEMO_SECONDS
from codaf.validation.record import Row, Snapshot
from codaf.validation.status import ItemResult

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


def _answer_databricks(
    now: Snapshot, title_of: Callable[[Row], str | None]
) -> NextStepView | None:
    """The first copied question without an answer. The words never repeat what was pasted: the
    agent reads them too."""
    asked = next((q for q in now.questions if q["answer"] is None), None)
    if asked is None:
        return None
    items = {r.item.id: r.item for r in now.results}
    item = items.get(asked["item_id"])
    title = title_of(asked)
    words = _STEPS["answer_databricks"][1]
    if title is None:
        words = words.partition(" It is about")[0]
    step = NextStepView(
        code="answer_databricks", who="you", text=words.format(title=title),
        item_id=item.id if item else None, fact_id=None, question_id=asked["question_id"],
        refused_file=None,
    )
    return step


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
# In place of the words above, while the last code that was read is not the code named now (#560).
# More proof clears nothing here, and the code may never be there again
_LAST_READ = "Your code spoke against this item when it was last read: {title}."
_NOT_READ = " Its newest version could not be read."
_LATEST = (
    "check your latest code. If it is gone, point to the public repository that your code is in"
    " now."
)
_PUBLIC = " Make sure that the repository is public and that its name is right, then "
_POINT_TO = " Fix it, and point to the public repository that your code is in now."
# What the partner can put right in the name, or by making the repository public
_WRONG_NAME = frozenset({
    "private_or_missing", "commit_not_found", "not_public_github", "no_head", "bad_commit",
})
_FIX_LOGS = (
    "Your logs speak against this item: {title}. Fix it, run the product again, then check your"
    f" logs. What it did in the last {log_checks.WINDOW.days} days counts."
)
_FIX_SET_UP = (
    "What is set up in your workspace speaks against this item: {title}. Change it, then check"
    " your logs."
)


def _fix_code(now: Snapshot, older: bool) -> str:
    """``older``: what speaks against the item is not from the code named now."""
    if not older:
        return _FIX_CODE
    if now.cycle["repo"] is None:
        return _LAST_READ + _POINT_TO
    why = {w["error_code"] for w in _readers(now, "failed") if w["kind"] == "repo_review"}
    if not why:
        return f"{_LAST_READ} Fix it, then check your latest code."
    first = _PUBLIC if why & _WRONG_NAME else (
        " Ask an admin for access to what the check needs, then " if "needs_grant" in why
        else " Fix it, then ")
    return f"{_LAST_READ}{_NOT_READ}{first}{_LATEST}"


def _fix(now: Snapshot, item: Any) -> NextStepView:
    """What clears this item: more proof beside what speaks against it never does (#439). The words
    name no file: the agent reads them, and a name is the partner's."""
    against = [o for o in compared.counting(now)
               if o["item_id"] == item.id and o["observation"] == "contradicts"]
    logs = [o for o in against if o["source"] == "log"]
    # An uploaded bundle is a file to remove; its next version is another upload
    code = {o["observation_id"] for o in against
            if o["source"] == "repo" and compared.file_of(now, o) is None}
    older = {o["observation_id"] for o in compared.of_older_code(now)}
    files = len(against) - len(logs) - len(code)
    check = log_checks.CHECKS.get(item.id)
    logs_words = _FIX_LOGS if check is None or check.tables else _FIX_SET_UP
    found = [(name, words) for name, there, words in (
        ("your files", files, _FIX_FILES if files > 1 else _FIX_FILE),
        ("your code", code, _fix_code(now, bool(code & older))),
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


_SEEN_EARLY = (
    "One of your files seems to show a password or a token. Under Your files you see where. If it"
    " is real, make it invalid now. "
)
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
    who, text = _trying_again("Comparing your evidence", rows)
    if compared.of_older_code(now) and any(w["kind"] == "repo_review" for w in rows):
        text = f"The newest version of your code could not be read yet. {text}"
    return _step("wait_for_checks", words=(who, text))


def _is_from_before(now: Snapshot, item: Any) -> tuple[bool, list[Row]]:
    """Whether all that speaks against an item is what was read in the logs or the code before this
    check looked again, and the rows that failed to look again only once."""
    against = [o for o in compared.counting(now)
               if o["item_id"] == item.id and o["observation"] == "contradicts"]
    older = {o["observation_id"] for o in compared.of_older_code(now)}
    if not all(
        o["source"] in ("log", "repo") and o["evidence"].get("from_check")
        or o["observation_id"] in older for o in against
    ):
        return False, []
    sources = {o["source"] for o in against}
    return True, [
        m["row"] for m in compared.not_compared(now) if m["item_id"] == item.id
        and m["source"] in sources and m["row"] and m["row"]["state"] == "failed"
        and m["tries"] < 2
    ]


def _look_again(now: Snapshot, item: Any, failed: list[Row]) -> NextStepView:
    """After the first failure: ask for another try, and say which code speaks against the item."""
    why = {w["error_code"] for w in failed if w["kind"] == "repo_review"}
    if now.cycle["repo"] is None or not why - {*_WHY_FAILED}:
        return _check_again(failed)
    if why & _WRONG_NAME and not any(
        o["item_id"] == item.id and o["source"] == "repo"
        and o["evidence"].get("code_of") == now.basis.code for o in compared.counting(now)
    ):
        return _fix(now, item)  # another try with the same wrong name is none: it has the field
    first = _PUBLIC + "check again." if why & _WRONG_NAME else " Check again."
    return _step("check_again", words=(
        "you", (_LAST_READ + _NOT_READ + first).format(title=item.title)))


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
    now: Snapshot, *, package_approved: bool, has_open_place: Callable[[Snapshot], bool],
    title_of: Callable[[Row], str | None],
) -> tuple[ValidationStage, NextStepView]:
    """Where a validation stands, and the one thing to do next. Pure.

    The screens and the agent's state check both use this, so they never disagree.
    ``package_approved``: the owner approved the package as it would be built now.
    ``has_open_place``: whether a file seems to show a password or a token that the partner said
    nothing about (#510). It is told at once, before whatever the step is (#525).
    ``title_of``: the title of the item that a copied question is about.
    """
    stage, step = _stands(
        now, package_approved=package_approved, has_open_place=has_open_place, title_of=title_of)
    if now.is_open and step.text != _LOOK_FIRST[1] and has_open_place(now):
        step = step.model_copy(update={"text": _SEEN_EARLY + step.text})
    return stage, step


def _stands(
    now: Snapshot, *, package_approved: bool, has_open_place: Callable[[Snapshot], bool],
    title_of: Callable[[Row], str | None],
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
    work, searching = compared.live_rows(now), compared.searching(now)
    # Work that waits for a time can wait for hours, so only this holds the owner up
    # Another try without a warehouse is over in seconds, and must not take away what is on the page
    busy = {w["kind"] for w in work
            if w["state"] in ("ready", "running") and w["error_code"] not in _WAREHOUSE
            or w in searching}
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

    if asked := _answer_databricks(now, title_of):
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
                return "prove", _look_again(now, r.item, failed_once) if failed_once else _fix(
                    now, r.item)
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
