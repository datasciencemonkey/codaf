"""Which checklist items were compared with which evidence, and which still have to be (#377).

The rule: every item that counts is compared with every current piece of evidence that can prove it
or speak against it. That another file already proves an item is no reason to leave one out.

Each answer of a model keeps what it was asked with (``asked_with``), in three parts:

1. The clip's own moments, but for the ones that the partner left out. They are evidence: an
   answer about others is out of date. To confirm one as it stands changes nothing (#567).
2. The partner's words that say where to look: the expectations, and moments of no clip. They prove
   nothing, so the answer still counts. But it could be another one now, so the owner is asked once
   to check again.
3. The reader: its version, its model and the checklist's own text. The partner changed nothing, so
   nobody is asked for anything. Check asks again what is not settled.

A small change of the description (``rewording.py``, #514) is as if the partner changed nothing for
what is settled. Each answer keeps the hash of the text it was given with (``said``), and the new
text is judged against that one.

If all three are the same, asking again would only cost a model call. That goes for the same bytes
too, whatever they are called or uploaded as: an upload takes over what is known about its bytes
(``from_same_bytes``, #533).

Pure functions over a ``record.Snapshot``. The planner, the readers, the progress, the next step and
the package all ask here, so they cannot disagree.
"""

from __future__ import annotations

import hashlib
import json
import os
from collections import Counter
from collections.abc import Collection, Iterable, Mapping
from dataclasses import replace
from typing import TYPE_CHECKING, Any, Final

from codaf.interfaces.main_agent import DEFAULT_MAIN_AGENT_MODEL
from codaf.validation import status
from codaf.validation.gateway import EVIDENCE_MODEL
from codaf.validation.log_checks import CHECKS
from codaf.validation.repo_source import PROBLEMS
from codaf.validation.status import Observation

if TYPE_CHECKING:
    from codaf.validation.record import Snapshot

Row = dict[str, Any]

# Raise it when what a reader sends to its model changes, so that "Check again" asks again. A test
# fails until it is raised.
READER_VERSION: Final = 2
# Who judges a changed description (``rewording.py``). Raise the version when its rules change: a
# verdict counts only for the model and the version that gave it. A test fails until it is raised
JUDGE_MODEL: Final = "system.ai.claude-haiku-5-5"
JUDGE_VERSION: Final = 1
# How many verdicts one earlier text gets, so that nobody changes a word until one is "small"
MAX_VERDICTS: Final = 5
# How often one question may end in an answer that cannot be used before it is not asked again
MAX_UNUSABLE: Final = 3
# The proof source each kind of file is evidence for (a repo bundle is read as `repo`)
FILE_SOURCE = {"demo": "demo", "diagram": "diagram", "other": "document"}

# In place of what a model was asked with: a search ran over its whole window and found no rows. It
# replaces what an earlier search said, but its row goes on looking, because logs come late
NO_ROWS_YET: Final = "no_rows_yet"
# The codes of ``log_checks`` for logs that nobody searched. The only list of them: the runner hands
# it to its SQL, and a test holds the page's own copy to it
NO_WAREHOUSE: Final = ("no_running_warehouse", "warehouse_not_running")
# In a package, for the source "log": the logs were not checked. It cannot be told whether there
# never was a warehouse or it was stopped, and the page for Databricks should say both (#502).
# These words are in approved packages, so they never change
LOGS_NOT_SEARCHED: Final = "No SQL warehouse was running."
_WHY: Final[dict[str, str]] = {
    "needs_grant": "The check needs access that the app did not have.",
    "permission_denied": "The check needs access that the app did not have.",
    "document_too_long": "It is too long for the reader.",
    "file_changed": "The stored file is not the one that was uploaded.",
    **dict.fromkeys(NO_WAREHOUSE, LOGS_NOT_SEARCHED),
    **dict.fromkeys(PROBLEMS, "The code could not be read."),
}
_UNUSABLE = "The reader looked at it and gave no usable answer."
_FAILED = "The check did not finish because of an error."
_NO_ROWS = "Nothing was found in the logs so far."
_UNREACHABLE = "The service that reads it could not be reached."
_NOT_YET = "It was not compared yet."
_READS_A_FILE: Final = ("check_file", "read_demo", "match_evidence", "read_diagram")
# Why a contradiction no longer counts. The partner and Databricks both read these
_REMOVED = "The file was removed."
_UPLOADED_AGAIN = "The file was removed, and the same file was uploaded again."
_REWORDED = (
    "It was compared again after the description or a moment was changed, and the answer was"
    " another one."
)
_ANOTHER = "It was compared again, and the answer was another one."
_LATER_LOGS = "A later search of the logs gave another answer."
_QUIET_LOGS = "The logs were searched again and had no rows."
_OTHER_CODE = "That code is no longer the code under review."
_OTHER_AGENT = "The logs are now searched for another User-Agent."
_OTHER_TYPE = "The partner type was changed after this, and a new check was started."
_NEXT_CHECK = "A new check was started after this."
_WRITTEN = "The package of that check was written, and a new check was started after this."


def source_of(file: Mapping[str, Any]) -> str | None:
    """What a checked file is evidence as. A clip is watched like a demo, whatever its kind."""
    if (file.get("media_type") or "").startswith("video/"):
        return "demo"
    return FILE_SOURCE.get(file["kind"])


def moments_that_count(now: Snapshot, file_id: str | None = None) -> list[Row]:
    """Every moment that the partner did not leave out, answered or not (#567); with ``file_id``,
    not those of another file."""
    return [
        {"start_s": p["start_s"], "what": p["detail"] or p["title"]}
        for p in now.points
        if p["state"] != "dismissed" and (file_id is None or p["file_id"] in (None, file_id))
    ]


def _sha(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, default=str).encode()).hexdigest()[:16]


def review_model() -> str:
    """The model that reviews code."""
    return os.environ.get("CODAF_ORCHESTRATOR_MODEL") or DEFAULT_MAIN_AGENT_MODEL


def _plain(text: str | None) -> str | None:
    """A description with other spaces and line breaks is the same text (#514)."""
    return None if text is None else " ".join(text.split())


def text_key(text: str | None) -> str:
    return hashlib.sha256((_plain(text) or "").encode()).hexdigest()


def verdict_key(text: str | None) -> str:
    """Where the verdict on the change to ``text`` is kept: also by who gives it."""
    return f"{text_key(text)}:{_judge()}"


def _judge() -> str:
    return f"{JUDGE_MODEL}@{JUDGE_VERSION}"


def verdicts_given(verdicts: Mapping[str, str]) -> int:
    """Of the judge of now."""
    return sum(key.partition(":")[2] == _judge() for key in verdicts)


def _moments(now: Snapshot, source: str, subject: str | None) -> tuple[list[Any], list[Any]]:
    """The moments that count of the clip itself, and those of no clip."""
    own: list[Any] = []
    by_hand: list[Any] = []
    if source == "demo":
        for p in now.points:
            if p["state"] != "dismissed" and p.get("file_id") in (None, subject):
                words = [p.get("start_s"), p.get("detail") or p.get("title")]
                (by_hand if p.get("file_id") is None else own).append(words)
    return own, by_hand


def said_with(now: Snapshot, source: str, subject: str | None) -> str:
    """The partner's words in a question, each part by itself: ``<description>:<moments>``."""
    _, by_hand = _moments(now, source, subject)
    return f"{text_key(now.validation.get('expectations'))}:{_sha(by_hand)}"


def asked_with(now: Snapshot, source: str, subject: str | None) -> str:
    """What a model would be asked with now about ``subject``: ``<evidence>:<words>:<reader>``."""
    own, by_hand = _moments(now, source, subject)
    words = [_plain(now.validation.get("expectations")), by_hand]
    model = review_model() if source == "repo" else EVIDENCE_MODEL
    reader = [READER_VERSION, model, now.checklist_sha256]
    return ":".join(_sha(part) for part in (own, words, reader))


def track_asked_with(now: Snapshot) -> str:
    """The same for the suggestion of a partner type."""
    return _sha([moments_that_count(now), _plain(now.validation.get("expectations"))])


def moments_are_asked_about(now: Snapshot, file_id: str) -> bool:
    """Whether the newest comparison of a clip, over or not, is about its moments as they are. Then
    an answer that changed no word of them is no reason for another one."""
    own = asked_with(now, "demo", file_id).partition(":")[0]
    return any(
        w["kind"] == "match_evidence" and w["input"].get("file_id") == file_id
        and (w["input"].get("asked_with") or "").partition(":")[0] == own
        for w in newest_rows(now))


def with_known_words(now: Snapshot) -> Snapshot:
    """``now`` with ``asked_with`` as it is written today. Before #514 it had the hash of the text
    with its line breaks, and the update is no reason to ask anybody again."""
    text = now.validation.get("expectations")
    if text == _plain(text):
        return now
    by_hand = _moments(now, "demo", None)[1]
    today = {_sha([text, hand]): _sha([_plain(text), hand]) for hand in ([], by_hand)}

    def known(rows: list[Row], field: str) -> list[Row]:
        found = []
        for row in rows:
            own, _, rest = (row[field].get("asked_with") or "").partition(":")
            words, _, reader = rest.partition(":")
            found.append(row if words not in today else {
                **row, field: {**row[field], "asked_with": f"{own}:{today[words]}:{reader}"}})
        return found

    return replace(
        now, observations=known(now.observations, "evidence"), work=known(now.work, "input"))


def asked_the_same(asked: str, before: str, after: str) -> str:
    """``asked`` for the next check's copy of the evidence. What was up to date in the check
    before is up to date in the new one, and what was old stays old. The reader's part stays."""
    parts = zip(asked.split(":"), before.split(":"), after.split(":"), strict=True)
    own, words, (reader, _, _) = parts
    return ":".join([*(new if was == then else was for was, then, new in (own, words)), reader])


def said_the_same(said: str, before: str, after: str) -> str:
    """The same for ``said``. The description stays the one that the answer was given with."""
    (text, by_hand), then, new = (s.split(":") for s in (said, before, after))
    return f"{text}:{new[1] if by_hand == then[1] else by_hand}"


def _answers(now: Snapshot, source: str, subject: str | None) -> list[Row]:
    """The answers of ``source`` about ``subject``; the logs have none, but a name they were
    searched for. A search of an earlier check counts until this one was made, and is no reason
    not to make it. The same goes for a review, if everything is to be asked again (``ask_again``).
    """
    return [
        o for o in now.observations
        if o["source"] == source and (
            o["evidence"].get("user_agent") in (None, now.basis.user_agent_product)
            and not o["evidence"].get("from_check")
            and o["evidence"].get("asked_with") != NO_ROWS_YET
            if source == "log" else o["subject"] == subject and not o["evidence"].get("ask_again")
        )
    ]


def _newest(answers: list[Row]) -> dict[str, Row]:
    """Per item the last usable answer, which is the one that counts. An answer from before to the
    same question is not enough: the owner may have changed a moment and changed it back."""
    return {o["item_id"]: o for o in answers if o["observation"] != "unusable"}  # oldest first


def compared(now: Snapshot, source: str, subject: str | None) -> set[str]:
    """Items whose newest answer about ``subject`` is about it as it is now."""
    own = asked_with(now, source, subject).partition(":")[0]
    return {
        item_id for item_id, o in _newest(_answers(now, source, subject)).items()
        if (o["evidence"].get("asked_with") or own).partition(":")[0] == own
    }


def _words(asked: str | None) -> str | None:
    """The evidence and the partner's words, without the reader."""
    return asked.rpartition(":")[0] if asked else None


def _other_words(now: Snapshot, source: str, subject: str | None) -> dict[str, Row]:
    """Per item the answer that counts, if it was asked for with other words of the partner."""
    if source == "log":
        return {}
    words = _words(asked_with(now, source, subject))
    newest = _newest(_answers(now, source, subject))
    return {
        item_id: newest[item_id] for item_id in compared(now, source, subject)
        if _words(newest[item_id]["evidence"].get("asked_with")) not in (None, words)
    }


def _text_of(now: Snapshot, source: str, subject: str | None, answer: Row) -> str | None:
    """The key of the description that a settled answer was given with, if that is all that could
    have changed since. None: it is asked again, whatever a judge says of the description.

    Settled: nothing speaks against the item, and it does not wait for this kind of evidence.
    """
    text, _, by_hand = (answer["evidence"].get("said") or "").partition(":")
    result = next((r for r in now.results if r.item.id == answer["item_id"]), None)
    if (
        not text or by_hand != said_with(now, source, subject).partition(":")[2]
        or result is None or result.status in ("failed", "conflict")
        or any(source in group for group in result.unmet)
    ):
        return None
    return text


def asked_otherwise(now: Snapshot, source: str, subject: str | None) -> set[str]:
    """Items with an answer that counts, but was asked for with other words of the partner, so that
    it could be another one now. Not a settled one after a small change (#514)."""
    return set(_other_words(now, source, subject)) - set(_after_small(now, source, subject))


def _after_small(now: Snapshot, source: str, subject: str | None) -> dict[str, Row]:
    """Per item the settled answer that stays, because the description changed only a little."""
    key = verdict_key(now.validation.get("expectations"))
    same = {w["sha256"] for w in now.wordings if w["verdicts"].get(key) == "small"}
    return {
        item_id: answer for item_id, answer in _other_words(now, source, subject).items()
        if _text_of(now, source, subject, answer) in same
    }


def to_judge(now: Snapshot) -> list[str]:
    """The keys of the texts that settled answers were given with and that nobody compared with the
    description of now, the newest answer's first. Not one that had all its verdicts."""
    key = verdict_key(now.validation.get("expectations"))
    known = {w["sha256"] for w in now.wordings
             if key in w["verdicts"] or verdicts_given(w["verdicts"]) >= MAX_VERDICTS}
    found: dict[str, int] = {}
    for source, subject, _ in _subjects(now):
        for answer in _other_words(now, source, subject).values():
            text = _text_of(now, source, subject, answer)
            if text is not None and text not in known:
                found[text] = max(found.get(text, 0), answer["observation_id"])
    return sorted(found, key=lambda text: -found[text])


def texts_in_use(now: Snapshot) -> set[str]:
    """The keys of the texts that the answers that count were given with."""
    return {o["evidence"]["said"].partition(":")[0]
            for o in counting(now) if o["evidence"].get("said")}


def found_before_rewording(now: Snapshot, answer: Row) -> bool:
    """Whether the description says something else now than when this answer was given. Not known,
    so not said, of an answer from before the app kept that."""
    said = answer["evidence"].get("said")
    return bool(said) and said.partition(":")[0] != text_key(now.validation.get("expectations"))


def answered(
    now: Snapshot, source: str, subject: str | None, *, work_id: str | None = None
) -> set[str]:
    """Items that asking again would only cost a model call for: nothing changed since.

    ``work_id``: the row that asks. It takes an unusable answer of its own as an answer. The logs
    change by themselves, so for them only the row's own answers count.
    """
    if source == "log":
        return {o["item_id"] for o in now.observations if work_id and o.get("work_id") == work_id
                and o["evidence"].get("asked_with") != NO_ROWS_YET}
    asked = asked_with(now, source, subject)
    answers = _answers(now, source, subject)
    done = {
        item_id for item_id, o in _newest(answers).items()
        if o["evidence"].get("asked_with") == asked
    }
    # Also where all is asked, such as when points are confirmed again (#532): a small change of the
    # description is none. Not for another reader, as without the change
    reader = asked.rpartition(":")[2]
    done |= {item_id for item_id, o in _after_small(now, source, subject).items()
             if o["evidence"]["asked_with"].rpartition(":")[2] == reader}
    vain = [o for o in answers
            if o["observation"] == "unusable" and o["evidence"].get("asked_with") == asked]
    times = Counter(o["item_id"] for o in vain)
    return done | {
        o["item_id"] for o in vain
        if times[o["item_id"]] >= MAX_UNUSABLE or work_id and o.get("work_id") == work_id
    }


def _same_words(now: Snapshot, answer: Row) -> bool:
    """Whether an answer was asked for with the description of now. Not known, so not said, of one
    from before the app kept that (#514). The moments of a clip do not count: those of a new upload
    are the reader's again, and would be a new try."""
    said = answer["evidence"].get("said") or ""
    return bool(said.partition(":")[0] == text_key(now.validation.get("expectations")))


def from_same_bytes(
    now: Snapshot, known: Iterable[Row], read_again: Collection[str]
) -> list[tuple[Row, str, str, Row]]:
    """What the checked files take over from earlier uploads of the same bytes (#533): the answer,
    then the file, the source and the evidence it counts for from now on.

    ``known``: the usable answers about files since the last yearly check, oldest first, each with
    the file's ``sha256`` and ``file_kind`` and its ``check``. ``read_again``: the demos whose
    moments a reader wrote down for this upload. A file with no answer about an item takes the
    newest to the question of now, whatever it says. If there is none, it takes what was last found
    against the item, which counts until it is asked again. Not what spoke for it: a yes to another
    question proves nothing once a new look is due. After that the file is like any other.
    """
    found = []
    by_item: dict[tuple[str, str], list[Row]] = {}
    for o in known:
        by_item.setdefault((o["sha256"], o["item_id"]), []).append(o)
    for file in now.files:
        source = source_of(file) if file["state"] == "checked" else None
        if source is None:
            continue
        for r in now.results:
            its = by_item.get((file["sha256"], r.item.id), [])
            if not its or any(o["subject"] == file["file_id"] for o in its):
                continue
            reader = asked_with(now, source, file["file_id"]).rpartition(":")[2]
            same = [o for o in its if _same_words(now, o)
                    and (o["evidence"].get("asked_with") or "").rpartition(":")[2] == reader]
            answer = (same or its)[-1]
            if not same and answer["observation"] != "contradicts":
                continue
            # Of an item that this kind of file cannot prove, only what speaks against it
            if answer["observation"] == "contradicts" or any(
                source in group for group in r.item.proof
            ):
                found.append((answer, file["file_id"], source,
                              _taken_over(now, source, file, answer, read_again)))
    return found


def _taken_over(
    now: Snapshot, source: str, file: Row, answer: Row, read_again: Collection[str]
) -> Row:
    """The evidence of an answer about the same bytes, as if it had been given about ``file``.

    If the moments it was given with came back too, it stays about those: another set of them is a
    new question, as without the upload. If they are read again, or it was given with none because
    the clip was no demo, the first ones that the reader saw are no new question."""
    evidence = {**answer["evidence"], "from_file": answer["subject"]}
    waited, given_with = evidence.pop("moments_to_come", None), evidence.pop("moments_of", None)
    if answer["file_kind"] == "demo" and not waited:
        given_with = (evidence.get("asked_with") or "").partition(":")[0]
    came_back = file["kind"] == "demo" and given_with is not None and (
        file["file_id"] not in read_again
        and any(p["file_id"] == file["file_id"] and p["source"] == "demo" for p in now.points))
    if answer["check"] != now.cycle["number"]:
        evidence.setdefault("from_check", answer["check"])
    if asked := evidence.get("asked_with"):
        own, words, _ = asked_with(now, source, file["file_id"]).split(":")
        _, had_words, reader = asked.split(":")
        if came_back:
            own = given_with
        if not _same_words(now, answer):
            words = had_words
        evidence["asked_with"] = f"{own}:{words}:{reader}"
    if said := evidence.get("said"):
        by_hand = said_with(now, source, file["file_id"]).partition(":")[2]
        evidence["said"] = f"{said.partition(':')[0]}:{by_hand}"
    if file["kind"] != "demo":
        if given_with:  # for when it is a demo again
            evidence["moments_of"] = given_with
    elif not came_back and not moments_settled(now, file["file_id"]):
        evidence["moments_to_come"] = True
    return evidence


def moments_settled(now: Snapshot, file_id: str) -> bool:
    """The reader's moments of a demo are there."""
    return any(p["file_id"] == file_id and p["source"] == "demo" for p in now.points)


def goes_on(now: Snapshot, given: Mapping[str, Any]) -> bool:
    """The part of ``still_counts`` that the runner also asks the database, before a row starts and
    at each of its writes (``runner._LIVE``; a test holds the two together). A row of another
    checklist or of a file that is gone ends there. One that reads an older name or source may
    end: what it finds is stored, and counts again if the partner goes back."""
    gone = {f["file_id"] for f in now.files if f["state"] in ("removed", "rejected")}
    return given.get("checklist") in (None, now.cycle["checklist"]) and (
        given.get("file_id") not in gone)


def same_code(cycle: Mapping[str, Any], given: Mapping[str, Any]) -> bool:
    """Whether a review reads the code of this check. One without a commit is for the newest, so
    it is another one as soon as the check has a commit."""
    return (given.get("repo"), given.get("file_id"), given.get("commit_sha")) == (
        cycle["repo"], cycle["source_file_id"], cycle["commit_sha"])


def still_counts(now: Snapshot, kind: str, given: Mapping[str, Any]) -> bool:
    """Whether a background row (its kind and ``input``) is about what is there now: the
    checklist, the file, the repository, the commit and the User-Agent. The one place that decides
    it, for the step, the agent, the runner and the package. A row that failed, waits or runs for
    anything else owes nothing, and nobody is told about it.

    What a row does not name says nothing against it: a search for no User-Agent reads what exists
    in the workspace, whatever the name is. Only the commit is another matter (``same_code``).
    """
    if not goes_on(now, given):
        return False
    if kind == "repo_review":
        return same_code(now.cycle, given)
    if kind == "log_check":
        return given.get("user_agent") in (None, now.basis.user_agent_product)
    if kind == "propose_track":
        return now.cycle["checklist"] is None  # nobody needs a suggestion once the type is there
    return True  # what reads a file: ``goes_on`` has looked at that


def live_rows(now: Snapshot) -> list[Row]:
    """The rows that still count, whatever their state, oldest first. One that ends for a removed
    file, or for an older name or source, holds nobody up."""
    return [w for w in now.work if still_counts(now, w["kind"], w["input"])]


def newest_rows(now: Snapshot) -> list[Row]:
    """Of the rows that still count, the newest for each piece of work. It took over from the ones
    before it, whatever became of them."""
    newest = {
        (w["kind"], w["input"].get("file_id")): w for w in live_rows(now)
        if w["state"] != "cancelled"
    }
    return list(newest.values())


def _reads(now: Snapshot, kind: str, given: Mapping[str, Any]) -> tuple[str, str | None] | None:
    """The source and subject of a row, or None if what it reads no longer counts."""
    if kind == "log_check":  # one for an older name may end, as ``goes_on`` says
        return ("log", None) if goes_on(now, given) else None
    if not still_counts(now, kind, given):
        return None
    if kind == "repo_review":
        return "repo", now.cycle["commit_sha"]
    if kind not in ("match_evidence", "read_diagram"):
        return None
    for file in now.files:
        if file["file_id"] == given.get("file_id"):
            source = source_of(file)
            return (source, file["file_id"]) if source else None
    return None


def owed(
    now: Snapshot, kind: str, given: Mapping[str, Any], work_id: str | None,
    *, reads: tuple[str, str | None] | None = None,
) -> list[str]:
    """The items a row still has to answer, in the order of the checklist. ``reads``: the source
    and subject, once the reader knows them for sure."""
    reads = reads or _reads(now, kind, given)
    if reads is None:
        return []
    wanted = set(given.get("item_ids") or ()) - answered(now, *reads, work_id=work_id)
    return [r.item.id for r in now.results if r.item.id in wanted and r.status != "not_applicable"]


def counting(now: Snapshot) -> list[Row]:
    """The stored rows of the answers that count, as ``status.counting`` picks them."""
    rows = {o["observation_id"]: o for o in now.observations}
    return [rows[o.observation_id]
            for o in status.counting(map(Observation.of, now.observations), now.basis)]


def answered_against(now: Snapshot) -> list[Row]:
    """The searches that found something against an item and now wait for the rows of others. One
    row answers an item once, so for that item it is over: Check starts another in its place, or
    the owner could not clear it for a day (#531)."""
    against = {(o["work_id"], o["item_id"]) for o in counting(now)
               if o["source"] == "log" and o["observation"] == "contradicts"}
    return [
        w for w in live_rows(now)
        if w["kind"] == "log_check" and w["state"] == "waiting" and not w["error_code"]
        and w.get("waiting_for") == "time"
        and any((w.get("work_id"), i) in against for i in w["input"].get("item_ids") or ())
    ]


def of_older_code(now: Snapshot) -> list[Row]:
    """The answers that count and are not about the code named now, because nobody read that for
    their item yet (``status.counting``)."""
    basis = now.basis
    return [o for o in counting(now) if o["source"] == "repo" and not (
        basis.commit_is_known and o["subject"] == basis.commit_sha)]


def file_of(now: Snapshot, answer: Row) -> Row | None:
    """The file that an answer is about and that takes it away when it is removed. The code of an
    uploaded bundle is one too, whatever code is named now."""
    if answer["source"] != "repo":
        return next((f for f in now.files if f["file_id"] == answer["subject"]), None)
    return next(
        (f for f in now.files if f["sha256"] == answer["evidence"].get("code_of")), None)


def unfinished(now: Snapshot) -> list[Row]:
    """The search of the logs and the review of the code that a check after the first still owes.
    Until each was made once, what is known about them is from an earlier check, so nothing may be
    approved or sent.

    One that failed for good, that found no rows yet and looks again later, or that had no
    warehouse to run on was made: a check that can never work holds nobody up (#480).
    """
    if not now.is_open or now.cycle["number"] == 1:
        return []
    rows: dict[str, list[Row]] = {}
    for w in now.work:  # oldest first
        if w["kind"] not in ("log_check", "repo_review") or w["state"] == "cancelled":
            continue
        # A newest commit that could not be looked up was a look too, also once another row did
        commit = w["input"].get("commit_sha") or now.cycle["commit_sha"]
        if still_counts(now, w["kind"], {**w["input"], "commit_sha": commit}):
            rows.setdefault(w["kind"], []).append(w)
    owed = []
    for its in rows.values():
        waits = [w for w in its if w["error_code"] not in NO_WAREHOUSE and (
            w["state"] in ("ready", "running")
            or w["state"] == "waiting" and (w["error_code"] or w["waiting_for"] == "owner"))]
        if len(waits) == len(its):
            owed.append(its[-1])
    return owed


def searching(now: Snapshot) -> list[Row]:
    """The searches of the logs that run right now (#502). What they find would not be in a package
    that is sent meanwhile, so nothing is approved or sent then, in any check.

    A new try without a warehouse is none before a warehouse took its first query: that is over in
    a second, and must not take away what is on the page. Every search ends by itself: a query has
    a time limit, and so has the whole row (``runner.HANDLER_SECONDS``)."""
    return [
        w for w in live_rows(now)
        if w["kind"] == "log_check" and w["state"] == "running"
        and (w["error_code"] not in NO_WAREHOUSE or w["input"].get("has_warehouse"))
    ]


def being_read(now: Snapshot) -> list[Row]:
    """What an approval and a send wait for: each file that is being checked, read or compared, or
    that waits for a sign-in; a review of the code that runs; and ``unfinished`` and ``searching``.
    No score holds a package any more, so without this one could go before anybody looked (#567).

    A row that failed holds nothing, nor does one of a file that waits for a time: the package says
    what was not compared. In a check after the first, a paused search of the logs or review of the
    code does hold it, until each was made once (``unfinished``)."""
    if not now.is_open:
        return []
    return [*unfinished(now), *searching(now), *(
        w for w in live_rows(now) if w["kind"] in _READS_A_FILE and (
            w["state"] in ("ready", "running") or w["waiting_for"] == "owner")
        or w["kind"] == "repo_review" and w["state"] == "running")]


def _subjects(now: Snapshot) -> list[tuple[str, str | None, str | None]]:
    """Everything there is to compare with: source, subject, and the file it is."""
    found: list[tuple[str, str | None, str | None]] = []
    checked = [f for f in now.files if f["state"] == "checked"]
    for file in checked:
        source = source_of(file) if file["kind"] in FILE_SOURCE else None
        if source is not None:
            found.append((source, file["file_id"], file["file_id"]))
    if now.cycle["repo"] or now.cycle["source_file_id"] in {f["file_id"] for f in checked}:
        found.append(("repo", now.cycle["commit_sha"], None))
    return [*found, ("log", None, None)]


def could_differ(now: Snapshot) -> set[str]:
    """Items worth one more Check, because the partner's words changed since their answer.

    Not those for which that was tried in vain with the words as they are now: once is enough, and
    the answer there is counts.
    """
    items = set()
    for source, subject, _ in _subjects(now):
        words = _words(asked_with(now, source, subject))
        tried = {
            o["item_id"] for o in _answers(now, source, subject)
            if o["observation"] == "unusable" and _words(o["evidence"].get("asked_with")) == words
        }
        for w in now.work:
            if (
                w["state"] == "failed" and _words(w["input"].get("asked_with")) == words
                and _reads(now, w["kind"], w["input"]) == (source, subject)
            ):
                tried |= set(w["input"].get("item_ids") or ())
        items |= {
            r.item.id for r in now.results
            if r.status != "not_applicable" and any(source in group for group in r.item.proof)
        } & asked_otherwise(now, source, subject) - tried
    return items


def not_compared(now: Snapshot) -> list[Row]:
    """Every item that counts and evidence that could prove it or speak against it, but that were
    not compared: ``item_id``, ``source``, ``file_id`` and ``why`` in plain words.

    ``tries`` is how often it was tried in vain, and ``row`` the newest work row for it, if any.
    """
    missing = []
    for source, subject, file_id in _subjects(now):
        done = compared(now, source, subject)
        asked = asked_with(now, source, subject)
        unusable = [
            o["item_id"] for o in _answers(now, source, subject)
            if o["observation"] == "unusable" and o["evidence"].get("asked_with") in (None, asked)
        ]
        rows = [
            w for w in now.work
            if w["state"] != "cancelled"
            and still_counts(now, w["kind"], w["input"])
            and _reads(now, w["kind"], w["input"]) == (source, subject)
        ]
        for r in now.results:
            item_id = r.item.id
            if (
                r.status == "not_applicable" or item_id in done
                or not any(source in group for group in r.item.proof)
                or source == "log" and not log_can_tell(now, item_id)
            ):
                continue
            its_rows = [w for w in rows if item_id in (w["input"].get("item_ids") or ())]
            row = its_rows[-1] if its_rows else None
            failed = 0
            for w in reversed(its_rows):
                if w["state"] != "failed":
                    break
                failed += 1
            missing.append({
                "item_id": item_id, "source": source, "file_id": file_id, "row": row,
                "why": _why(row, item_id, source, item_id in unusable),
                "tries": failed + unusable.count(item_id),
            })
    return missing


def tried_in_vain(now: Snapshot) -> set[tuple[str, str, str | None]]:
    """Item, source and file of each look that this check tried and could not make: it failed for
    good, had no warehouse, or gave no usable answer."""
    return {
        (m["item_id"], m["source"], m["file_id"]) for m in not_compared(now)
        if (row := m["row"]) is not None and (
            row["state"] == "failed" or row["error_code"] in NO_WAREHOUSE
            or m["item_id"] in (row["input"].get("failed_items") or {})
            or row["state"] == "done" and m["tries"] > 0)
    }


def by_evidence(missing: list[Row]) -> list[Row]:
    """``not_compared`` for a reader: per piece of evidence and reason, the items."""
    grouped: dict[tuple[str, str, str], list[str]] = {}
    for m in missing:
        grouped.setdefault((m["source"], m["file_id"] or "", m["why"]), []).append(m["item_id"])
    return [
        {"source": source, "file_id": file_id or None, "why": why, "item_ids": sorted(items)}
        for (source, file_id, why), items in sorted(grouped.items())
    ]


def _all_answers(now: Snapshot) -> Iterable[Row]:
    """Every answer of every check, oldest first, with its check and the file it is about."""
    files = {f["file_id"]: f for f in now.files}
    for o in now.observations:
        file = files.get(o["subject"]) or {}
        yield {
            **o, "check": now.cycle["number"], "commit_sha": now.basis.commit_sha,
            "checklist": now.cycle["checklist"], "file_name": file.get("name"),
            "file_kind": file.get("kind"), "file_sha256": file.get("sha256"),
            "file_state": file.get("state"),
        }


def no_longer_counts(now: Snapshot) -> list[tuple[Row, str]]:
    """Each time evidence spoke against an item and no longer does, with what replaced it.

    One for each item and piece of evidence, the last time. If that evidence speaks against the
    item again now, it is not here: the item itself says so. A copy of a file is the same evidence.
    The rows are those of ``record.Snapshot.earlier``, also for the newest check.
    """
    asked: dict[tuple[Any, ...], list[Row]] = {}
    for o in [*now.earlier, *_all_answers(now)]:
        if o["observation"] != "unusable":
            about = o["evidence"].get("user_agent") if o["source"] == "log" else o["subject"]
            asked.setdefault((o["check"], o["item_id"], o["source"], about), []).append(o)
    gone: dict[tuple[Any, ...], tuple[Row, str]] = {}
    still = set()
    counts = {o["observation_id"] for o in counting(now)}
    for (_, item_id, source, about), answers in asked.items():
        last = max(
            (n for n, o in enumerate(answers) if o["observation"] == "contradicts"), default=None
        )
        if last is None:
            continue
        row = answers[last]
        first = row["evidence"].get("from_check")
        if (
            first and source == "repo" and row["commit_sha"] is None
            and row["check"] != now.cycle["number"]
        ):
            continue  # that check ended before it looked up the newest commit
        evidence = (item_id, source, row["file_sha256"] or about)
        why = None if row["observation_id"] in counts else _replaced(
            now, row, answers[last + 1] if last + 1 < len(answers) else None)
        if why is None:
            still.add(evidence)
        else:
            gone[evidence] = {**row, "check": first or row["check"]}, why
    return [gone[evidence] for evidence in gone if evidence not in still]


def _replaced(now: Snapshot, row: Row, later: Row | None) -> str | None:
    """Why this contradiction does not count now, or None while it does. ``later``: the answer
    about the same evidence that came next in the same check."""
    source = row["source"]
    if source in FILE_SOURCE.values() and row["file_state"] != "checked":
        return _removed(now, row)
    if later is not None:
        if source == "log":
            return _LATER_LOGS if later["evidence"].get("row_count") != 0 else _QUIET_LOGS
        before, after = (_words(o["evidence"].get("asked_with")) for o in (row, later))
        return _REWORDED if before and after and before != after else _ANOTHER
    if source == "repo" and row["subject"] != row["commit_sha"]:
        return _OTHER_CODE
    if source == "log" and row["evidence"].get("user_agent") not in (
        None, now.basis.user_agent_product
    ):
        return _OTHER_AGENT
    if row["check"] == now.cycle["number"]:
        return None
    if row["sent_at"]:
        return _WRITTEN
    # Changed and changed back can leave no check of the other type behind, only this date
    confirmed = now.validation["track_confirmed_at"]
    return _OTHER_TYPE if confirmed and confirmed >= row["closed_at"] else _NEXT_CHECK


def _removed(now: Snapshot, row: Row) -> str:
    """Why a removed file does not count. Its name is no proof that it is gone: the same bytes can
    be here under another one (#509)."""
    sha256 = row["file_sha256"]
    if not any(
        f["sha256"] == sha256 and f["kind"] in FILE_SOURCE and f["state"] == "checked"
        for f in now.files
    ):
        return _REMOVED
    # In every check. The copy that a new check makes is a file of its own, removed or not
    removed = {
        o["subject"] for o in [*now.earlier, *_all_answers(now)]
        if o["file_sha256"] == sha256 and o["file_state"] == "removed"
        and o["observation"] == "contradicts"
    }
    return _UPLOADED_AGAIN + (
        f" It spoke against an item and was removed {len(removed)} times."
        if len(removed) > 1 else "")


def log_can_tell(now: Snapshot, item_id: str) -> bool:
    """Whether a query can decide an item. Without a User-Agent: only what is not found by it."""
    check = CHECKS.get(item_id)
    return check is not None and bool(now.validation["user_agent_product"] or not check.tables)


def _why(row: Row | None, item_id: str, source: str, unusable: bool) -> str:
    """It is part of the package, so it does not change with each pause and new try."""
    if row is not None and row["state"] == "failed":
        code = (row["input"].get("failed_items") or {}).get(item_id) or row["error_code"]
        if code in ("timeout", "connection", "http_429") or str(code).startswith("http_5"):
            return _UNREACHABLE
        return _WHY.get(code, _FAILED)
    if row is not None and source == "log":
        # With no warehouse nothing was looked for. The same words as once the tries are used up
        return _WHY[code] if (code := row["error_code"]) in NO_WAREHOUSE else _NO_ROWS
    return _UNUSABLE if unusable else _NOT_YET
