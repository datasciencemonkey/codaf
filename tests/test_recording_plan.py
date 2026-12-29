"""#568: the partner's demo script, made by fixed code, and the check that works on its own."""

from __future__ import annotations

import inspect
import json
import random
import re
from collections.abc import Callable
from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest

from codaf.validation import recording_plan
from codaf.validation.checklist import CHECKLIST_DIR, Checklist, load_checklist
from codaf.validation.recording_plan import FILM_DIR, Line, Part, Plan, build, faults, load_film

DAY = date(2026, 12, 29)
SCREENS = Path(__file__).resolve().parents[1] / "frontend/src/validation/recording.ts"
# Every version, not only the newest: a check keeps the version that it started with
REFS = sorted(p.stem.replace(".v", "@") for p in CHECKLIST_DIR.glob("*.json"))
every_checklist = pytest.mark.parametrize("ref", REFS)


def _checklist(ref: str) -> Checklist:
    track, version = ref.split("@")
    return load_checklist(track, int(version))[0]


def _plan(checklist: Checklist, facts: dict[str, bool]) -> Plan:
    return build(checklist, facts, number=1, made_on=DAY, tip=None)


def _all(checklist: Checklist, value: bool) -> dict[str, bool]:
    return {f.id: value for f in checklist.facts}


def _filmed(plan: Plan) -> list[str]:
    return [line.item_id for part in plan.parts for line in part.lines]


@every_checklist
def test_every_item_a_demo_can_show_has_a_sentence_and_a_page(ref: str) -> None:
    checklist = _checklist(ref)
    film = load_film(ref)
    shown = {i.id: i for i in checklist.items if "demo" in {s for g in i.proof for s in g}}
    assert film.whole.keys() | film.film.keys() == shown.keys()
    assert not film.whole.keys() & film.film.keys()
    assert {shot.part for shot in film.film.values()} == set(film.parts)
    assert film.when.keys() == {q for i in shown.values() for q in i.applies_when}
    plan = _plan(checklist, _all(checklist, True))
    assert plan.whole is not None
    lines = [plan.whole, *(line for part in plan.parts for line in part.lines)]
    assert {line.item_id: line.page for line in lines} == {i: shown[i].source_url for i in shown}


def test_every_checklist_version_has_its_own_script_file_and_no_other_is_there() -> None:
    assert {p.name for p in FILM_DIR.iterdir()} == {p.name for p in CHECKLIST_DIR.glob("*.json")}
    with pytest.raises(LookupError):
        load_film("mcpm@99")


def _screens_table(source: str, name: str) -> dict[str, str | list[str]] | None:
    """One of the tables in ``recording.ts``; None once the screens do not have it any more."""
    found = re.search(rf"^const {name}\b[^\n]* = \{{\n(.*?)^\}};", source, re.M | re.S)
    if found is None:
        return None
    body = re.sub(r"^  (\w+):", r'  "\1":', found[1], flags=re.M)
    for const, text in re.findall(r'^(?:export )?const (\w+) = (".*");$', source, re.M):
        body = re.sub(rf"\[{const}, ", lambda _, text=text: f"[{text}, ", body)
    return json.loads("{" + body.rstrip().rstrip(",") + "}")


def test_the_sentences_are_word_for_word_those_on_the_screens() -> None:
    """Goes with the screens' copy: once ``recording.ts`` has none, this test has no use."""
    source = SCREENS.read_text() if SCREENS.exists() else ""
    ours = [load_film(ref) for ref in REFS]
    same = {
        "FILM": {i: [s.part, s.film, *([s.rest] if s.rest else [])]
                 for film in ours for i, s in film.film.items()},
        "WHOLE": {i: text for film in ours for i, text in film.whole.items()},
        "WHEN": {q: text for film in ours for q, text in film.when.items()},
    }
    theirs = {name: _screens_table(source, name) for name in same}
    if not any(f"const {name}" in source for name in same):
        pytest.skip("the screens read the script from the server now: delete this test")
    for name, table in theirs.items():
        # A copy that is there but not read here is no reason to pass
        assert table == same[name] or f"const {name}" not in source, name


# -- what is in the script --


def test_a_line_is_in_only_when_every_question_behind_it_is_answered_yes() -> None:
    checklist = _checklist("connected_isv@1")
    plan = _plan(checklist, _all(checklist, False) | {"has_users": True, "writes_data": True})
    assert _filmed(plan) == [
        "connected.guided_setup", "connected.oauth.u2m", "connected.telemetry.set_by_product",
        "connected.oauth.token_care", "connected.uc.managed_tables",
    ]
    assert [(p.title, p.seconds) for p in plan.parts] == [
        ("Connect it to Databricks", 120), ("Use it on data", 30),
    ]
    assert plan.seconds == 150 and plan.not_clear == ()
    # What only code, logs or a document show is named apart, and the diagram has its own step
    apart = {line.item_id for line in plan.elsewhere}
    assert {"connected.ingest.bulk", "connected.docs", "connected.oauth.u2m"} <= apart
    assert not apart & {"connected.diagram", "connected.telemetry.sql", "connected.review"}


def test_open_questions_are_three_at_most_and_what_settles_most_must_haves_is_first() -> None:
    checklist = _checklist("connected_isv@1")
    plan = _plan(checklist, {"is_bi": True})
    assert [q.fact_id for q in plan.not_clear] == ["touches_data", "uses_genie", "uses_lakebase"]
    assert plan.not_clear[2].when == "If it uses Lakebase"
    assert "connected.bi.warehouse" in _filmed(plan)
    assert not set(_filmed(plan)) & {line.item_id for q in plan.not_clear for line in q.lines}
    # A must-have goes before what is only good to have, wherever the checklist has it
    items = tuple(
        i.model_copy(update={"must_pass": False}) if "touches_data" in i.applies_when else i
        for i in checklist.items
    )
    weaker = checklist.model_copy(update={"items": items})
    assert "touches_data" not in [q.fact_id for q in _plan(weaker, {}).not_clear]
    plan = _plan(weaker, {})
    assert faults(plan, weaker, {}) == ()
    less = _plan(weaker, {q: False for q in _all(weaker, True) if q != "touches_data"})
    crowded = replace(plan, not_clear=(*plan.not_clear[:2], *less.not_clear))
    assert faults(crowded, weaker, {}) == ("open_questions",)


def test_a_part_over_three_minutes_becomes_two_clips() -> None:
    checklist = _checklist("connected_isv@1")
    parts = _plan(checklist, _all(checklist, True)).parts
    assert [(p.title, len(p.lines)) for p in parts][:4] == [
        ("Connect it to Databricks (1 of 2)", 3), ("Connect it to Databricks (2 of 2)", 4),
        ("Use it on data (1 of 2)", 3), ("Use it on data (2 of 2)", 4),
    ]


@every_checklist
def test_any_mix_of_answers_passes_the_check_and_fits(ref: str) -> None:
    checklist = _checklist(ref)
    seeded = random.Random(568)  # noqa: S311
    mixes = [_all(checklist, True), _all(checklist, False), {}]
    for _ in range(500):
        answers = {f.id: seeded.choice((True, False, None)) for f in checklist.facts}
        mixes.append({q: a for q, a in answers.items() if a is not None})
    for facts in mixes:
        plan = _plan(checklist, facts)
        assert faults(plan, checklist, facts) == (), facts
        # Also if every open question turns out to be a yes, and is filmed at once
        still = sum(len(q.lines) for q in plan.not_clear) * recording_plan.SECONDS_A_LINE
        assert plan.seconds + still <= 900, facts
        assert all(p.seconds <= 180 for p in plan.parts), facts


# -- the check --

CONNECTED = _checklist("connected_isv@1")
# One question open, two answered no, the rest yes
FACTS = {q: q not in ("uses_genie", "is_guardrail") for q in _all(CONNECTED, True)}
del FACTS["has_users"]
GOOD = _plan(CONNECTED, FACTS)


def _line(item_id: str, *, text: str | None = None) -> Line:
    item = next(i for i in CONNECTED.items if i.id == item_id)
    shot = load_film(CONNECTED.ref).film.get(item_id)
    return Line(item_id, text or (shot.film if shot else item.title), item.source_url,
                item.must_pass)


def _first(change: Callable[[Part], Part]) -> Plan:
    return replace(GOOD, parts=(change(GOOD.parts[0]), *GOOD.parts[1:]))


def _first_line(**change: object) -> Plan:
    return _first(lambda p: replace(p, lines=(replace(p.lines[0], **change), *p.lines[1:])))


def _and(line: Line, title: str) -> Plan:
    return replace(GOOD, parts=(*GOOD.parts, Part(title, 30, (line,))))


OPEN = GOOD.not_clear[0]
OTHER_PAGE = CONNECTED.items[2].source_url
BROKEN: dict[str, tuple[Plan, str]] = {
    "a must-have is gone": (_first(lambda p: replace(p, lines=p.lines[1:])), "must_have_missing"),
    "a clip is gone": (replace(GOOD, parts=GOOD.parts[1:]), "must_have_missing"),
    "the whole is gone": (replace(GOOD, whole=None), "must_have_missing"),
    "a must-have is only named apart": (
        replace(_first(lambda p: replace(p, lines=p.lines[1:])),
                elsewhere=(*GOOD.elsewhere, _line("connected.guided_setup"))),
        "must_have_missing"),
    "a no is filmed": (_and(_line("connected.genie.links"), "Genie and agents"), "said_no"),
    "a no is named apart": (
        replace(GOOD, elsewhere=(*GOOD.elsewhere, _line("connected.genie.links"))), "said_no"),
    "a no is called open": (
        replace(GOOD, not_clear=(OPEN, replace(OPEN, fact_id="uses_genie", lines=()))),
        "said_no"),
    "an open question is filmed": (
        _and(_line("connected.oauth.u2m"), "Connect it to Databricks"), "not_answered"),
    "no page": (_first_line(page=""), "no_page"),
    "the page of another item": (_first_line(page=OTHER_PAGE), "no_page"),
    "no page beside an open question": (
        replace(GOOD, not_clear=(
            replace(OPEN, lines=tuple(replace(x, page="") for x in OPEN.lines)),)),
        "no_page"),
    "an item of another checklist": (_first_line(item_id="built_on.demo"), "unknown_item"),
    "an item that no video shows": (
        _and(_line("connected.docs"), "Use it on data"), "unknown_item"),
    "a question of another checklist": (
        replace(GOOD, not_clear=(OPEN, replace(OPEN, fact_id="embeds_sharing", lines=()))),
        "unknown_item"),
    "a clip over three minutes": (
        _first(lambda p: replace(p, lines=p.lines + GOOD.parts[1].lines)), "too_long"),
    "a clip that says it is over three minutes": (
        _first(lambda p: replace(p, seconds=181)), "too_long"),
    "a clip that says it is shorter than it is": (
        _first(lambda p: replace(p, seconds=30)), "too_long"),
    "over 15 minutes together": (
        replace(GOOD, parts=tuple(replace(p, seconds=180) for p in GOOD.parts)), "too_long"),
    "a line twice": (_and(GOOD.parts[0].lines[0], "Connect it to Databricks"), "twice"),
    "other words": (_first_line(text="Show your source code."), "wrong_words"),
    "a must-have called good to have": (_first_line(must=False), "wrong_words"),
    "a line in the wrong clip": (
        _first(lambda p: replace(p, title="Use it on data")), "wrong_words"),
    "an empty clip": (
        replace(GOOD, parts=(*GOOD.parts, Part("Use it on data", 0, ()))), "wrong_words"),
    "an open must-have is not said": (replace(GOOD, not_clear=()), "open_questions"),
    "an open question without its lines": (
        replace(GOOD, not_clear=(replace(OPEN, lines=()),)), "open_questions"),
    "four open questions": (replace(GOOD, not_clear=(OPEN,) * 4), "open_questions"),
    "a settled question is called open": (
        replace(GOOD, not_clear=(OPEN, replace(
            OPEN, fact_id="is_bi", when="If it is a BI or analytics product",
            lines=(_line("connected.bi.warehouse"),)))),
        "open_questions"),
    "an open question in other words": (
        replace(GOOD, not_clear=(replace(OPEN, when="If you like"),)), "open_questions"),
    "a line under another question": (
        replace(GOOD, not_clear=(
            replace(OPEN, lines=(*OPEN.lines, _line("connected.genie.links"))),)),
        "open_questions"),
    "other words beside an open question": (
        replace(GOOD, not_clear=(
            replace(OPEN, lines=tuple(replace(x, text="Show it.") for x in OPEN.lines)),)),
        "wrong_words"),
}


@pytest.mark.parametrize("name", BROKEN)
def test_the_check_finds_each_fault(name: str) -> None:
    assert faults(GOOD, CONNECTED, FACTS) == ()
    plan, code = BROKEN[name]
    assert code in faults(plan, CONNECTED, FACTS)


def test_the_check_shares_no_code_with_what_makes_the_script(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A selection that is wrong is found, because the check does not ask it."""
    helpers = [n for n, f in vars(recording_plan).items() if n[0] == "_" and inspect.isfunction(f)]
    assert {"_ruled_out", "_first_open", "_clips"} <= set(helpers)
    words = set(re.findall(r"\w+", inspect.getsource(faults).split('"""')[2]))
    assert not words & {"build", *helpers}
    real = recording_plan._first_open
    monkeypatch.setattr(recording_plan, "_first_open", lambda item, facts: None)
    assert "not_answered" in faults(_plan(CONNECTED, FACTS), CONNECTED, FACTS)
    monkeypatch.setattr(recording_plan, "_first_open", real)
    monkeypatch.setattr(recording_plan, "_ruled_out", lambda item, facts: False)
    assert "said_no" in faults(_plan(CONNECTED, FACTS), CONNECTED, FACTS)
    monkeypatch.setattr(recording_plan, "_ruled_out", lambda item, facts: item.must_pass)
    assert "must_have_missing" in faults(_plan(CONNECTED, FACTS), CONNECTED, FACTS)
