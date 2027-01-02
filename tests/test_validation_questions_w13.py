"""What Databricks asks after a send, as the partner copies it in (#451): the new check that opens
for it, what comes along, and what the package, the screens and the agent say about it."""

from __future__ import annotations

import asyncio
import json
import re
from datetime import timedelta
from typing import Any

import psycopg
import pytest
from psycopg.types.json import Jsonb

from codaf.api.validations import _manifest_view, stage_and_next_step, validation_view
from codaf.validation import compared, package, record
from codaf.validation.agent_state import MAX_STATE_BYTES
from codaf.validation.gateway import PermanentFailure
from codaf.validation.log_checks import CHECKS
from codaf.validation.package import build_manifest
from test_validation_agent_w12 import EVIL, _state
from test_validation_api_w6 import OWNER as API_OWNER
from test_validation_api_w6 import ROOT, _app, _client
from test_validation_handlers_w9 import API, SQL, Case, case, rig  # noqa: F401 - fixtures
from test_validation_order_w9 import PATTERNS, World, _hashed
from test_validation_package_w7 import (
    AGENT,
    BULK_ITEM,
    CODE_ITEM,
    COMMIT,
    OUTBOX,
    OWNER,
    PRIVATE,
    _add_file,
    _looked_at,
    _observe,
    _ready,
    _refused,
    _snap,
)

DOCS, DEMO = "connected.docs", "connected.demo"
FIELD = "questions_copied_by_partner"


async def _send(db: Any, vid: str) -> None:
    now = await _snap(db, vid)
    assert await record.mark_sent(db, now.cycle["cycle_id"], owner=OWNER)


async def _ask(db: Any, vid: str, *asked: tuple[str, str | None]) -> record.Snapshot:
    await record.add_questions(
        db, vid, [{"words": words, "item_id": item} for words, item in asked], owner=OWNER)
    return await _snap(db, vid)


def _asked(now: record.Snapshot) -> list[tuple[Any, ...]]:
    """The one field of the package, also as the page gets it."""
    manifest, _ = build_manifest(now)
    shown = _manifest_view(manifest).questions
    rows = manifest.get(FIELD, [])
    assert [q.model_dump() for q in shown or []] == rows
    return [(q["words"], q["item_id"], q["answer"], q["after_check"]) for q in rows]


async def test_a_question_opens_a_check_with_everything_and_the_package_names_it(
    db_conn: psycopg.AsyncConnection,
) -> None:
    vid = await _ready(db_conn)
    await record.add_claim(db_conn, vid, DOCS, "Older words", owner=OWNER)
    await record.add_claim(db_conn, vid, DOCS, "We have docs", owner=OWNER)
    await _refused("nothing_sent", _ask(db_conn, vid, ("Why?", None)))
    before = await _snap(db_conn, vid)
    assert validation_view(before).last_sent_check is None
    assert FIELD not in build_manifest(before)[0]
    await _send(db_conn, vid)

    now = await _ask(db_conn, vid, ("  How do people sign in?\n", DOCS), ("Which regions?", None))
    assert (now.cycle["number"], now.is_open, now.stops) == (2, True, ["still_checking"])
    assert [(r.item.id, r.status) for r in now.results] == [
        (r.item.id, r.status) for r in before.results]
    assert {w["kind"] for w in now.work} <= {"log_check", "match_evidence", "read_diagram"}
    view = validation_view(now)
    assert view.last_sent_check == 1
    docs = next(i for i in view.items if i.item_id == DOCS)
    said = [(e.words, e.from_check) for e in docs.evidence if e.source == "partner"]
    assert said == [("We have docs", 1)]
    assert sum(o["source"] == "partner" for o in now.observations) == 1  # only what counted
    title = next(r.item.title for r in now.results if r.item.id == DOCS)
    assert [(q.words, q.title, q.answer) for q in view.questions] == [
        ("How do people sign in?", title, None), ("Which regions?", None, None)]

    # An open question is a sentence at the review and no step: the page hides the one it names
    first, second = now.questions
    await _looked_at(db_conn)
    now = await _snap(db_conn, vid)
    stage, step = stage_and_next_step(now)
    assert (stage, step.code, step.question_id, now.can_send) == (
        "review", "review_package", None, True)
    assert "has no answer yet" in step.text and "sign in" not in step.text
    await record.answer_question(
        db_conn, vid, first["question_id"], "With OAuth, at 1:20", owner=OWNER)
    assert "has no answer yet" in stage_and_next_step(await _snap(db_conn, vid))[1].text
    # One more while the check is open is added to it, and the same one twice is one
    now = await _ask(db_conn, vid, ("Which regions?", None), ("And the diagram?", None))
    assert now.cycle["number"] == 2 and len(now.questions) == 3
    await record.remove_question(db_conn, vid, now.questions[2]["question_id"], owner=OWNER)
    await record.answer_question(db_conn, vid, second["question_id"], "All", owner=OWNER)
    now = await _snap(db_conn, vid)
    assert "has no answer yet" not in stage_and_next_step(now)[1].text
    answered = [("How do people sign in?", DOCS, "With OAuth, at 1:20", 1),
                ("Which regions?", None, "All", 1)]
    assert _asked(now) == answered
    # What no sent package answered goes on to the next check, with its answer, whatever opens it
    await record.confirm_track(db_conn, vid, "mcpm", owner=OWNER)
    now = await _snap(db_conn, vid)
    assert now.cycle["number"] == 3 and _asked(now) == answered
    assert validation_view(now).questions[0].title == title  # of the checklist it was asked about
    await record.confirm_track(db_conn, vid, "connected_isv", owner=OWNER)
    await _send(db_conn, vid)
    await _refused("no_open_cycle", record.remove_question(
        db_conn, vid, second["question_id"], owner=OWNER))
    # And what one did answer does not. One after another works too
    now = await _ask(db_conn, vid, ("Which regions?", None))
    assert _asked(now) == [("Which regions?", None, None, now.cycle["number"] - 1)]


async def test_what_cannot_be_a_question_changes_nothing(db_conn: psycopg.AsyncConnection) -> None:
    vid = await _ready(db_conn)
    await _send(db_conn, vid)
    for code, asked in {
        "question_empty": [(" \n", None)], "question_too_long": [("x" * 4001, None)],
        "question_invalid": [("a\x00", None)],
        "item_not_found": [("ok", None), ("Why?", "no.\ud800")],
        "too_many_questions": [(f"{n}?", None) for n in range(21)],
    }.items():
        await _refused(code, _ask(db_conn, vid, *asked))
    await _refused("question_empty", _ask(db_conn, vid))
    assert (await _snap(db_conn, vid)).cycle["number"] == 1  # a refusal opens no check
    now = await _ask(db_conn, vid, *[("x" * 3999 + str(n % 10), DOCS if n > 9 else None)
                                     for n in range(20)])
    assert len(now.questions) == 20
    await _refused("too_many_questions", _ask(db_conn, vid, ("One more?", None)))
    for code, answer in {"reply_empty": " ", "reply_too_long": "x" * 4001}.items():
        await _refused(code, record.answer_question(
            db_conn, vid, now.questions[0]["question_id"], answer, owner=OWNER))
    await _refused("not_found", record.answer_question(db_conn, vid, "gone", "x", owner=OWNER))


async def test_a_new_check_asks_no_model_about_what_did_not_change(
    case: Case, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    """Also with points at one moment, and points of a clip that was withdrawn, which the next
    check has under other ids. A new clip, other words and newer code are asked about."""
    world = World(case, monkeypatch, _hashed)
    await case.open()
    world.points = 4
    gone = await world.upload("demo", "gone")
    await world.settle()
    await world.confirm_points()
    await world.upload("demo", "good")
    await world.settle()
    for n, point in enumerate((await case.now()).points):
        await record.update_point(
            case.db, case.vid, point["point_id"], state="confirmed", detail=f"{n}", owner=OWNER)
    await world.upload("diagram", "box")
    await record.set_source(case.db, case.vid, repo="acme/a", owner=OWNER)
    await record.set_user_agent(case.db, case.vid, "Acme", owner=OWNER)
    await world.settle()
    await record.remove_file(case.db, case.vid, gone, owner=OWNER)
    await record.request_check(case.db, case.vid, owner=OWNER)
    await world.settle()
    before, calls = await world.check(), world.calls
    assert calls > 0 and compared.no_longer_counts(before)
    for _ in range(2):  # and from there once more
        await _send(case.db, case.vid)
        now = await _ask(case.db, case.vid, ("Why?", DOCS))
        # Until the newest commit is known, nothing says that the code is another one now
        assert not any(row["source"] == "repo" and "no longer the code" in why
                       for row, why in compared.no_longer_counts(now))
        await world.settle()
        now = await world.check()
        assert world.calls == calls
        assert [r.status for r in now.results] == [r.status for r in before.results]
        assert compared.could_differ(now) == set()
    # What spoke against an item is still said with the check that found it
    clip = next(f for f in now.files if f["kind"] == "demo")
    await record.remove_file(case.db, case.vid, clip["file_id"], owner=OWNER)
    left = [e for e in build_manifest(await case.now())[0]["earlier_contradictions"]
            if e["name"] == clip["name"]]
    # Its moments got other words after they were compared as the reader wrote them (#567)
    assert {(e["check"], e["why"]) for e in left} == {
        (1, "The file was removed."), (1, compared._REWORDED)}
    # Newer code is read
    monkeypatch.setattr("test_validation_order_w9._commit", lambda source: "e" * 40)
    await record.open_resubmit(case.db, case.vid, owner=OWNER)
    await world.settle()
    await world.check()
    assert world.calls > calls


async def test_an_answer_that_was_old_or_missing_is_asked_for_in_the_new_check(
    case: Case, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    world = World(case, monkeypatch, lambda *_: "supports")
    await case.open("delta_sharing")
    await world.upload("clip", "good")

    async def fail(item: str, what: str) -> None:
        raise PermanentFailure("http_400")

    world.during = fail
    await world.settle()
    await world.confirm_points()
    await world.settle()
    assert world.calls == 1 and compared.not_compared(await case.now())
    world.during = None
    await record.open_resubmit(case.db, case.vid, owner=OWNER)
    await world.settle()
    now, calls = await world.check(), world.calls
    assert compared.not_compared(now) == []
    await record.confirm_expectations(case.db, case.vid, "Other words", owner=OWNER)
    await record.open_resubmit(case.db, case.vid, owner=OWNER)
    await world.settle()
    await world.check()
    assert world.calls == 2 * calls - 1  # each of its items once more: the words are others now


async def test_the_yearly_check_starts_fresh_and_takes_a_question(
    db_conn: psycopg.AsyncConnection,
) -> None:
    vid = await _ready(db_conn)
    await _send(db_conn, vid)
    await db_conn.execute("UPDATE codaf.validations SET next_check_at = NOW()")
    assert await record.open_renewal(db_conn, vid)
    now = await _snap(db_conn, vid)
    assert (now.observations, now.files, now.questions) == ([], [], [])
    now = await _ask(db_conn, vid, ("Why?", DEMO))  # a page that had not heard of it
    assert (now.cycle["number"], now.cycle["origin"]) == (2, "renewal")
    assert stage_and_next_step(now)[1].code == "upload_demo"
    await _add_file(db_conn, vid, "demo9", "demo")
    await _add_file(db_conn, vid, "diagram9", "diagram")
    await db_conn.execute("UPDATE codaf.validation_work SET state = 'done', waiting_for = NULL")
    now = await _snap(db_conn, vid)
    assert "has no answer yet" in stage_and_next_step(now)[1].text
    assert "renewal" not in json.dumps([build_manifest(now)[0], validation_view(now).model_dump()])


async def test_a_question_ends_an_approval_and_an_update_of_the_app_does_not(
    db_conn: psycopg.AsyncConnection,
) -> None:
    vid = await _ready(db_conn)
    # What was approved before this field existed: nothing in the manifest is new without a question
    old = {
        "format", "app_version", "validation_id", "cycle_id", "cycle_number", "origin",
        "partner_name", "product_name", "track", "checklist", "score", "commit_sha",
        "expectations", "points", "left_out_points", "facts", "items", "claims", "files",
        "withdrawn_files", "earlier_contradictions", "not_compared", "pages",
    }
    assert old == set(build_manifest(await _snap(db_conn, vid))[0])
    await _send(db_conn, vid)
    now = await _ask(db_conn, vid, ("Why?", None))
    first = build_manifest(now)[1]
    await record.answer_question(
        db_conn, vid, now.questions[0]["question_id"], "Because", owner=OWNER)
    other, sha256 = build_manifest(await _snap(db_conn, vid))
    assert sha256 != first
    # Nor is an update blamed for a question that came or went, or for a new look at evidence
    approved = build_manifest(now)[0]
    for a, b in ((approved, other), (approved, {k: v for k, v in other.items() if k != FIELD}),
                 ({k: v for k, v in approved.items() if k != FIELD}, other)):
        assert {"field": FIELD, "by_update": False} in package.changes(a, b)
    looked = json.loads(json.dumps(approved).replace(', "from_check": 1', ""))
    assert looked != approved and package.changes(approved, looked) == [
        {"field": "items", "by_update": False}]


async def test_the_agent_knows_a_question_is_open_and_gets_its_text_as_untrusted(
    db_conn: psycopg.AsyncConnection,
) -> None:
    vid = await _ready(db_conn)
    await _send(db_conn, vid)
    assert "copies it in" in (await _state(db_conn))["package"]
    now = await _ask(db_conn, vid, *[(f"{n} {EVIL} " + "x" * 3000, DOCS) for n in range(20)])
    await record.answer_question(
        db_conn, vid, now.questions[0]["question_id"], EVIL, owner=OWNER)
    await _looked_at(db_conn)
    told = await _state(db_conn)
    assert len(json.dumps(told)) <= MAX_STATE_BYTES
    listed = told["questions_copied_from_databricks"]
    assert told["questions_open"] == 19 and listed and not listed[0]["answered"]
    assert all(set(q["pasted_by_the_owner"]) == {"untrusted"} for q in listed)
    assert EVIL not in json.dumps(told["next_step"])
    assert "copied in from Databricks" in told["next_step"]["what"]


async def test_what_was_pasted_reaches_no_reader(
    case: Case, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    """A reader that would get it would also have to ask again (``asked_with``)."""
    world = World(case, monkeypatch, _hashed)
    await case.open("delta_sharing")
    await world.upload("clip", "good")
    await world.settle()
    await _send(case.db, case.vid)
    before = await case.now()
    now = await _ask(case.db, case.vid, (EVIL, PATTERNS))
    (old,), (new,) = before.files, now.files
    assert compared.asked_with(before, "demo", old["file_id"]) == compared.asked_with(
        now, "demo", new["file_id"])
    assert EVIL not in json.dumps([w["input"] for w in now.work])


async def test_a_file_that_spoke_against_an_item_still_does_in_the_new_check(
    db_conn: psycopg.AsyncConnection,
) -> None:
    vid = await _ready(db_conn)
    await _observe(db_conn, vid, DOCS, "document", "doc1", "contradicts")
    await _send(db_conn, vid)
    now = await _ask(db_conn, vid, ("Why?", DOCS))
    manifest, _ = build_manifest(now)
    item = next(i for i in manifest["items"] if i["id"] == DOCS)
    assert "contradicts" in {e["observation"] for e in item["evidence"]}
    assert manifest["earlier_contradictions"] == []


def _is(now: record.Snapshot, item_id: str) -> str:
    return next(r.status for r in now.results if r.item.id == item_id)


async def _row(db: Any, kind: str, state: str, error: str | None = None, waits: Any = None) -> None:
    """The newest row of this kind is now so. A failed one was tried until it gave up."""
    await db.execute(
        "UPDATE codaf.validation_work SET state = %s, error_code = %s, waiting_for = %s,"
        " due_at = CASE WHEN %s = 'time' THEN NOW() + INTERVAL '1 hour' END WHERE work_id ="
        " (SELECT work_id FROM codaf.validation_work WHERE kind = %s"
        " ORDER BY created_at DESC, work_id LIMIT 1)", (state, error, waits, waits, kind))


async def test_the_wait_of_a_new_check_says_why_it_compares_again(
    db_conn: psycopg.AsyncConnection,
) -> None:
    """A question opens a check after a send, and the partner waits before anything else (#464).
    The step says why: what it owes is compared again (``compared.unfinished``), and until then
    nothing can be approved. The yearly date in that open check owes the same, so the same words
    hold there, and they do not say that a new check began. What a press on Check compares after
    that is said as in the first check."""
    again = re.compile(
        r"Your evidence is being compared with the checklist again before you can approve the"
        r" package\. 0 of \d+ items done\.")
    vid = await _ready(db_conn)
    await _send(db_conn, vid)
    now = await _ask(db_conn, vid, ("How do people sign in?", DOCS))
    assert compared.unfinished(now)
    step = stage_and_next_step(now)[1]
    assert (step.code, step.who) == ("wait_for_checks", "app")
    assert again.fullmatch(step.text), step.text
    await _looked_at(db_conn)
    await db_conn.execute("UPDATE codaf.validations SET next_check_at = NOW()")
    assert await record.open_renewal(db_conn, vid) is None  # the open check is the yearly one
    now = await _snap(db_conn, vid)
    assert now.cycle["number"] == 2 and compared.unfinished(now)
    assert again.fullmatch(stage_and_next_step(now)[1].text)

    await _looked_at(db_conn)
    assert await record.request_check(db_conn, vid, owner=OWNER)
    await db_conn.execute(  # this fake demo was never read
        "UPDATE codaf.validation_work SET state = 'done' WHERE kind = 'read_demo'")
    now = await _snap(db_conn, vid)
    assert not compared.unfinished(now)
    step = stage_and_next_step(now)[1]
    assert step.code == "wait_for_checks"
    assert step.text.startswith("Your evidence is being compared with the checklist. ")


@pytest.mark.parametrize("source", ["log", "repo"])
async def test_what_the_logs_or_the_code_said_stands_until_they_are_looked_at_again(
    db_conn: psycopg.AsyncConnection, source: str
) -> None:
    """Nothing can be approved before the new look. One that cannot be made holds up nothing, after
    it failed once."""
    vid = await _ready(db_conn)
    await record.set_fact(db_conn, vid, "writes_data", True, owner=OWNER)
    kind, item = ("log_check", BULK_ITEM) if source == "log" else ("repo_review", CODE_ITEM)
    if source == "repo":
        await record.set_source(db_conn, vid, repo="acme/a", commit_sha=COMMIT, owner=OWNER)
    await _observe(db_conn, vid, item, source, COMMIT if source == "repo" else "1/2",
                   "contradicts", user_agent=AGENT)
    await record.open_resubmit(db_conn, vid, owner=OWNER)
    now = await _snap(db_conn, vid)
    assert (now.stops, _is(now, item)) == (["still_checking"], "conflict")
    manifest, sha256 = build_manifest(now)
    assert manifest["earlier_contradictions"] == []
    assert manifest["commit_sha"] == (COMMIT if source == "repo" else None)
    assert stage_and_next_step(now)[1].code == "wait_for_checks"
    await _row(db_conn, kind, "waiting", "http_503", "time")
    now = await _snap(db_conn, vid)
    assert "still_checking" in now.stops
    assert stage_and_next_step(now)[1].code == "wait_for_checks"
    await _row(db_conn, kind, "waiting", None, "owner")
    assert "sign-in" in stage_and_next_step(await _snap(db_conn, vid))[1].text

    # The new look finds it fixed
    if source == "repo":
        await db_conn.execute("UPDATE codaf.validation_cycles SET commit_sha = %s"
                              " WHERE number = 2", ("e" * 40,))
    await _observe(db_conn, vid, item, source, "e" * 40, "not_found", user_agent=AGENT)
    now = await _snap(db_conn, vid)
    assert now.stops == ["still_checking"]
    error = await _refused("cannot_send", package.approve(
        db_conn, vid, build_manifest(now)[1], owner=OWNER))
    assert isinstance(error, package.CannotSend) and error.stops == ["still_checking"]
    assert stage_and_next_step(now)[1].code == "wait_for_checks"
    await _looked_at(db_conn)
    now = await _snap(db_conn, vid)
    assert now.can_send
    await package.approve(db_conn, vid, build_manifest(now)[1], owner=OWNER)
    # It holds the partner up once: another look later does not
    await record.request_check(db_conn, vid, owner=OWNER)
    await _looked_at(db_conn)
    await _row(db_conn, kind, "ready")
    assert (await _snap(db_conn, vid)).can_send


async def test_a_look_that_cannot_be_made_locks_nobody_out(
    db_conn: psycopg.AsyncConnection,
) -> None:
    vid = await _ready(db_conn)
    await record.set_fact(db_conn, vid, "writes_data", True, owner=OWNER)
    await record.open_resubmit(db_conn, vid, owner=OWNER)
    await _looked_at(db_conn)
    for state, error, waits, held in (
        ("ready", None, None, True), ("waiting", "http_503", "time", True),
        ("waiting", "no_running_warehouse", "time", False),
        ("ready", "no_running_warehouse", None, False),
        ("waiting", None, "time", False), ("failed", "no_running_warehouse", None, False),
        ("failed", "needs_grant", None, False),
    ):
        await _row(db_conn, "log_check", state, error, waits)
        now = await _snap(db_conn, vid)
        assert ("still_checking" in now.stops, now.can_send) == (held, not held), (state, error)
    # What was found before stays, and says so; what was not looked at again is listed
    manifest, _ = build_manifest(now)
    assert all(e["from_check"] == 1 for i in manifest["items"] for e in i["evidence"])
    assert any(n["source"] == "log" for n in manifest["not_compared"])
    pages = package.pages_of(manifest)
    assert pages and all("nothing was compared again" in page for page in pages.values())
    # Nor does a contradiction from before that could not be looked at again: the package has it
    await _observe(db_conn, vid, BULK_ITEM, "log", "1/2", "contradicts", user_agent=AGENT,
                   from_check=1)
    now = await _snap(db_conn, vid)
    assert (now.can_send, _is(now, BULK_ITEM)) == (True, "conflict")


async def _dates(db: Any) -> Any:
    cur = await db.execute("SELECT valid_until, next_check_at FROM codaf.validations")
    return await cur.fetchone()


async def test_a_check_with_brought_along_answers_never_counts_as_the_yearly_one(
    db_conn: psycopg.AsyncConnection,
) -> None:
    vid = await _ready(db_conn)
    await db_conn.execute("UPDATE codaf.validation_observations SET observed_at = NOW() - "
                          "INTERVAL '9 days'")
    await _send(db_conn, vid)
    dates = await _dates(db_conn)
    await _ask(db_conn, vid, ("Why?", DOCS))
    await _send(db_conn, vid)
    assert await _dates(db_conn) == dates

    # It comes due while such a check is open: the same check becomes the full one
    await _ask(db_conn, vid, ("And how?", DOCS))
    await record.add_claim(db_conn, vid, DOCS, "Like this", owner=OWNER)
    await _looked_at(db_conn)
    before = await _snap(db_conn, vid)
    assert before.brought_along
    await db_conn.execute("UPDATE codaf.validations SET next_check_at = NOW()")
    assert await record.open_renewal(db_conn, vid) is None
    now = await _snap(db_conn, vid)
    assert now.cycle["cycle_id"] == before.cycle["cycle_id"]
    assert [q["words"] for q in now.questions] == ["And how?"] and now.files == before.files
    assert [(r.item.id, r.status) for r in now.results] == [
        (r.item.id, r.status) for r in before.results]  # until each is asked again
    assert {w["kind"] for w in now.work if w["state"] == "ready"} == {
        "log_check", "read_diagram", "match_evidence"}
    said = json.dumps(validation_view(now).model_dump())
    assert "time_to_check_again" in said and "renewal" not in said and "lapsed" not in said
    # Once each has its own answer, it is the full check, and only then does the date move
    await db_conn.execute(
        "INSERT INTO codaf.validation_observations (observation_key, cycle_id, team_id,"
        " launched_by, item_id, source, subject, observation, work_id, evidence)"
        " SELECT 'own:' || observation_key, cycle_id, team_id, launched_by, item_id, source,"
        " subject, observation, work_id, evidence - 'from_check' - 'ask_again'"
        " FROM codaf.validation_observations WHERE cycle_id = %s AND source <> 'partner'",
        (now.cycle["cycle_id"],))
    assert not (await _snap(db_conn, vid)).brought_along
    await _send(db_conn, vid)
    assert (await _dates(db_conn))[0] > dates[0]


async def test_the_dates_count_from_the_oldest_look_if_no_full_check_was_sent(
    db_conn: psycopg.AsyncConnection,
) -> None:
    vid = await _ready(db_conn)
    await db_conn.execute("UPDATE codaf.validation_observations SET observed_at = NOW() - "
                          "INTERVAL '9 days'")
    await record.open_resubmit(db_conn, vid, owner=OWNER)
    await _send(db_conn, vid)
    now = await _snap(db_conn, vid)
    late = now.cycle["sent_at"] - (now.validation["valid_until"] - timedelta(days=365))
    assert timedelta(days=8) < late < timedelta(days=11)
    assert now.validation["next_check_at"] is not None


async def test_check_everything_again_and_a_newer_reader_ask_what_they_say(
    case: Case, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    world = World(case, monkeypatch, lambda item, _: (
        "not_found" if item == PATTERNS else "supports"))
    await case.open("delta_sharing")
    await world.upload("demo", "good")
    await world.settle()
    await world.confirm_points()
    await world.settle()
    await record.add_claim(case.db, case.vid, PATTERNS, "We do", owner=OWNER)
    first = world.calls
    # A newer reader is asked only about what is not settled: here one item
    monkeypatch.setattr(compared, "READER_VERSION", 99)
    await record.open_resubmit(case.db, case.vid, owner=OWNER)
    await world.settle()
    assert world.calls == first + 1
    await record.open_resubmit(case.db, case.vid, everything=True, owner=OWNER)
    now = await case.now()
    assert {o["evidence"].get("ask_again") for o in now.observations
            if o["source"] in ("demo", "log")} == {True}
    assert not now.can_send and "still_checking" in now.stops
    await world.settle()
    now = await case.now()
    assert world.calls == first + 1 + first and now.brought_along == []


async def test_the_runner_asks_everything_again_when_the_yearly_date_comes(
    case: Case, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    world = World(case, monkeypatch, _hashed)
    await case.open("delta_sharing")
    await world.upload("clip", "good")
    await world.settle()
    first = world.calls
    await record.open_resubmit(case.db, case.vid, owner=OWNER)
    await world.settle()
    assert world.calls == first and (await case.now()).brought_along
    await case.sql("UPDATE codaf.validations SET next_check_at = NOW()")
    case.rig.runners[0].kick("a date came")  # once: the runner finds the new work by itself
    async with asyncio.timeout(20):
        while world.calls < 2 * first:
            await asyncio.sleep(0.01)
    await world.settle()
    await world.check()
    assert world.calls == 2 * first and not (await case.now()).brought_along


async def test_an_approval_before_the_new_look_is_refused_with_what_to_wait_for(
    db_conn: psycopg.AsyncConnection,
) -> None:
    vid = await _ready(db_conn)
    await db_conn.execute("UPDATE codaf.validations SET launched_by = %s", (API_OWNER,))
    await record.open_resubmit(db_conn, vid, owner=API_OWNER)
    async with _client(_app(db_conn)) as client:
        named = (await client.get(f"{ROOT}/{vid}/package")).json()["manifest_sha256"]
        reply = await client.post(
            f"{ROOT}/{vid}/package/approve", json={"manifest_sha256": named})
        said = reply.json()["detail"]
        assert (reply.status_code, said["stops"]) == (409, ["still_checking"])
        assert "still being looked at" in said["message"] and "ends by itself" in said["message"]


@pytest.mark.parametrize(("source", "state", "error", "waits"), [
    ("log", "waiting", "no_running_warehouse", "time"),
    ("log", "failed", "no_running_warehouse", None),
    ("log", "failed", "needs_grant", None), ("repo", "failed", "http_404", None),
    ("repo", "failed", "needs_grant", None),
])
async def test_checking_everything_again_clears_nothing_if_the_new_look_cannot_be_made(
    db_conn: psycopg.AsyncConnection, source: str, state: str, error: str, waits: str | None
) -> None:
    vid = await _ready(db_conn)
    await record.set_fact(db_conn, vid, "writes_data", True, owner=OWNER)
    kind, item = ("log_check", BULK_ITEM) if source == "log" else ("repo_review", CODE_ITEM)
    if source == "repo":
        await record.set_source(db_conn, vid, repo="acme/a", commit_sha=COMMIT, owner=OWNER)
    await _observe(db_conn, vid, item, source, COMMIT if source == "repo" else "1/2",
                   "contradicts", user_agent=AGENT,
                   asked_with=compared.asked_with(await _snap(db_conn, vid), source, COMMIT))
    await record.open_resubmit(db_conn, vid, everything=True, owner=OWNER)
    await _row(db_conn, kind, state, error, waits)
    now = await _snap(db_conn, vid)
    assert _is(now, item) == "conflict"
    # And it is owed a new look, also if the commit turns out to be the same
    (row,) = [w for w in now.work if w["kind"] == kind]
    if source == "repo":
        await db_conn.execute("UPDATE codaf.validation_cycles SET commit_sha = %s"
                              " WHERE number = 2", (COMMIT,))
        now = await _snap(db_conn, vid)
    assert item in compared.owed(now, kind, {**row["input"], "commit_sha": COMMIT}
                                 if source == "repo" else row["input"], row["work_id"])


@pytest.mark.parametrize("answer", ["no rows", "no warehouse"])
async def test_a_search_that_found_no_rows_replaces_what_the_logs_said_before(
    case: Case, answer: str  # noqa: F811
) -> None:
    """A real search over the whole window does; one that could not run replaces nothing. It goes on
    looking all the same, because logs come late."""
    await case.open()
    await case.sql("UPDATE codaf.validations SET user_agent_product = 'Acme_Sync'")
    for item, said in ((SQL, "contradicts"), (API, "supports")):
        await _observe(case.db, case.vid, item, "log", "1/2", said, user_agent="Acme_Sync")
    await record.open_resubmit(case.db, case.vid, owner=OWNER)
    if answer == "no warehouse":
        case.fake.sql.warehouses = [{"id": "w1", "state": "STOPPED"}]
    for _ in range(2):  # the second look, an hour later, adds nothing
        await case.run()
        await case.rig.make_due()
    now = await case.now()
    logs = {o["item_id"]: o["observation"] for o in compared.counting(now) if o["source"] == "log"}
    earlier = [(e["check"], e["why"], [i["id"] for i in e["items"]])
               for e in build_manifest(now)[0]["earlier_contradictions"]]
    if answer == "no warehouse":
        assert (logs[SQL], logs[API], earlier) == ("contradicts", "supports", [])
        return
    assert (logs[SQL], logs[API]) == ("not_found", "not_found")
    assert earlier == [(1, "The logs were searched again and had no rows.", [SQL])]
    assert "still_checking" not in now.stops
    assert {w["state"] for w in now.work if w["kind"] == "log_check"} == {"waiting"}
    assert len([o for o in now.observations if o["item_id"] == SQL]) == 2
    assert SQL in {m["item_id"] for m in compared.not_compared(now)}  # nothing was found so far
    # The same row still finds rows that come late, and the next check brings all of it along
    case.fake.sql.answers = {CHECKS[SQL].sql: [3, 3, 0]}
    await case.run()
    assert len((await case.now()).work) == len(now.work)
    await record.open_resubmit(case.db, case.vid, owner=OWNER)
    logs = {o["item_id"]: o["observation"] for o in compared.counting(await case.now())}
    assert (logs[SQL], logs[API]) == ("supports", "not_found")


@pytest.mark.parametrize("logs", ["done", "waiting", "failed"])
async def test_the_yearly_check_waits_for_a_new_look_at_the_same_code(
    db_conn: psycopg.AsyncConnection, logs: str
) -> None:
    """And at the logs, also if no warehouse was there to search them. What they are known to say
    against a must-have stands, whatever comes of the new look."""
    vid = await _ready(db_conn)
    await record.set_fact(db_conn, vid, "writes_data", True, owner=OWNER)
    await record.set_source(db_conn, vid, repo="acme/a", commit_sha=COMMIT, owner=OWNER)
    await _observe(db_conn, vid, CODE_ITEM, "repo", COMMIT)
    await _observe(db_conn, vid, BULK_ITEM, "log", "1/2", "contradicts", user_agent=AGENT)
    await record.open_resubmit(db_conn, vid, owner=OWNER)
    await db_conn.execute("UPDATE codaf.validation_cycles SET commit_sha = %s WHERE number = 2",
                          (COMMIT,))
    await db_conn.execute("UPDATE codaf.validation_work SET input = input || %s"
                          " WHERE kind = 'repo_review'", (Jsonb({"commit_sha": COMMIT}),))
    await _looked_at(db_conn)
    error = None if logs == "done" else "no_running_warehouse"
    await _row(db_conn, "log_check", logs, error, "time" if logs == "waiting" else None)
    before = await _snap(db_conn, vid)
    assert (before.stops, _is(before, BULK_ITEM)) == ([], "conflict")
    await db_conn.execute("UPDATE codaf.validations SET next_check_at = NOW()")
    await record.open_renewal(db_conn, vid)
    now = await _snap(db_conn, vid)
    assert {w["kind"] for w in compared.unfinished(now)} == {"log_check", "repo_review"}
    assert now.stops == ["still_checking"]
    # The code is asked about again although it is the same commit
    (review,) = [w for w in now.work if w["kind"] == "repo_review" and w["state"] == "ready"]
    assert CODE_ITEM in compared.owed(now, "repo_review", review["input"], review["work_id"])
    await _looked_at(db_conn)
    await _row(db_conn, "log_check", "failed", "no_running_warehouse")
    now = await _snap(db_conn, vid)
    assert (now.stops, _is(now, BULK_ITEM)) == ([], "conflict")


async def test_a_type_changed_there_and_back_clears_nothing(
    db_conn: psycopg.AsyncConnection,
) -> None:
    """Also when the type changed back before the other one had found anything."""
    vid = await _ready(db_conn)
    await _observe(db_conn, vid, CODE_ITEM, "document", "doc1", "contradicts")
    await _observe(db_conn, vid, "connected.uc.namespace", "log", "1/2", user_agent=AGENT)
    before = await _snap(db_conn, vid)
    for observed in (False, True):
        await record.confirm_track(db_conn, vid, "mcpm", owner=OWNER)
        other = await _snap(db_conn, vid)
        assert not other.observations
        if observed:
            await _observe(db_conn, vid, "mcpm.demo", "demo", other.files[0]["file_id"])
        await record.confirm_track(db_conn, vid, "connected_isv", owner=OWNER)
        now = await _snap(db_conn, vid)
        assert [(r.item.id, r.status) for r in now.results] == [
            (r.item.id, r.status) for r in before.results]
        assert _is(now, CODE_ITEM) == "failed"
    assert {o["evidence"]["from_check"] for o in now.observations} == {1}


async def test_a_moment_changed_under_another_type_is_compared_after_going_back(
    case: Case, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    world = World(case, monkeypatch, _hashed)
    await case.open("delta_sharing")
    await world.upload("demo", "good")
    await world.settle()
    await world.confirm_points()
    await world.settle()
    await record.confirm_track(case.db, case.vid, "built_on", owner=OWNER)
    (point,) = (await case.now()).points
    await record.update_point(
        case.db, case.vid, point["point_id"], state="confirmed", detail="new", owner=OWNER)
    await world.settle()
    await record.confirm_track(case.db, case.vid, "delta_sharing", owner=OWNER)
    calls = world.calls
    await world.settle()
    await world.check()
    assert world.calls > calls


async def test_the_page_says_why_an_approval_ended_when_a_question_was_added(
    db_conn: psycopg.AsyncConnection,
) -> None:
    vid = await _ready(db_conn)
    await _send(db_conn, vid)
    await _ask(db_conn, vid, ("Why?", DOCS))
    await _looked_at(db_conn)
    await db_conn.execute("UPDATE codaf.validations SET launched_by = %s", (API_OWNER,))
    async with _client(_app(db_conn)) as client:
        async def shown() -> Any:
            return (await client.get(f"{ROOT}/{vid}/package")).json()

        named = {"manifest_sha256": (await shown())["manifest_sha256"]}
        approved = (await client.post(f"{ROOT}/{vid}/package/approve", json=named)).json()
        assert (approved["state"], approved["approval_ended"]) == ("approved", None)
        await client.post(f"{ROOT}/{vid}/questions", json={"questions": [{"words": "And how?"}]})
        ended = (await shown())["approval_ended"]
        assert (ended["outbox_changed"], ended["changes"]) == (
            False, [{"field": FIELD, "by_update": False, "hides_secret": False}])
        # Both reasons at once: a send had failed, and then another outbox was chosen
        await db_conn.execute("UPDATE codaf.validation_packages SET outbox_path ="
                              " '/Volumes/main/pf/older/x.zip' WHERE state = 'approved'")
        ended = (await shown())["approval_ended"]
        assert (ended["outbox_changed"], ended["changes"]) == (
            True, [{"field": FIELD, "by_update": False, "hides_secret": False}])


async def test_going_back_to_a_type_with_a_newer_checklist_asks_all_of_it_again(
    db_conn: psycopg.AsyncConnection,
) -> None:
    """What was found stands until then. An item that the newer checklist has not is listed."""
    await db_conn.execute("UPDATE codaf.validation_settings SET private_volume = %s,"
                          " outbox_volume = %s", (PRIVATE, OUTBOX))
    vid = await record.create_validation(
        db_conn, partner_name="Acme", product_name="Server", launched_by=OWNER)
    await record.confirm_track(db_conn, vid, "mcpm", owner=OWNER)
    await db_conn.execute("UPDATE codaf.validation_cycles SET checklist = 'mcpm@1'")
    await _add_file(db_conn, vid, "demo1", "demo")
    for item in ("mcpm.demo", "mcpm.gone"):
        await _observe(db_conn, vid, item, "demo", "demo1", "contradicts")
    await record.confirm_track(db_conn, vid, "built_on", owner=OWNER)
    await record.confirm_track(db_conn, vid, "mcpm", owner=OWNER)
    now = await _snap(db_conn, vid)
    assert now.cycle["checklist"] == "mcpm@2"
    assert [(o["item_id"], o["evidence"]["ask_again"]) for o in now.observations] == [
        ("mcpm.demo", True)]
    assert next(r.status for r in now.results if r.item.id == "mcpm.demo") == "failed"
    left = build_manifest(now)[0]["earlier_contradictions"]
    assert [i["id"] for e in left for i in e["items"]] == ["mcpm.gone"]


@pytest.mark.parametrize("how", ["everything again", "the yearly date"])
async def test_a_full_new_look_moves_the_date_whatever_no_longer_applies(
    case: Case, monkeypatch: pytest.MonkeyPatch, how: str  # noqa: F811
) -> None:
    """A no after the item had an answer: that answer is never asked again, and holds no date."""
    world = World(case, monkeypatch, lambda *_: "supports")
    await case.open("delta_sharing")
    await world.upload("demo", "good")
    await world.settle()
    await world.confirm_points()
    await world.settle()
    await world.answer(False)
    await _send(case.db, case.vid)
    await case.sql("UPDATE codaf.validation_observations SET observed_at = NOW()"
                   " - INTERVAL '300 days'")
    await case.sql("UPDATE codaf.validations SET valid_until = NOW() + INTERVAL '40 days',"
                   " next_check_at = NOW() + INTERVAL '10 days'")
    await record.open_resubmit(
        case.db, case.vid, everything=how == "everything again", owner=OWNER)
    if how == "the yearly date":
        await world.settle()
        assert (await case.now()).never_looked_at  # by a check that asked nothing again
        await case.sql("UPDATE codaf.validations SET next_check_at = NOW()")
        await record.open_renewal(case.db, case.vid)
    assert (await case.now()).never_looked_at  # not tried yet
    await world.settle()
    now = await case.now()
    assert any(o["evidence"].get("from_check") for o in compared.counting(now))
    assert now.brought_along == []
    await _send(case.db, case.vid)
    assert await case.sql("SELECT valid_until > NOW() + INTERVAL '364 days', next_check_at >"
                          " NOW() + INTERVAL '330 days' FROM codaf.validations") == [(True, True)]


async def test_a_yearly_look_that_cannot_be_made_opens_no_second_check(
    case: Case, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    """No warehouse for the logs, and a model that gives no usable answer for one item. What was
    known stands and is said to be from before, and the next date is in a year all the same."""
    world = World(case, monkeypatch, lambda *_: "supports")
    await case.open("delta_sharing")
    await world.upload("demo", "good")
    await world.settle()
    await world.confirm_points()
    await world.settle()

    async def no_warehouse(*_: Any, **__: Any) -> Any:
        raise PermanentFailure("no_running_warehouse")

    monkeypatch.setattr("codaf.validation.log_checks.run_log_check", no_warehouse)
    await record.open_resubmit(case.db, case.vid, owner=OWNER)
    await world.settle()
    world.says = lambda item, _: "unusable" if item == PATTERNS else "supports"
    await case.sql("UPDATE codaf.validation_observations SET observed_at = NOW()"
                   " - INTERVAL '300 days'")
    await case.sql("UPDATE codaf.validations SET next_check_at = NOW(),"
                   " valid_until = NOW() + INTERVAL '30 days'")
    await record.open_renewal(case.db, case.vid)
    await world.settle()
    now = await case.now()
    left = {(o["item_id"], o["source"]) for o in now.brought_along}
    assert (PATTERNS, "demo") in left and {source for _, source in left} == {"demo", "log"}
    assert now.never_looked_at == []
    manifest, _ = build_manifest(now)
    assert {n["source"] for n in manifest["not_compared"]} == {"demo", "log"}
    assert any("from_check" in e for i in manifest["items"] for e in i["evidence"])
    await _send(case.db, case.vid)
    case.rig.runners[0].kick("the dates")
    await world.settle()
    assert (await case.now()).cycle["number"] == 2  # and no other check opened
    assert await case.sql("SELECT next_check_at > NOW() + INTERVAL '330 days'"
                          " FROM codaf.validations") == [(True,)]


async def test_the_partners_word_that_they_told_databricks_is_about_one_package(
    db_conn: psycopg.AsyncConnection,
) -> None:
    """#511: only the last one that was sent, the first time counts, and it can be taken back."""
    vid = await _ready(db_conn)
    for check in (1, 2):
        await _refused("not_the_last_sent", record.set_told(db_conn, vid, check, True, owner=OWNER))
    await _send(db_conn, vid)
    await _refused("not_found", record.set_told(db_conn, vid, 1, True, owner="somebody"))

    async def told(check: int, word: bool) -> Any:
        await record.set_told(db_conn, vid, check, word, owner=OWNER)
        now = await _snap(db_conn, vid)
        assert (stage_and_next_step(now)[1].who == "databricks") is word
        return validation_view(now).told_databricks_at

    first = await told(1, True)
    assert first and await told(1, True) == first
    assert await told(1, False) is None
    await told(1, True)
    # A page that did not hear of the new check says nothing about it, open or sent
    await _ask(db_conn, vid, ("Why?", DOCS))
    for _ in ("open", "sent"):
        await _refused("not_the_last_sent", record.set_told(db_conn, vid, 1, False, owner=OWNER))
        await _send(db_conn, vid) if (await _snap(db_conn, vid)).is_open else None
        assert validation_view(await _snap(db_conn, vid)).told_databricks_at is None
    assert await told(2, True)
