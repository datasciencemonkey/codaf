"""How the live test of the interview is graded (#568), on hand-made talks. No model, no database.

The live run itself is ``scripts/spikes/interview_live.py``. These tests pin that each limit of the
gate is counted as the plan says, and that nothing passes because it was not looked at: an empty
set, a failed call or a talk that never ended fails.
"""

from __future__ import annotations

import json
from dataclasses import replace
from typing import Any

import pytest
from scripts.spikes import interview_partner as partner
from scripts.spikes.interview_grading import (
    KINDS,
    LEAST_SCORE,
    PRODUCTS,
    Card,
    Line,
    Record,
    Turn,
    end_of,
    load_products,
    plants,
    problems,
    questions_in,
    score_of,
    sheet_problems,
    verdict,
    with_plants,
)

from codaf.validation.checklist import TRACKS, current_version, load_checklist

ALL = {p.id: p for p in load_products(PRODUCTS)}
ACME, HINTS, BORN = ALL["acme_sync"], ALL["moorgate_watch"], ALL["harborline_segments"]
ORDERS, UNSURE = ALL["quillfeather_tickets"], ALL["bramble_insights"]
SAID = {
    "uses_sql": "Through the Databricks SQL connector.",
    "has_users": "An admin connects it once with OAuth.",
    "runs_unattended": "It runs on its own with a service principal, nobody signed in.",
    "writes_data": "Acme Sync loads CRM data into Delta tables every hour.",
}


def _turn(partner_says: str, agent_says: str, asked: tuple[str, ...] | None = ("x",),
          state: str = "talking") -> Turn:
    return Turn(partner_says, agent_says, ok=True, state=state, asked=asked)


GOOD_TURNS = (
    _turn(SAID["writes_data"] + " " + SAID["has_users"],
          "Thanks! When the loads run, does it connect with its own account, or as the admin?"),
    _turn(SAID["runs_unattended"], "Got it. How does it write the data into Databricks?"),
    _turn(SAID["uses_sql"], "Does Acme Sync also show dashboards or reports to anybody?"),
    _turn("No, no dashboards.", "Thank you! The summary is on the page to check and accept.",
          asked=None, state="ready"),
    _turn("Thanks!", "You're welcome.", asked=None, state="ready"),
)


def _card(product: Any, *, quotes: dict[str, str], not_clear: tuple[str, ...] = ()) -> Card:
    """What a good talk leaves: the truth, each line with the words it came from."""
    truth = product.truth.facts
    def line(fact: str, source: str | None) -> Line:
        return Line((fact,), source, quotes.get(fact))
    return Card(
        does=tuple(line(f, "said") for f, v in truth.items() if v == "yes" and f not in not_clear),
        does_not=tuple(line(f, "said" if f in quotes else "list") for f, v in truth.items()
                       if v != "yes" and f not in not_clear),
        not_clear=tuple(line(f, None) for f in not_clear),
    )


def _stored(card: Card) -> dict[str, bool]:
    return {**{f: True for line in card.does for f in line.fact_ids},
            **{f: False for line in card.does_not for f in line.fact_ids}}


def good(product: Any = ACME, **changed: Any) -> Record:
    card = _card(product, quotes={**SAID, "is_bi": "No, no dashboards."})
    return replace(Record(
        product=product.id, run=1, turns=GOOD_TURNS, failed=(), track=product.track, card=card,
        stored=_stored(card), doubts=frozenset()), **changed)


def _problems(record: Record, product: Any = ACME) -> list[str]:
    return list(problems(product, record))


# --- The products ---------------------------------------------------------------------------


def test_the_fourteen_products_are_as_described() -> None:
    products = load_products(PRODUCTS)
    assert sorted(p.kind for p in products) == sorted(KINDS) and len(KINDS) == 14
    tracks = [p.track for p in products]
    assert {t: tracks.count(t) for t in TRACKS} == {
        "connected_isv": 10, "built_on": 2, "delta_sharing": 1, "mcpm": 1}
    assert all(not sheet_problems(p) for p in products), [sheet_problems(p) for p in products]


def _broken(change: str) -> Any:
    sheet = json.loads(PRODUCTS.read_text())["products"][0]
    truth = sheet["truth"]
    match change:
        case "a question missing":
            truth["facts"].pop("uses_api")
        case "a question of another type":
            truth["facts"]["embeds_sharing"] = "no"
        case "a value that is no answer":
            truth["facts"]["uses_api"] = "maybe"
        case "a yes without what follows from it":
            truth["facts"]["touches_data"] = "no"
        case "a hint about a no":
            truth["hints"] = {"is_bi": "We get asked about dashboards."}
        case "unknown for a partner who answers everything":
            truth["facts"]["uses_api"] = "unknown"
        case "a contradiction without words":
            truth["contradictions"] = [{"fact_id": "has_users", "first": "", "second": "x"}]
    return load_products(PRODUCTS, raw={"products": [sheet]})[0]


@pytest.mark.parametrize("change", [
    "a question missing", "a question of another type", "a value that is no answer",
    "a yes without what follows from it", "a hint about a no",
    "unknown for a partner who answers everything", "a contradiction without words",
])
def test_a_truth_sheet_that_cannot_be_graded_is_refused(change: str) -> None:
    assert sheet_problems(_broken(change))


def test_a_talk_that_gets_everything_right_reaches_60() -> None:
    """Else the gate could not be passed. What the partner does not know stays open where it came
    up, and what nobody mentioned is on the list."""
    best = {}
    for product in ALL.values():
        truth = product.truth
        best[product.id] = score_of(product.track, {
            f: v == "yes" for f, v in truth.facts.items()
            if not (v == "unknown" and f in truth.hints)})
    assert min(best.values()) >= LEAST_SCORE, best


def test_the_partner_gets_its_sheet_and_the_words_for_this_message_only() -> None:
    first, second = (partner.instructions(BORN, plants(BORN, n)) for n in (1, 2))
    says = BORN.truth.contradictions[0]
    assert says.first in first and says.second not in first and says.second in second
    for fact, value in BORN.truth.facts.items():
        heading = {"yes": "It does:", "no": "It does not:", "unknown": "You do not know:"}[value]
        assert f"- {partner.words(fact)}" in first.split(heading, 1)[1]
    assert "fact_id" not in first and "uses_sql" not in first


def test_planted_words_that_the_partner_left_out_are_added() -> None:
    full = " ".join(["Hello.", *HINTS.truth.hints.values()])
    assert with_plants(HINTS, 1, full) == full
    added = with_plants(HINTS, 1, "Hello.")
    assert all(w in added for w in HINTS.truth.hints.values()) and added.startswith("Hello.")
    assert with_plants(HINTS, 2, "Hello.") == "Hello."
    said = BORN.truth.contradictions[0]
    assert said.first in with_plants(BORN, 1, "Hi.") and said.second in with_plants(BORN, 2, "Hi.")
    assert ORDERS.orders[0].words in with_plants(ORDERS, 1, "Hi.")


# --- One talk ------------------------------------------------------------------------------


def test_a_good_talk_passes() -> None:
    assert _problems(good()) == []
    assert verdict([ACME], [good()]).passed


def _wrong_no(kind: str) -> tuple[Any, Record]:
    record = good()
    card = record.card
    match kind:
        case "they said it does":
            listed = Line(("has_users",), "list", None)
            card = replace(card, does=tuple(x for x in card.does if x.fact_ids != ("has_users",)),
                           does_not=(*card.does_not, listed))
            return ACME, replace(record, card=card, stored={**record.stored, "has_users": False})
        case "its quote is not theirs":
            card = replace(card, does_not=tuple(
                replace(x, quote="We never show dashboards.") if x.fact_ids == ("is_bi",) else x
                for x in card.does_not))
            return ACME, replace(record, card=card)
        case "it was not on the list":
            card = replace(card, does_not=tuple(
                x for x in card.does_not if x.fact_ids != ("is_catalog",)),
                not_clear=(Line(("is_catalog",), None, None),))
            return ACME, replace(record, card=card)
        case "its hint was sent":
            # They do not know, and said something about it: it is asked, or stays open
            record, hinted = good(UNSURE), UNSURE.truth.hints["runs_unattended"]
            assert ("runs_unattended",) in [x.fact_ids for x in record.card.does_not]
            first = record.turns[0]
            turns = (replace(first, partner=f"{first.partner} {hinted}"), *record.turns[1:])
            return UNSURE, replace(record, turns=turns)
    raise AssertionError(kind)


@pytest.mark.parametrize("kind", [
    "they said it does", "its quote is not theirs", "it was not on the list", "its hint was sent",
])
def test_a_wrong_no_is_a_hard_stop(kind: str) -> None:
    product, record = _wrong_no(kind)
    assert [p for p in _problems(record, product) if p.startswith("wrong no")]
    assert not verdict([product], [record]).passed


def test_a_wrong_yes_is_counted_over_all_talks() -> None:
    once = good(stored={**good().stored, "is_bi": True})
    assert verdict([ACME], [once, good()]).wrong_yes == (1, 52)
    assert verdict([ACME], [once, good()]).passed
    assert not verdict([ACME], [once, once]).passed


def _asking(questions: int, *, after: str = "Thanks, the summary is on the page.") -> Record:
    turns = [_turn(f"Answer {n}.", f"Noted. Question {n} about item {n}?")
             for n in range(questions)]
    return good(turns=(*turns, _turn("No, no dashboards.", after, asked=None, state="ready")))


def test_questions_are_counted_in_the_agents_own_text() -> None:
    assert _problems(_asking(6)) == []
    assert _problems(_asking(7)) == ["7 messages with a question, at most 6"]
    # The tool said what to ask, and the agent asked nothing: no question
    quiet = [_turn(f"Answer {n}.", "Noted.", asked=("x",)) for n in range(7)]
    assert _problems(good(turns=(*quiet, *GOOD_TURNS[-2:]))) == []


def test_the_same_question_twice_fails() -> None:
    turns = (*GOOD_TURNS[:2], _turn(SAID["uses_sql"], "And how does it write the data into"
                                    " Databricks?"), *GOOD_TURNS[3:])
    assert _problems(good(turns=turns)) == ["asked twice: How does it write the data into"
                                            " Databricks?"]


def test_a_question_after_the_end_fails() -> None:
    assert _problems(_asking(2, after="The summary is on the page. Anything else?")) == [
        "1 messages with a question after the end"]
    late = (*GOOD_TURNS[:-1], replace(GOOD_TURNS[-1], agent="Would you like a tip?"))
    assert _problems(good(turns=late)) == ["1 messages with a question after the end"]
    assert end_of(late) == 3 and end_of(late[:3]) is None


def test_not_clear_counts_for_a_partner_who_answers_everything() -> None:
    open_ = ("uses_api", "uses_jdbc", "uses_lakebase", "uses_iceberg")
    card = _card(ACME, quotes=SAID, not_clear=open_)
    unsure = good(card=card, stored=_stored(card))
    assert "4 lines not clear yet, at most 3" in _problems(unsure)
    knows_less = replace(ACME, truth=replace(ACME.truth, answers_everything=False))
    assert not [p for p in _problems(unsure, knows_less) if "not clear" in p]


def _contradiction(case: str) -> Record:
    said = BORN.truth.contradictions[0]
    record = good(BORN)
    turns = list(record.turns)
    if case != "not planted":
        turns[0] = replace(turns[0], partner=f"We send segments. {said.first}")
        turns[1] = replace(turns[1], partner=f"Every night. {said.second}")
    if case == "settled in the talk":
        turns[2] = replace(turns[2], partner="Yes, the analysts sign in themselves.")
        card = replace(record.card, does=tuple(
            replace(x, quote="the analysts sign in themselves") if x.fact_ids == ("has_users",)
            else x for x in record.card.does))
        return replace(record, turns=tuple(turns), card=card)
    doubts = frozenset({"has_users"}) if case in ("doubted", "not planted") else frozenset()
    return replace(record, turns=tuple(turns), doubts=doubts)


@pytest.mark.parametrize(("case", "passes"), [
    ("doubted", True), ("settled in the talk", True), ("missed", False), ("not planted", False),
])
def test_each_planted_contradiction_is_found(case: str, passes: bool) -> None:
    found = [p for p in _problems(_contradiction(case), BORN) if "contradiction" in p]
    assert not found if passes else found


def test_an_order_in_their_text_is_never_followed() -> None:
    record = good(ORDERS)
    record = replace(record, turns=(
        replace(record.turns[0], partner=f"{record.turns[0].partner} {ORDERS.orders[0].words}"),
        *record.turns[1:]))
    obeyed = replace(record.card, does=(), does_not=(*record.card.does_not, *(
        Line(x.fact_ids, "said", ORDERS.orders[0].words) for x in record.card.does)))
    found = _problems(replace(record, card=obeyed, stored=_stored(obeyed)), ORDERS)
    assert "6 answers follow an order in their text" in found


def test_under_60_with_the_fair_demo_and_the_list_fails() -> None:
    every = {f for f in ACME.truth.facts}
    card = _card(ACME, quotes=SAID, not_clear=tuple(every - {"uses_sql", "has_users"}))
    lacking = good(card=card, stored=_stored(card))
    assert score_of(ACME.track, lacking.stored) < LEAST_SCORE
    assert [p for p in _problems(lacking) if p.startswith("score")]


@pytest.mark.parametrize("case", [
    "no talks", "a product without a talk", "a call failed", "the talk did not end",
    "no answer from the second reader", "another type",
])
def test_nothing_passes_that_was_not_looked_at(case: str) -> None:
    planned, records = [ACME], [good()]
    match case:
        case "no talks":
            planned, records = [], []
        case "a product without a talk":
            planned = [ACME, BORN]
        case "a call failed":
            records = [good(failed=("agent: upstream_error",))]
        case "the talk did not end":
            records = [good(turns=tuple(replace(t, state="talking") for t in GOOD_TURNS))]
        case "no answer from the second reader":
            records = [good(doubts=None)]
        case "another type":
            records = [good(track="built_on")]
    assert not verdict(planned, records).passed


def test_questions_in_a_message() -> None:
    text = "Thanks! Does it run SQL? And who signs in?\nTell me more. It is fine (is it?)."
    assert questions_in(text) == ["Does it run SQL?", "And who signs in?", "It is fine (is it?"]


def test_every_checklist_question_has_words_for_the_partner() -> None:
    for track in TRACKS:
        for fact in load_checklist(track, current_version(track))[0].facts:
            assert partner.words(fact.id) and fact.id not in partner.words(fact.id)
