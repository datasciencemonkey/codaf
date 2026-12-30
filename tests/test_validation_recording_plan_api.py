"""The route of the demo script (#568): only from answers that the partner gave, the full checklist
when it cannot be trusted, and one sentence about what changed."""

from __future__ import annotations

import json
import logging
import re
from dataclasses import replace
from datetime import UTC, date, datetime
from typing import Any

import psycopg
import pytest

from codaf.api import validation_recording_plan
from codaf.validation import record, recording_plan, stored_plan
from codaf.validation.checklist import CHECKLIST_DIR, load_ref
from codaf.validation.interview_words import LIST_WORDS
from codaf.validation.recording_plan import Plan, build
from codaf.validation.stored_plan import what_changed
from test_unseen_list import DOES, TRACKS
from test_validation_api_w6 import NOT_FOUND, OTHER, OWNER, ROOT, _ok, _refused
from test_validation_interview_api import TOKEN, Page, page  # noqa: F401 - page is a fixture

Conn = psycopg.AsyncConnection
PLAN = "/{}/recording-plan"
NOTHING_YET = {"plan": None, "full_checklist": False, "changed": None}
EVERYTHING = {"plan": None, "full_checklist": True, "changed": None}
SAME = "What to film stays the same."


async def _plan(page: Page) -> Any:  # noqa: F811
    return await _ok(page.client, "GET", PLAN.format(page.vid))


async def _answer(page: Page, fact: str, value: bool) -> None:  # noqa: F811
    await _ok(page.client, "PUT", f"/{page.vid}/facts/{fact}", {
        "value": value, "reason": None if value else f"PRIVATE {TOKEN}"})


def _filmed(view: Any) -> set[str]:
    return {line["item_id"] for part in view["plan"]["parts"] for line in part["lines"]}


async def _older(db: Conn, track: str, facts: dict[str, bool]) -> str:
    """As a validation is that was there before the interview: answers, and no card or number."""
    vid = await record.create_validation(
        db, partner_name="Acme", product_name="Older", launched_by=OWNER)
    await record.confirm_track(db, vid, track, owner=OWNER)
    await record.confirm_expectations(db, vid, "It copies tables.", owner=OWNER)
    for fact, value in facts.items():
        await record.set_fact(db, vid, fact, value, None if value else "No", owner=OWNER)
    await db.execute("DELETE FROM codaf.validation_interviews")
    return vid


# --- Which answers it is made from --------------------------------------------------------------


@pytest.mark.parametrize("track", TRACKS)
async def test_only_accepted_answers_make_a_script(
    page: Page, db_conn: Conn, track: str  # noqa: F811
) -> None:
    assert await _plan(page) == NOTHING_YET
    await page.filled(track)
    assert await _plan(page) == NOTHING_YET  # it is only a draft
    await page.press()
    view = await _plan(page)
    plan = view["plan"]
    # It says "new" about no plan: there was none before
    assert (view["full_checklist"], view["changed"], plan["number"]) == (False, None, 1)
    assert plan["made_on"] == datetime.now(UTC).date().isoformat()
    assert plan["whole"]["item_id"].endswith(".demo")
    assert plan["parts"] and plan["seconds"] == sum(p["seconds"] for p in plan["parts"]) <= 900
    assert (plan["not_clear"], plan["more_open"], plan["more_must"]) == ([], 0, 0)
    now = await record.get_validation(db_conn, page.vid, owner=OWNER)
    assert now.checklist is not None
    must = {i.id for i in now.checklist.items if i.must_pass and "demo" in {
        s for group in i.proof for s in group} and set(i.applies_when) <= DOES[track]}
    assert must <= _filmed(view) | {plan["whole"]["item_id"]}
    # A newer draft changes nothing before its own press
    if track == "connected_isv":
        await page.save(choices={"uses_genie": "yes"})
        assert await _plan(page) == view


@pytest.mark.parametrize("track", TRACKS)
async def test_a_validation_from_before_the_interview_has_one_too(
    page: Page, db_conn: Conn, track: str  # noqa: F811
) -> None:
    page.vid = await _older(db_conn, track, dict.fromkeys(DOES[track], True))
    await db_conn.execute("UPDATE codaf.validations SET track_confirmed_at = '2026-03-01 12:00Z'"
                          " WHERE track IS NOT NULL")
    await db_conn.execute(
        "UPDATE codaf.validation_facts SET answered_at = '2026-03-02 23:30-05'"
        " WHERE fact_id = (SELECT MIN(fact_id) FROM codaf.validation_facts)")
    await db_conn.execute(
        "UPDATE codaf.validation_facts SET answered_at = '2026-02-01'"
        " WHERE answered_at > '2026-04-01'")
    view = await _plan(page)
    # Nobody counted it, so it has no number. It has the day (UTC) of the newest answer or the type
    assert view["plan"]["number"] is None and view["changed"] is None
    assert view["plan"]["made_on"] == ("2026-03-03" if DOES[track] else "2026-03-01")
    assert _filmed(view) and not view["full_checklist"]


async def test_the_yearly_check_and_a_sent_one_keep_the_script(
    page: Page, db_conn: Conn  # noqa: F811
) -> None:
    page.vid = await _older(db_conn, "connected_isv", {"has_users": True, "is_bi": False})
    before = await _plan(page)
    now = await record.get_validation(db_conn, page.vid, owner=OWNER)
    await record.mark_sent(db_conn, now.cycle["cycle_id"], owner=OWNER)
    assert await _plan(page) == before
    await db_conn.execute(
        "UPDATE codaf.validations SET next_check_at = NOW() - INTERVAL '1 day'")
    assert await record.open_renewal(db_conn, page.vid)
    assert await _plan(page) == before
    # An answer in the new check counts, and not the one that was sent
    await _answer(page, "is_bi", True)
    view = await _plan(page)
    assert "connected.bi.warehouse" in _filmed(view)
    assert (view["plan"]["number"], view["changed"]) == (
        1, "New plan: you said that it does show dashboards or reports (BI). Part 2 is new.")


async def test_what_is_open_and_not_shown_is_counted(page: Page, db_conn: Conn) -> None:  # noqa: F811
    page.vid = await _older(db_conn, "connected_isv", {})
    plan = (await _plan(page))["plan"]
    assert [len(plan["not_clear"]), plan["more_open"], plan["more_must"]] == [3, 16, 17]
    assert plan["not_clear"][0]["when"] == "If it reads, writes or manages data in Databricks"
    assert plan["not_clear"][0]["lines"][0]["must"] is True


async def test_the_tip_is_the_accepted_one_and_masked(page: Page, db_conn: Conn) -> None:  # noqa: F811
    await page.filled()
    await page.press()
    await db_conn.execute(
        "UPDATE codaf.validation_interviews SET tip = %s, draft = draft || %s::jsonb",
        (f"Show {TOKEN}", json.dumps({"tip": "Only a draft"})))
    tip = (await _plan(page))["plan"]["tip"]
    assert tip == "Show [a password or token was removed]"


# --- When it cannot be trusted ------------------------------------------------------------------


@pytest.mark.parametrize("broken", [
    "a must-have is gone", "no script file", "words are gone", "a file that is not valid",
    "an old checklist", "no version"])
async def test_a_fault_gives_the_full_checklist_and_one_error_without_their_words(
    page: Page, db_conn: Conn, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
    caplog: pytest.LogCaptureFixture, broken: str,
) -> None:
    await page.filled(description="PRIVATE words", choices={"uses_genie": "unclear"})
    await page.press()
    code = "no_script"
    film = recording_plan.load_film("connected_isv@1")

    def bad_file(ref: str) -> Any:
        return recording_plan.Film.model_validate_json(b'{"parts": "PRIVATE"}')

    if broken == "a must-have is gone":
        code = "must_have_missing, wrong_time"
        real = recording_plan._clips
        monkeypatch.setattr(recording_plan, "_clips", lambda title, lines: [
            replace(p, lines=p.lines[1:]) for p in real(title, lines)])
    elif broken == "no script file":
        monkeypatch.setattr(recording_plan, "FILM_DIR", CHECKLIST_DIR / "gone")
        recording_plan.load_film.cache_clear()
    elif broken == "words are gone":
        monkeypatch.setattr(recording_plan, "load_film", lambda ref: film.model_copy(
            update={"when": {}}))
    elif broken == "a file that is not valid":
        monkeypatch.setattr(recording_plan, "load_film", bad_file)
    else:
        await db_conn.execute("UPDATE codaf.validation_cycles SET checklist = %s", (
            "connected_isv@99" if broken == "an old checklist" else "connected_isv",))
    caplog.clear()
    with caplog.at_level(logging.INFO):
        assert await _plan(page) == EVERYTHING
    errors = [r for r in caplog.records if r.levelno >= logging.ERROR]
    assert len(errors) == 1 and errors[0].getMessage().endswith(f": {code}")
    assert errors[0].exc_info is None and page.vid in errors[0].getMessage()
    assert not re.search("PRIVATE|Acme|Sync", caplog.text)


async def test_someone_elses_is_not_found(page: Page, db_conn: Conn) -> None:  # noqa: F811
    theirs = await record.create_validation(
        db_conn, partner_name="Acme", product_name="Theirs", launched_by=OTHER)
    await record.confirm_track(db_conn, theirs, "mcpm", owner=OTHER)
    for vid in (theirs, "missing", "a%00b", "x" * 129):
        assert await _refused(page.client, "GET", PLAN.format(vid)) == (
            404, "not_found", NOT_FOUND), vid
    (route,) = validation_recording_plan.router.routes
    assert (route.path, route.methods) == (ROOT + PLAN.format("{validation_id}"), {"GET"})


async def test_reading_it_stores_wakes_and_tells_nothing(
    page: Page, db_conn: Conn  # noqa: F811
) -> None:
    await page.filled()
    await page.press()
    row = "SELECT * FROM codaf.validation_interviews"
    before = await (await db_conn.execute(row)).fetchall(), len(page.told), len(page.runner.found)
    await _plan(page)
    assert before == (
        await (await db_conn.execute(row)).fetchall(), len(page.told), len(page.runner.found))


# --- What changed -------------------------------------------------------------------------------


async def test_a_changed_answer_says_what_is_new(page: Page) -> None:  # noqa: F811
    await page.filled()
    await page.press()
    assert [p["title"] for p in (await _plan(page))["plan"]["parts"]] == [
        "Connect it to Databricks", "Use it on data"]

    await _answer(page, "uses_genie", True)
    view = await _plan(page)
    assert (view["plan"]["number"], view["changed"]) == (
        2, "New plan: you said that it does show answers from Genie. Part 3 is new.")
    await _answer(page, "uses_genie", True)  # the same again
    assert await _plan(page) == view

    await _answer(page, "uses_genie", False)
    view = await _plan(page)
    assert (view["plan"]["number"], view["changed"]) == (
        3, "New plan: you said that it does not show answers from Genie. "
           "“Genie and agents” is not needed any more.")
    assert "PRIVATE" not in json.dumps(view)

    await _answer(page, "uses_jdbc", True)  # no video shows it
    assert (await _plan(page))["changed"] == (
        f"New plan: you said that it does connect with JDBC. {SAME}")

    await _answer(page, "is_bi", True)
    assert (await _plan(page))["changed"] == (
        "New plan: you said that it does show dashboards or reports (BI). Part 3 is new.")

    # One press on the card is one plan and one sentence
    await page.save(choices={"is_bi": "unclear", "is_agent": "yes"})
    await page.press()
    view = await _plan(page)
    assert view["plan"]["number"] == 6
    assert view["changed"] == (
        "New plan: you said that it does act as an AI agent, or chat for its users, and you are"
        " not sure any more whether it does show dashboards or reports (BI). Part 3 is new,"
        " “Do what your product is for” is left out for now.")


async def test_another_type_is_said_without_the_answers_that_came_with_it(
    page: Page  # noqa: F811
) -> None:
    await page.filled()
    await page.press()
    await page.filled("built_on")
    await page.press()
    view = await _plan(page)
    assert (view["plan"]["number"], view["changed"]) == (
        2, "New plan: you changed the partner type to Built on Databricks.")


CONNECTED = load_ref("connected_isv@1")[0]


def _made(**facts: bool) -> Plan:
    every = dict.fromkeys((f.id for f in CONNECTED.facts), False)
    return build(CONNECTED, every | facts, number=1, made_on=date(2026, 12, 29), tip=None)


def _change(what: str, before: Any, after: Any) -> dict[str, Any]:
    return {"what": what, "before": before, "after": after}


def test_no_change_has_no_sentence() -> None:
    plan = _made()
    there_and_back = [_change("is_bi", False, True), _change("is_bi", True, False)]
    first = [_change("type", None, "connected_isv"), _change("is_bi", None, True)]
    a_question_of_old = [_change("gone", None, True)]
    for changes in ([], there_and_back, first, a_question_of_old):
        assert what_changed(plan, plan, changes) is None


def test_many_changes_are_counted() -> None:
    asked = ["is_bi", "is_agent", "uses_genie"]
    after = _made(**dict.fromkeys(asked, True))
    end = " Parts 2 and 3 are new."
    assert what_changed(_made(), after, [_change(f, None, True) for f in asked]) == (
        "New plan: you answered 3 questions." + end)
    assert what_changed(_made(), after, [_change(f, False, True) for f in asked]) == (
        "New plan: you changed 3 answers." + end)


def test_a_part_with_other_lines_has_changed_also_when_it_becomes_two_clips() -> None:
    said = _change("has_users", False, True)
    assert what_changed(_made(), _made(has_users=True), [said]).endswith(
        ". Part 1 is different now.")
    most = {"runs_unattended": True, "has_connector_list": True, "uses_lakebase": True}
    assert what_changed(_made(**most), _made(**most, has_users=True), [said]).endswith(
        " Parts 1 and 2 are different now.")


@pytest.mark.parametrize("fact", LIST_WORDS)
def test_each_answer_can_be_said_in_words(fact: str) -> None:
    plan, words = _made(), LIST_WORDS[fact][0].lower() + LIST_WORDS[fact][1:]
    for value, start in ((True, "you said that it does "), (False, "you said that it does not "),
                         (None, "you are not sure any more whether it does ")):
        assert what_changed(plan, plan, [_change(fact, not value, value)]) == (
            f"New plan: {start}{words}. {SAME}")


def test_the_plan_before_has_the_answers_turned_back() -> None:
    changes = [_change("is_bi", None, False), _change("is_bi", False, True),
               _change("uses_sql", True, False)]
    assert stored_plan._turned_back({"is_bi": True, "uses_sql": False, "is_agent": True}, changes
                                    ) == {"uses_sql": True, "is_agent": True}
