"""What Databricks asks after a send, as the partner copies it in (#451): the new check that opens
for it, what comes along, and what the package, the screens and the agent say about it."""

from __future__ import annotations

import json
from typing import Any

import psycopg
import pytest

from codaf.api.validations import _manifest_view, stage_and_next_step, validation_view
from codaf.validation import compared, record
from codaf.validation.agent_state import MAX_STATE_BYTES
from codaf.validation.gateway import PermanentFailure
from codaf.validation.package import build_manifest
from test_validation_agent_w12 import EVIL, _state
from test_validation_handlers_w9 import Case, case, rig  # noqa: F401 - fixtures
from test_validation_order_w9 import PATTERNS, World, _hashed
from test_validation_package_w7 import OWNER, _add_file, _observe, _ready, _refused, _snap

DOCS, DEMO = "connected.docs", "connected.demo"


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
    rows = manifest.get("questions_copied_by_partner", [])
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
    assert "questions_copied_by_partner" not in build_manifest(before)[0]
    await _send(db_conn, vid)

    now = await _ask(db_conn, vid, ("  How do people sign in?\n", DOCS), ("Which regions?", None))
    assert (now.cycle["number"], now.is_open, now.can_send) == (2, True, True)
    # Only the logs were not brought along: they are searched again
    of_logs = {r.item.id for r in before.results if any("log" in g for g in r.item.proof)}
    assert {r.item.id for old, r in zip(before.results, now.results, strict=True)
            if old.status != r.status} <= of_logs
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

    first, second = now.questions
    stage, step = stage_and_next_step(now)
    assert (stage, step.code, step.item_id, step.question_id) == (
        "prove", "answer_databricks", DOCS, first["question_id"])
    assert title in step.text and "sign in" not in step.text
    await record.answer_question(
        db_conn, vid, first["question_id"], "With OAuth, at 1:20", owner=OWNER)
    _, step = stage_and_next_step(await _snap(db_conn, vid))
    assert (step.item_id, step.question_id) == (None, second["question_id"])
    assert step.text == "Answer the question you copied in from Databricks."
    # One more while the check is open is added to it, and the same one twice is one
    now = await _ask(db_conn, vid, ("Which regions?", None), ("And the diagram?", None))
    assert now.cycle["number"] == 2 and len(now.questions) == 3
    await record.remove_question(db_conn, vid, now.questions[2]["question_id"], owner=OWNER)
    await record.answer_question(db_conn, vid, second["question_id"], "All", owner=OWNER)
    now = await _snap(db_conn, vid)
    assert stage_and_next_step(now)[1].code != "answer_databricks"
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
    assert left and all((e["check"], e["why"]) == (1, "The file was removed.") for e in left)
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
    assert stage_and_next_step(now)[1].code == "answer_databricks"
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
    assert build_manifest(await _snap(db_conn, vid))[1] != first


async def test_the_agent_knows_a_question_is_open_and_gets_its_text_as_untrusted(
    db_conn: psycopg.AsyncConnection,
) -> None:
    vid = await _ready(db_conn)
    await _send(db_conn, vid)
    assert "copies it in" in (await _state(db_conn))["package"]
    now = await _ask(db_conn, vid, *[(f"{n} {EVIL} " + "x" * 3000, DOCS) for n in range(20)])
    await record.answer_question(
        db_conn, vid, now.questions[0]["question_id"], EVIL, owner=OWNER)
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
