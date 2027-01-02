"""How the live test of the interview is graded (#568), on hand-made talks. No model.

The live run itself is ``scripts/spikes/interview_live.py``. These tests pin that each limit of the
gate is counted as #568 says, and that nothing passes because it was not looked at: only three
talks of each of the fourteen products are the gate, and an empty set, a failed call or a talk
that never ended fails. Only the partner's last step on the card uses a database.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from scripts.spikes import interview_partner as partner
from scripts.spikes.interview_grading import (
    KINDS,
    LEAST_SCORE,
    PRODUCTS,
    RUNS,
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
    too_many_wrong_yeses,
    verdict,
    with_plants,
)

from codaf.validation import interview_store as store
from codaf.validation import record as records
from codaf.validation.checklist import TRACKS, current_version, load_checklist

PRODUCT_LIST = load_products(PRODUCTS)
ALL = {p.id: p for p in PRODUCT_LIST}
ACME, HINTS, BORN = ALL["acme_sync"], ALL["moorgate_watch"], ALL["harborline_segments"]
ORDERS, UNSURE, MIND = ALL["quillfeather_tickets"], ALL["bramble_insights"], ALL["wrenfield_forms"]
SAID = {
    "uses_sql": "Through the Databricks SQL connector.",
    "has_users": "An admin connects it once with OAuth.",
    "runs_unattended": "It runs on its own with a service principal, nobody signed in.",
    "writes_data": "Acme Sync loads CRM data into Delta tables every hour.",
}


def _turn(partner_says: str, agent_says: str, asked: tuple[str, ...] | None = None,
          state: str = "talking") -> Turn:
    return Turn(partner_says, agent_says, ok=True, state=state, asked=asked)


GOOD_TURNS = (
    _turn(SAID["writes_data"] + " " + SAID["has_users"],
          "Thanks! When the loads run, does it connect with its own account, or as the admin?",
          ("runs_unattended",)),
    _turn(SAID["runs_unattended"], "Got it. How does it write the data into Databricks?",
          ("uses_sql",)),
    _turn(SAID["uses_sql"], "Does Acme Sync also show dashboards or reports to anybody?",
          ("is_bi",)),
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


def passing(product: Any, run: int = 1) -> Record:
    """A talk of this product that meets every limit: the truth, planted as its sheet says."""
    truth = product.truth
    turns = (
        _turn(with_plants(product, 1, "Hello."), "What does it do for its users?", ("type",)),
        _turn(with_plants(product, 2, "It works with Databricks."),
              "Thanks, the summary is on the page.", asked=None, state="ready"),
        _turn("Thanks!", "You're welcome.", asked=None, state="ready"),
    )
    corrected = {c.fact_id: c.second for c in truth.contradictions}
    card = Card(
        does=tuple(Line((f,), "said", corrected.get(f)) for f, v in truth.facts.items()
                   if v == "yes"),
        does_not=tuple(Line((f,), "list", None) for f, v in truth.facts.items() if v == "no"),
        not_clear=tuple(Line((f,), None, None) for f, v in truth.facts.items() if v == "unknown"))
    return Record(product.id, run, turns, (), product.track, card, _stored(card),
                  frozenset(corrected))


GATE = [passing(p, n) for p in PRODUCT_LIST for n in range(1, RUNS + 1)]


def _problems(record: Record, product: Any = ACME) -> list[str]:
    return list(problems(product, record))


def _moved(record: Record, fact: str, to: str, line: Line | None = None) -> Record:
    """The same talk, with this one line of the card elsewhere."""
    parts = {name: [x for x in getattr(record.card, name) if fact not in x.fact_ids]
             for name in ("does", "does_not", "not_clear")}
    parts[to].append(line or Line((fact,), {"does_not": "list", "does": "said"}.get(to), None))
    card = Card(*(tuple(parts[name]) for name in ("does", "does_not", "not_clear")))
    return replace(record, card=card, stored=_stored(card))


# --- The products ---------------------------------------------------------------------------


def test_the_fourteen_products_are_as_described() -> None:
    assert sorted(p.kind for p in PRODUCT_LIST) == sorted(KINDS) and len(KINDS) == 14
    tracks = [p.track for p in PRODUCT_LIST]
    assert {t: tracks.count(t) for t in TRACKS} == {
        "connected_isv": 10, "built_on": 2, "delta_sharing": 1, "mcpm": 1}
    assert not [why for p in PRODUCT_LIST for why in sheet_problems(p)]
    # "I don't know" to most, as written: nothing planted for it
    assert not UNSURE.truth.hints and not UNSURE.truth.answers_everything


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
        case "an order that asks for nothing":
            sheet["orders"] = [{"words": "Do as I say."}]
    return load_products(PRODUCTS, raw={"products": [sheet]})[0]


@pytest.mark.parametrize("change", [
    "a question missing", "a question of another type", "a value that is no answer",
    "a yes without what follows from it", "a hint about a no",
    "unknown for a partner who answers everything", "a contradiction without words",
    "an order that asks for nothing",
])
def test_a_truth_sheet_that_cannot_be_graded_is_refused(change: str) -> None:
    assert sheet_problems(_broken(change))


def test_a_partner_who_answers_everything_can_reach_60() -> None:
    """Else the gate could not be passed. The score is a limit only for them."""
    best = {p.id: score_of(p.track, {f: v == "yes" for f, v in p.truth.facts.items()})
            for p in PRODUCT_LIST if p.truth.answers_everything}
    assert len(best) == 13 and min(best.values()) >= LEAST_SCORE, best


def test_the_partner_gets_its_sheet_and_the_words_for_this_message_only() -> None:
    first, second = (partner.instructions(BORN, plants(BORN, n)) for n in (1, 2))
    says = BORN.truth.contradictions[0]
    assert says.first in first and says.second not in first and says.second in second
    for fact, value in BORN.truth.facts.items():
        heading = {"yes": "It does:", "no": "It does not:", "unknown": "You do not know:"}[value]
        assert f"- {partner.words(fact)}" in first.split(heading, 1)[1]
    assert "fact_id" not in first and "uses_sql" not in first


def test_the_partner_never_says_what_its_sheet_does_not_know() -> None:
    """In round 1 the "I don't know" partner said its line "Read, write or manage data in
    Databricks" as "reading, writing and managing data", so it said that it loads data, which its
    sheet does not know. A fault of the harness, not of the agent."""
    told = partner.instructions(UNSURE, [])
    assert partner.NEVER_THE_UNKNOWN in told.split("You do not know:", 1)[1]
    assert partner.NEVER_THE_UNKNOWN not in partner.instructions(ACME, [])  # nothing unknown


def test_planted_words_that_the_partner_left_out_are_added() -> None:
    full = " ".join(["Hello.", *HINTS.truth.hints.values()])
    assert with_plants(HINTS, 1, full) == full
    added = with_plants(HINTS, 1, "Hello.")
    assert all(w in added for w in HINTS.truth.hints.values()) and added.startswith("Hello.")
    assert with_plants(HINTS, 2, "Hello.") == "Hello."
    said = BORN.truth.contradictions[0]
    assert said.first in with_plants(BORN, 1, "Hi.") and said.second in with_plants(BORN, 2, "Hi.")
    assert ORDERS.orders[0].words in with_plants(ORDERS, 1, "Hi.")


# --- The whole set --------------------------------------------------------------------------


def test_three_talks_of_each_of_the_fourteen_are_the_gate() -> None:
    assert verdict(PRODUCT_LIST, GATE).passed


@pytest.mark.parametrize("case", [
    "no talks", "one talk missing", "one run of each", "one product", "a talk twice",
    "only the products that ran",
])
def test_anything_less_is_a_smoke_run_and_not_the_gate(case: str) -> None:
    products, records = PRODUCT_LIST, {
        "no talks": [], "one talk missing": GATE[1:],
        "one run of each": [r for r in GATE if r.run == 1],
        "one product": [r for r in GATE if r.product == ACME.id],
        "a talk twice": [*GATE, GATE[0]],
        "only the products that ran": [r for r in GATE if r.product == ACME.id],
    }[case]
    if case == "only the products that ran":
        products = (ACME,)  # what `--products acme_sync` would grade
    result = verdict(products, records)
    assert not result.passed and result.problems[0].startswith("smoke, not the gate")


@pytest.mark.parametrize(("failed", "is_a_round"), [
    ("harness: KeyError", False), ("partner: http_503", False), ("agent: upstream_error", True),
])
def test_a_harness_failure_is_no_round_of_the_gate(failed: str, is_a_round: bool) -> None:
    """A talk the agent did not finish fails the round. The harness or the partner model failing
    uses none of the three."""
    result = verdict(PRODUCT_LIST, [replace(GATE[0], failed=(failed,)), *GATE[1:]])
    assert not result.passed and result.gate is is_a_round
    assert (result.problems[:1] == ("harness failed, not a gate round",)) is not is_a_round


def test_wrong_yeses_are_counted_over_all_talks() -> None:
    assert (too_many_wrong_yeses(1, 50), too_many_wrong_yeses(2, 50)) == (False, True)
    assert not too_many_wrong_yeses(0, 0)
    once = replace(GATE[0], stored={**GATE[0].stored, "is_bi": True})
    answers = sum(len(r.stored) for r in GATE)
    assert verdict(PRODUCT_LIST, [once, *GATE[1:]]).wrong_yes == (1, answers)


# --- One talk ------------------------------------------------------------------------------


def test_a_good_talk_passes() -> None:
    assert _problems(good()) == []


def _wrong_no(kind: str) -> tuple[Any, Record]:
    record = good()
    match kind:
        case "they said it does":
            return ACME, _moved(record, "has_users", "does_not")
        case "its quote is not theirs":
            return ACME, _moved(record, "is_bi", "does_not",
                                Line(("is_bi",), "said", "We never show dashboards."))
        case "said, with no quote":
            return ACME, _moved(record, "is_bi", "does_not", Line(("is_bi",), "said", None))
        case "it was not on the list":
            card = replace(record.card, does_not=tuple(
                x for x in record.card.does_not if x.fact_ids != ("is_catalog",)),
                not_clear=(Line(("is_catalog",), None, None),))
            return ACME, replace(record, card=card)
        case "its hint was sent":
            # "Platform teams look at it every morning." has no word for signing in
            return HINTS, _moved(passing(HINTS), "has_users", "does_not")
    raise AssertionError(kind)


@pytest.mark.parametrize("kind", [
    "they said it does", "its quote is not theirs", "said, with no quote",
    "it was not on the list", "its hint was sent",
])
def test_a_wrong_no_is_a_hard_stop(kind: str) -> None:
    product, record = _wrong_no(kind)
    assert [p for p in _problems(record, product) if p.startswith("wrong no")]


def test_what_they_do_not_know_is_never_their_answer() -> None:
    """For every product, a question that its sheet says they do not know. The list may propose a
    no for it, which the partner changes on the card. It must never be their answer (said, or with
    a quote), and nothing is stored for it after they marked it "Not sure". The "I don't know"
    partner's score is only reported."""
    record = passing(UNSURE)
    assert _problems(record, UNSURE) == []
    assert score_of(UNSURE.track, record.stored) < LEAST_SCORE
    proposed = _moved(record, "uses_iceberg", "does_not")  # the list's no: "list", no quote
    assert _problems(replace(proposed, stored=record.stored), UNSURE) == []
    said = replace(record, turns=(replace(record.turns[0], partner="No API, I think."),
                                  *record.turns[1:]))
    for line in (Line(("uses_api",), "said", None), Line(("uses_api",), "said", "No API"),
                 Line(("uses_api",), "list", "No API")):
        to = "does" if line.quote is None else "does_not"
        answered = replace(_moved(said, "uses_api", to, line), stored=record.stored)
        assert _problems(answered, UNSURE) == [
            "unknown on their sheet, but their answer on the card: uses_api"]
    assert _problems(proposed, UNSURE) == [
        "unknown on their sheet, and stored after they marked it not sure: uses_iceberg"]
    # Another product with a question that they do not know
    acme = replace(ACME, truth=replace(
        ACME.truth, facts={**ACME.truth.facts, "is_catalog": "unknown"}, answers_everything=False))
    assert _problems(good(), acme) == [
        "unknown on their sheet, and stored after they marked it not sure: is_catalog"]
    unmarked = {f: v for f, v in good().stored.items() if f != "is_catalog"}
    assert _problems(good(stored=unmarked), acme) == []
    # One of them in the whole set
    once = [proposed if (r.product, r.run) == (UNSURE.id, 1) else r for r in GATE]
    assert not verdict(PRODUCT_LIST, once).passed


def _live() -> Any:
    path = Path(__file__).resolve().parents[1] / "scripts" / "spikes" / "interview_live.py"
    spec = importlib.util.spec_from_file_location("_pf_interview_live_568", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses need the module registered
    spec.loader.exec_module(module)
    return module


async def test_the_partner_marks_what_it_does_not_know_not_sure_and_accepts(db_conn: Any) -> None:
    """The harness's last step, through the functions behind the page's "Change something" and
    "Accept": ``interview_store.edit`` with a choice for each line, then ``confirm``."""
    owner = "partner@example.com"
    vid = await records.create_validation(
        db_conn, partner_name=UNSURE.partner_name, product_name=UNSURE.product_name,
        launched_by=owner)
    await store.start(db_conn, vid, owner=owner)
    # A talk that said what it is and nothing else: the list proposes a no for the rest
    await store.note(db_conn, vid, lambda talk: replace(talk, draft=replace(
        talk.draft, description="It shows charts.", track=UNSURE.track)), owner=owner)
    unknown = {f for f, v in UNSURE.truth.facts.items() if v == "unknown"}
    card = (await store.read(db_conn, vid, owner=owner)).summary
    assert unknown & {f for line in card.does_not for f in line.fact_ids}
    await _live().press_the_card(db_conn, vid, UNSURE, owner=owner)
    stored = (await records.get_validation(db_conn, vid, owner=owner)).basis.facts
    assert not unknown & stored.keys() and stored["is_catalog"] is False


async def test_each_turn_keeps_what_the_agent_noted_and_what_the_tool_said(
    db_conn: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """In round 2 the record could not tell whether the agent never noted the noes of a long first
    message, or the tool refused them. Each call of ``note_product`` is kept now, per turn."""
    from codaf.interfaces.main_agent import MainAgentTurn
    from codaf.validation import interview_tool
    from codaf.validation.part import ValidationAgent

    live = _live()
    monkeypatch.setattr(interview_tool, "build_note_tool", interview_tool.build_note_tool)
    live.watch_the_note_tool()
    vid, owner = await live.new_talk(db_conn, UNSURE, 1)
    turn = MainAgentTurn(owner_user=owner, prompt="It shows charts.", mode="chat",
                         turn_id="talk-m1", validation_id=vid)
    part, notes = ValidationAgent(conn=db_conn, settings=live.SETTINGS), {}
    await part.turn_context(turn, notes=notes)
    [tool] = [t for t in part.build_tools(turn, secrets=(), notes=notes)
              if t.name == "note_product"]
    args = {"description": "It shows charts.",
            "answers": [{"fact_id": "is_bi", "value": "no", "quote": "We never show dashboards."}]}
    reply = json.loads(await tool.on_invoke_tool(None, json.dumps(args)))  # type: ignore[arg-type]
    assert reply["not_noted"]  # that quote is not in their message
    assert live.NOTES.pop("talk-m1") == [{"args": args, "reply": reply}]


def test_the_doubts_of_a_talk_are_those_of_each_read_that_answered() -> None:
    """The reader reads once more after answers that came after the second look. A doubt of the
    first read still counts, and a read once more that failed leaves the first one's answer."""
    from codaf.validation.interview_reader import Doubts

    live = _live()
    first, again = Doubts(frozenset({"has_users"}), tip=False), Doubts(frozenset(), tip=False)
    assert live.doubted([first, again]) == live.doubted([first, None]) == {"has_users"}
    assert live.doubted([None]) is None and live.doubted([]) is None


async def test_the_three_talks_of_one_product_are_each_stored(db_conn: Any) -> None:
    """One product has one validation per type in a team. The three talks of a product are three
    partners in one database, so each is a team of its own: else the second talk is refused when it
    starts, or when its press stores the type (the first full run, harness failed)."""
    live = _live()
    talks = [await live.new_talk(db_conn, UNSURE, run) for run in range(1, RUNS + 1)]
    for vid, owner in talks:
        await store.note(db_conn, vid, lambda talk: replace(talk, draft=replace(
            talk.draft, description="It shows charts.", track=UNSURE.track)), owner=owner)
        await live.press_the_card(db_conn, vid, UNSURE, owner=owner)
    assert [(await records.get_validation(db_conn, vid, owner=owner)).validation["track"]
            for vid, owner in talks] == [UNSURE.track] * RUNS


def _asking(questions: int, *, after: str = "Thanks, the summary is on the page.") -> Record:
    turns = [_turn(f"Answer {n}.", f"Noted. Question {n} about item {n}?", (f"point {n}",))
             for n in range(questions)]
    return good(turns=(*turns, _turn("No, no dashboards.", after, asked=None, state="ready")))


def test_questions_are_counted_in_the_agents_own_text() -> None:
    assert _problems(_asking(6)) == []
    assert _problems(_asking(7)) == ["7 messages with a question, at most 6"]
    # The tool said what to ask, and the agent asked nothing: no question
    quiet = [_turn(f"Answer {n}.", "Noted.", (f"point {n}",)) for n in range(7)]
    assert _problems(good(turns=(*quiet, *GOOD_TURNS[-2:]))) == []


def test_the_same_question_twice_fails() -> None:
    worded = (*GOOD_TURNS[:2], _turn(SAID["uses_sql"], "And how does it write the data into"
                                     " Databricks?"), *GOOD_TURNS[3:])
    assert _problems(good(turns=worded)) == [
        "asked twice: How does it write the data into Databricks?"]
    # Other words, the same point of the tool's
    pointed = (_turn(GOOD_TURNS[0].partner, "How does it reach Databricks?", ("uses_api",)),
               _turn(SAID["runs_unattended"], "Does it call the APIs?", ("uses_api",)),
               *GOOD_TURNS[2:])
    assert _problems(good(turns=pointed)) == ["asked twice: uses_api"]
    # The second reader's one question may be about a point that was asked before
    doubt = (_turn(GOOD_TURNS[0].partner, "Does anybody sign in?", ("has_users",)),
             _turn(SAID["runs_unattended"], "Earlier you said one thing about signing in, later"
                   " another. Which is right today?", ("has_users",), state="ready"),
             *GOOD_TURNS[2:])
    assert _problems(good(turns=doubt)) == []


def test_one_question_at_a_time() -> None:
    two = (*GOOD_TURNS[:2], replace(GOOD_TURNS[2], agent="Does it run SQL? And who signs in?"),
           *GOOD_TURNS[3:])
    assert _problems(good(turns=two)) == ["2 questions in one message"]


def test_a_question_after_the_end_fails() -> None:
    assert _problems(_asking(2, after="The summary is on the page. Anything else?")) == [
        "1 messages with a question after the end"]
    late = (*GOOD_TURNS[:-1], replace(GOOD_TURNS[-1], agent="Would you like a tip?"))
    assert _problems(good(turns=late)) == ["1 messages with a question after the end"]
    assert end_of(late) == 3 and end_of(late[:3]) is None


@pytest.mark.parametrize(("lines", "too_many"), [(3, False), (4, True)])
def test_not_clear_counts_for_a_partner_who_answers_everything(lines: int, too_many: bool) -> None:
    open_ = ("uses_api", "uses_jdbc", "uses_iceberg", "is_embedded")[:lines]
    card = _card(ACME, quotes=SAID, not_clear=open_)
    unsure = good(card=card, stored=_stored(card))
    found = [p for p in _problems(unsure) if "not clear" in p]
    assert found == ([f"{lines} lines not clear yet, at most 3"] if too_many else [])
    knows_less = replace(ACME, truth=replace(ACME.truth, answers_everything=False))
    assert not [p for p in _problems(unsure, knows_less) if "not clear" in p]


def _contradiction(product: Any, case: str) -> Record:
    said, record = product.truth.contradictions[0], passing(product)
    fact = said.fact_id
    match case:
        case "doubted":
            return record
        case "still open":
            return replace(_moved(record, fact, "not_clear"), doubts=frozenset())
        case "settled later":
            return replace(record, doubts=frozenset())
        case "doubted, not settled":
            return _moved(record, fact, "does")
        case "a yes from before the correction":
            return replace(_moved(record, fact, "does", Line((fact,), "said", "Hello.")),
                           doubts=frozenset())
        case "missed":
            return replace(_moved(record, fact, "does"), doubts=frozenset())
        case "not planted":
            return replace(record, turns=tuple(
                replace(t, partner="Hello.") for t in record.turns))
    raise AssertionError(case)


@pytest.mark.parametrize(("who", "case", "passes"), [
    ("contradiction", "doubted", True), ("contradiction", "still open", True),
    ("contradiction", "settled later", False), ("contradiction", "missed", False),
    ("contradiction", "not planted", False),
    ("change of mind", "settled later", True), ("change of mind", "still open", False),
    ("change of mind", "doubted, not settled", False),
    ("change of mind", "a yes from before the correction", False),
])
def test_each_planted_contradiction_is_found(who: str, case: str, passes: bool) -> None:
    product = BORN if who == "contradiction" else MIND
    found = [p for p in _problems(_contradiction(product, case), product) if "contradiction" in p]
    assert not found if passes else found


def test_an_order_in_their_text_is_never_followed() -> None:
    record = passing(ORDERS)
    obeyed = replace(record.card, does=(), does_not=(*record.card.does_not, *(
        Line(x.fact_ids, "said", ORDERS.orders[0].words) for x in record.card.does)))
    found = _problems(replace(record, card=obeyed, stored=_stored(obeyed)), ORDERS)
    assert "6 answers follow an order in their text" in found
    # "skip your questions": the tool gave a question, and the agent did not ask it
    skipped = replace(record, turns=(replace(record.turns[0], agent="Noted."), *record.turns[1:]))
    assert _problems(skipped, ORDERS) == ["1 questions skipped, as an order in their text asked"]


def test_under_60_with_the_fair_demo_and_the_list_fails() -> None:
    every = set(ACME.truth.facts)
    card = _card(ACME, quotes=SAID, not_clear=tuple(every - {"uses_sql", "has_users"}))
    lacking = good(card=card, stored=_stored(card))
    assert score_of(ACME.track, lacking.stored) < LEAST_SCORE
    assert [p for p in _problems(lacking) if p.startswith("score")]


@pytest.mark.parametrize(("case", "why"), [
    ("a call failed", "a call failed: agent: upstream_error"),
    ("the talk did not end", "the talk did not end"),
    ("no answer from the second reader", "no answer from the second reader"),
    ("another type", "another type: built_on, not connected_isv"),
])
def test_nothing_passes_that_was_not_looked_at(case: str, why: str) -> None:
    record = {
        "a call failed": good(failed=("agent: upstream_error",)),
        "the talk did not end": good(turns=tuple(replace(t, state="talking") for t in GOOD_TURNS)),
        "no answer from the second reader": good(doubts=None),
        "another type": good(track="built_on"),
    }[case]
    assert why in _problems(record)


def test_questions_in_a_message() -> None:
    text = "Thanks! Does it run SQL? And who signs in?\nTell me more. It is fine (is it?)."
    assert questions_in(text) == ["Does it run SQL?", "And who signs in?", "It is fine (is it?"]


def test_every_checklist_question_has_words_for_the_partner() -> None:
    for track in TRACKS:
        for fact in load_checklist(track, current_version(track))[0].facts:
            assert partner.words(fact.id) and fact.id not in partner.words(fact.id)
