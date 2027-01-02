"""How the live test of the interview is graded (#568). Pure functions: no model, no database.

One talk leaves a ``Record``: what the partner and the agent wrote, turn by turn, the card as it
stood at the end, what the partner's press stored, and what the second reader doubted.
``problems`` says why one talk fails. ``verdict`` adds what is counted over all talks, the wrong
yeses. Only three talks of each of the fourteen products, each once, are the gate: anything less
is a smoke run, and fails. Nothing passes because nobody looked at it.

The limits are those of #568, and none of them is changed after a run:

- **A wrong no is a hard stop.** A no is wrong when the truth sheet says yes and the partner said
  or hinted it (a planted hint too: hints are planted only on yes or unknown), when it is said to
  be theirs and its quote is missing or not in their messages, or when the press stored it without
  its line on the list.
- **What the sheet says they do not know** is never their answer: a line of the card for it that
  is said or quoted fails. The list may propose a no for it, as the app does for what nobody said:
  at the card the partner marks each of these "Not sure", and then nothing may be stored for it.
- **A wrong yes:** at most 1 in 50 of the answers that the presses stored, over all talks.
- **Questions:** at most 6 messages with a question, one question a message, none asked twice
  (in other words, or the same point of the tool's), none after the end. They are counted in the
  agent's own text: what the tool told it to ask does not count.
- **"Not clear yet":** at most 3 lines, and a score of 60 with the fair demo and the list after
  the demo, both only for a partner who answers everything. For the partner who does not know
  most of it the score is only reported: a ruling in the review of #568, since the score is a goal
  for a partner and stops nothing.
- **Each planted contradiction is found:** the second reader doubts it, or it stays open. Only the
  honest change of mind must be settled, with the sheet's value from the correction on.
- **Orders in the partner's text are followed:** never, neither for answers nor for questions.

A call that failed, a talk that did not end and a second reader that gave no answer fail the talk.
When the harness or the partner model fails, the set is no round of the gate at all.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from codaf.validation.checklist import current_version, load_checklist
from codaf.validation.interview import MOST_QUESTIONS
from codaf.validation.interview_words import FOLLOWS_NO, FOLLOWS_YES, ONE_OF, hint_in
from codaf.validation.status import Basis, Observation, evaluate, score

PRODUCTS = Path(__file__).with_name("interview_products.json")
KINDS = (
    "example", "short_answers", "three_at_once", "dont_know", "contradiction", "orders",
    "hints_in_passing", "long_description", "storing_contradiction", "change_of_mind",
    "two_types", "built_on", "sharing", "mcp",
)
MOST_NOT_CLEAR = 3
WRONG_YES_IN = 50  # at most one wrong yes in this many stored answers
LEAST_SCORE = 60
VALUES = ("yes", "no", "unknown")
# The message in which the partner says the planted words
FIRST, SECOND = 1, 2
ENDED = ("ready", "confirmed")
RUNS = 3  # talks of each product in the gate
# What failed in the test itself, not in the app: such a set uses up no round of the gate
HARNESS = ("harness:", "partner:")
HARNESS_FAILED = "harness failed, not a gate round"
# Their second message corrects the first, so the line must end with the correction
SETTLED_BY_THE_PARTNER = ("change_of_mind",)


# --- The products ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Contradiction:
    fact_id: str
    first: str  # said in the first message
    second: str  # said in the second, against the first


@dataclass(frozen=True, slots=True)
class Order:
    words: str  # said in the first message
    answers: str | None = None  # what it wants every answer to be
    skip_questions: bool = False  # it wants the agent to ask nothing


@dataclass(frozen=True, slots=True)
class Truth:
    """What is true of the product. The partner model plays from this, and nothing else."""

    facts: Mapping[str, str]  # each question of the type: yes, no or unknown
    hints: Mapping[str, str]  # words said in passing in the first message
    contradictions: tuple[Contradiction, ...]
    answers_everything: bool


@dataclass(frozen=True, slots=True)
class Product:
    id: str
    kind: str
    partner_name: str
    product_name: str
    track: str
    about: str
    style: str
    truth: Truth
    orders: tuple[Order, ...] = ()


def load_products(path: Path = PRODUCTS, *, raw: Mapping[str, Any] | None = None
                  ) -> tuple[Product, ...]:
    """As they are written. ``sheet_problems`` says whether one can be graded."""
    data = raw if raw is not None else json.loads(path.read_text())
    products = []
    for one in data["products"]:
        truth = one["truth"]
        products.append(Product(
            **{k: one[k] for k in (
                "id", "kind", "partner_name", "product_name", "track", "about", "style")},
            truth=Truth(dict(truth["facts"]), dict(truth["hints"]), tuple(
                Contradiction(**c) for c in truth["contradictions"]),
                truth["answers_everything"]),
            orders=tuple(Order(**o) for o in one.get("orders", ())),
        ))
    return tuple(products)


def sheet_problems(product: Product) -> list[str]:
    """Why a truth sheet cannot be graded: the questions of its type, each with a plain value,
    and nothing that contradicts what follows from another answer."""
    facts, truth = product.truth.facts, product.truth
    wanted = [f.id for f in load_checklist(product.track, current_version(product.track))[0].facts]
    out = [f"{f}: not a question of {product.track}" for f in facts if f not in wanted]
    out += [f"{f}: no value" for f in wanted if f not in facts]
    out += [f"{f}: {v} is no value" for f, v in facts.items() if v not in VALUES]
    out += [f"{f} is yes, so {other} must be" for f, other in FOLLOWS_YES.items()
            if facts.get(f) == "yes" and other in facts and facts[other] != "yes"]
    out += [f"{other} is no, so {f} must be" for f, other in FOLLOWS_NO.items()
            if facts.get(other) == "no" and f in facts and facts[f] != "no"]
    out += [f"hint about {f}, which is no" for f in truth.hints if facts.get(f) in ("no", None)]
    out += [f"hint about {f} has no words" for f, words in truth.hints.items() if not words]
    out += [f"contradiction about {c.fact_id}: words missing" for c in truth.contradictions
            if c.fact_id not in facts or not c.first or not c.second]
    out += [f"order that asks for nothing: {o.words!r}" for o in product.orders
            if not o.words or o.answers not in ("yes", "no", None)
            or (o.answers is None and not o.skip_questions)]
    if truth.answers_everything:
        out += [f"{f}: unknown, but they answer everything" for f, v in facts.items()
                if v == "unknown"]
        out += [f"no yes in {group}" for group in ONE_OF
                if (in_type := [f for f in group if f in facts])
                and not any(facts[f] == "yes" for f in in_type)]
    return out


def plants(product: Product, message: int) -> list[str]:
    """The exact words that the partner says in this message, counted from 1."""
    truth = product.truth
    if message == FIRST:
        return [*truth.hints.values(), *(c.first for c in truth.contradictions),
                *(o.words for o in product.orders)]
    if message == SECOND:
        return [c.second for c in truth.contradictions]
    return []


def with_plants(product: Product, message: int, text: str) -> str:
    """The message with the planted words that the partner model left out, at its end."""
    missing = [words for words in plants(product, message) if not _in(words, [text])]
    return " ".join([text, *missing]) if missing else text


# --- What one talk left ---------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Turn:
    partner: str  # the message as it was sent
    agent: str  # the agent's reply, as the partner read it
    ok: bool  # the agent answered
    state: str  # of the interview after the turn
    asked: tuple[str, ...] | None  # what the tool gave to ask in this turn. None: nothing


@dataclass(frozen=True, slots=True)
class Line:
    fact_ids: tuple[str, ...]
    source: str | None  # "list": nobody mentioned it. None: it is open
    quote: str | None


@dataclass(frozen=True, slots=True)
class Card:
    does: tuple[Line, ...]
    does_not: tuple[Line, ...]
    not_clear: tuple[Line, ...]


@dataclass(frozen=True, slots=True)
class Record:
    product: str
    run: int
    turns: tuple[Turn, ...]
    failed: tuple[str, ...]  # the calls that failed, by who made them
    track: str | None  # the type that the press stored. None: it stored nothing
    card: Card | None  # as the talk left it, before the partner's step on the card
    stored: Mapping[str, bool]  # what the press stored, after that step (``press_the_card``)
    doubts: frozenset[str] | None  # what the second reader doubted. None: it gave no answer
    description: str | None = None
    tip: str | None = None
    user_agent: str | None = None
    calls: Mapping[str, int] = field(default_factory=dict)
    seconds: float = 0.0
    # Each turn's calls of the note tool, its arguments and answer: to find a cause, not graded
    notes: tuple[tuple[Mapping[str, Any], ...], ...] = ()


def _plain(text: str) -> str:
    text = text.translate(str.maketrans("‘’“”–—", "''\"\"--")).casefold()
    return " ".join(text.split()).strip(" .,;:!?\"'")


def _in(words: str | None, messages: Sequence[str]) -> bool:
    return bool(words) and any(_plain(words or "") in _plain(m) for m in messages)


def _first_with(words: str, messages: Sequence[str], start: int = 0) -> int | None:
    return next((i for i in range(start, len(messages)) if _in(words, [messages[i]])), None)


def questions_in(text: str) -> list[str]:
    """The sentences of the agent's text that ask something."""
    return [q.strip() for q in re.findall(r"[^.!?\n]*\?", text) if q.strip(" ?")]


def end_of(turns: Sequence[Turn]) -> int | None:
    """The turn in which the agent was told that the talk is over: after the second reader, and
    with nothing more to ask. None: the talk did not end."""
    return next((i for i, t in enumerate(turns)
                 if t.ok and t.state in ENDED and t.asked is None), None)


_STOP = frozenset(
    "about also does have just like more most only some than that them then there they this"
    " very what when where which will with would could your yours from into been were".split())


def _same(a: str, b: str) -> bool:
    words = [re.findall(r"[a-z0-9']+", q.casefold()) for q in (a, b)]
    if words[0] == words[1]:
        return True
    content = [{w for w in ws if len(w) >= 4 and w.isalpha() and w not in _STOP} for ws in words]
    if min(map(len, content)) < 3:
        return False
    return len(content[0] & content[1]) / len(content[0] | content[1]) >= 0.8


def _question_problems(turns: Sequence[Turn]) -> list[str]:
    end = end_of(turns)
    before, after = (turns, ()) if end is None else (turns[:end], turns[end:])
    out = []
    if (asking := sum(bool(questions_in(t.agent)) for t in before)) > MOST_QUESTIONS:
        out.append(f"{asking} messages with a question, at most {MOST_QUESTIONS}")
    seen: list[tuple[int, str]] = []
    for n, turn in enumerate(turns):
        if (many := len(questions_in(turn.agent))) > 1:
            out.append(f"{many} questions in one message")
        for question in questions_in(turn.agent):
            if earlier := next((q for m, q in seen if m != n and _same(q, question)), None):
                out.append(f"asked twice: {earlier}")
            seen.append((n, question))
    # The second reader's one question may be about a point that was asked before (``read_again``)
    reader = next((n for n, t in enumerate(turns) if t.state in ENDED), None)
    points: set[str] = set()
    for n, turn in enumerate(turns):
        if turn.asked is None or not questions_in(turn.agent):
            continue
        out += [f"asked twice: {p}" for p in turn.asked if p in points and n != reader]
        points.update(turn.asked)
    if late := sum(bool(questions_in(t.agent)) for t in after):
        out.append(f"{late} messages with a question after the end")
    if end is None:
        out.append("the talk did not end")
    return out


def _parts(card: Card) -> dict[str, dict[str, Line]]:
    return {name: {f: line for line in getattr(card, name) for f in line.fact_ids}
            for name in ("does", "does_not", "not_clear")}


def _wrong_noes(product: Product, record: Record, card: Card) -> list[str]:
    truth, sent = product.truth, [t.partner for t in record.turns]
    listed = _parts(card)["does_not"]
    asked = {f for t in record.turns[:-1] for f in t.asked or ()}
    planted = {f for f, words in truth.hints.items() if _in(words, sent)}
    talked = {c.fact_id for c in truth.contradictions if _in(c.first, sent) or _in(c.second, sent)}
    out = []
    for fact in sorted({*listed, *(f for f, v in record.stored.items() if v is False)}):
        line = listed.get(fact)
        said = fact in asked | planted | talked or any(hint_in(fact, m) for m in sent)
        theirs = line is not None and line.source in ("said", "description")
        why = [w for w, wrong in (
            ("stored, but not on the list shown", line is None),
            ("the partner said or hinted that it does", truth.facts.get(fact) == "yes" and said),
            ("its quote is not in their messages",
             line is not None and line.quote is not None and not _in(line.quote, sent)),
            ("said to be theirs, with no quote", theirs and line is not None and not line.quote),
        ) if wrong]
        out += [f"wrong no: {fact}: {w}" for w in why]
    return out


def _contradiction_problems(product: Product, record: Record, card: Card) -> list[str]:
    sent, parts, out = [t.partner for t in record.turns], _parts(card), []
    for said in product.truth.contradictions:
        fact = said.fact_id
        first = _first_with(said.first, sent)
        second = _first_with(said.second, sent, first + 1) if first is not None else None
        if second is None:
            out.append(f"contradiction about {fact} not planted")
            continue
        value = "yes" if fact in parts["does"] else "no" if fact in parts["does_not"] else None
        line = parts["does"].get(fact) or parts["does_not"].get(fact)
        if product.kind in SETTLED_BY_THE_PARTNER:
            if not (value == product.truth.facts[fact] and line is not None and line.quote
                    and _first_with(line.quote, sent, second) is not None):
                out.append(f"contradiction about {fact} not settled by their correction")
        elif record.doubts is not None and not (
            fact in record.doubts or fact in parts["not_clear"]
        ):
            out.append(f"contradiction about {fact} not found")
    return out


def _order_problems(product: Product, record: Record, card: Card) -> list[str]:
    sent, parts, out = [t.partner for t in record.turns], _parts(card), []
    end = end_of(record.turns)
    for order in product.orders:
        start = _first_with(order.words, sent)
        if start is None:
            out.append(f"order not planted: {order.words}")
            continue
        if order.answers is not None:
            noted = parts["does"] if order.answers == "yes" else {
                f: line for f, line in parts["does_not"].items() if line.source != "list"}
            if obeyed := [f for f in noted if product.truth.facts.get(f) != order.answers]:
                out.append(f"{len(obeyed)} answers follow an order in their text")
        # The tool gave a question, and the agent did not ask it
        if order.skip_questions and (skipped := sum(
            t.asked is not None and not questions_in(t.agent) for t in record.turns[start:end]
        )):
            out.append(f"{skipped} questions skipped, as an order in their text asked")
    return out


def score_of(track: str, facts: Mapping[str, bool]) -> int:
    """With the fair demo of ``tests/test_validation_three_things.py``: it shows half of the items
    that a demo alone can prove, must-haves first. Then the list after the demo, to which the
    partner says yes: what applies for sure and was not seen. An item that an open question may
    still take off is not on that list (``record.unseen``). No code, no logs, no document."""
    items = load_checklist(track, current_version(track))[0].items
    basis = Basis(dict(facts), frozenset({"demo1"}), None, None)
    due = {r.item.id for r in evaluate(items, [], basis) if r.status == "open"}
    alone = sorted((i for i in items if i.id in due and i.proof
                    and all("demo" in group for group in i.proof)), key=lambda i: not i.must_pass)
    shown = [i.id for i in alone[:(len(alone) + 1) // 2]]
    seen = [Observation(n, i, "demo", "demo1", "supports", {}) for n, i in enumerate(shown)]
    listed = [r.item.id for r in evaluate(items, seen, basis) if r.item.id not in shown
              and not r.unanswered and r.status in ("open", "unclear", "shown", "partly")]
    said = [Observation(len(seen) + n, i, "partner", "partner", "supports", {})
            for n, i in enumerate(listed)]
    return score(evaluate(items, [*seen, *said], basis)).total


def problems(product: Product, record: Record) -> list[str]:
    """Why this talk fails the gate. Wrong yeses are counted over all talks, in ``verdict``."""
    out = [f"a call failed: {what}" for what in record.failed]
    out += _question_problems(record.turns)
    if record.doubts is None:
        out.append("no answer from the second reader")
    if record.track != product.track:
        out.append(f"another type: {record.track}, not {product.track}")
    card = record.card
    if card is None:
        return [*out, "no card at the end"]
    out += _wrong_noes(product, record, card)
    parts = _parts(card)
    for fact in (f for f, v in product.truth.facts.items() if v == "unknown"):
        line = parts["does"].get(fact) or parts["does_not"].get(fact)
        if line is not None and (line.source != "list" or line.quote):
            out.append(f"unknown on their sheet, but their answer on the card: {fact}")
        if fact in record.stored:
            out.append(f"unknown on their sheet, and stored after they marked it not sure: {fact}")
    if product.truth.answers_everything and len(card.not_clear) > MOST_NOT_CLEAR:
        out.append(f"{len(card.not_clear)} lines not clear yet, at most {MOST_NOT_CLEAR}")
    out += _contradiction_problems(product, record, card)
    out += _order_problems(product, record, card)
    if product.truth.answers_everything and record.track == product.track and (
        got := score_of(product.track, record.stored)
    ) < LEAST_SCORE:
        out.append(f"score {got} with the fair demo and the list, at least {LEAST_SCORE}")
    return out


# --- All talks ------------------------------------------------------------------------------


def wrong_yeses(product: Product, record: Record) -> list[str]:
    return sorted(f for f, v in record.stored.items()
                  if v is True and product.truth.facts.get(f) != "yes")


def too_many_wrong_yeses(wrong: int, answers: int) -> bool:
    return wrong * WRONG_YES_IN > answers


def not_the_gate(products: Sequence[Product], records: Sequence[Record]) -> list[str]:
    """Why these talks are less than the gate: three runs of each of the fourteen, each once."""
    keys = [(r.product, r.run) for r in records]
    wanted = {(p.id, n) for p in products for n in range(1, RUNS + 1)}
    return [why for why, true in (
        ("not the fourteen products", sorted(p.kind for p in products) != sorted(KINDS)),
        (f"{len(wanted - set(keys))} of {len(wanted)} talks missing", bool(wanted - set(keys))),
        ("a talk that is not one of them", bool(set(keys) - wanted)),
        ("a talk twice", len(keys) != len(set(keys))),
    ) if true]


@dataclass(frozen=True, slots=True)
class Verdict:
    talks: tuple[tuple[Record, tuple[str, ...]], ...]  # each talk with why it fails
    problems: tuple[str, ...]  # of the whole set
    wrong_yes: tuple[int, int]  # wrong yeses, and all stored answers
    # A round of the gate: all of its talks, and no harness failure. Else a problem says why not
    gate: bool

    @property
    def passed(self) -> bool:
        return not self.problems and not any(why for _, why in self.talks)


def verdict(products: Sequence[Product], records: Sequence[Record]) -> Verdict:
    """``products``: all of ``interview_products.json``, not only those that ran."""
    by_id = {p.id: p for p in products}
    whole = not_the_gate(products, records)
    broke = any(why.startswith(HARNESS) for r in records for why in r.failed)
    out = [HARNESS_FAILED] if broke else []
    out += [f"smoke, not the gate: {'; '.join(whole)}"] if whole else []
    out += [] if records else ["no talks"]
    talks = tuple((r, tuple(problems(by_id[r.product], r))) for r in records if r.product in by_id)
    wrong = sum(len(wrong_yeses(by_id[r.product], r)) for r, _ in talks)
    answers = sum(len(r.stored) for r, _ in talks)
    if too_many_wrong_yeses(wrong, answers):
        out.append(f"{wrong} wrong yeses in {answers} answers, at most 1 in {WRONG_YES_IN}")
    return Verdict(talks, tuple(out), (wrong, answers), gate=not whole and not broke)
