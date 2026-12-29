"""The bookkeeping of the interview (#568). Pure functions: no database, no model, no clock.

The agent words the questions and reads the answers. What counts is decided here: whose words are
good enough for a yes or a no, what goes on the list that the partner confirms, what is asked
next, and when the talk is over. A draft counts for nothing until the partner confirms it.

A wrong "no" silently takes a requirement away, so in doubt a point stays open.
"""

from __future__ import annotations

import re
from bisect import bisect_left, bisect_right
from collections.abc import Collection, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any, Literal

from codaf.validation.checklist import Checklist
from codaf.validation.file_checks import TAKEN_OUT, without_secrets
from codaf.validation.interview_noes import denies, is_plain_no, names_it, only_others, with_we
from codaf.validation.interview_words import (
    FOLLOWS_NO,
    FOLLOWS_YES,
    LIST_GROUPS,
    LIST_WORDS,
    ONE_OF,
    half_no,
    hint_in,
    no_or_unknown,
    plain,
)
from codaf.validation.log_checks import CHECKS

Row = Mapping[str, Any]
Value = Literal["yes", "no", "unclear"]
Source = Literal["said", "description", "demo", "card", "stored"]
# With the type and the User-Agent, after the partner's first message
MOST_QUESTIONS = 6
# What ``next_question`` gives besides fact ids
TYPE = "type"
USER_AGENT = "user_agent"


@dataclass(frozen=True, slots=True)
class Answer:
    value: Value
    source: Source
    quote: str | None  # masked
    file_id: str | None  # the clip, for what the demo shows
    at_s: float | None
    heard_at: str


@dataclass(frozen=True, slots=True)
class Draft:
    partner_name: str | None = None
    product_name: str | None = None
    # The agent's text, or the partner's after an edit. Never a source for a quote: see ``Talk``
    description: str | None = None
    track: str | None = None
    track_quote: str | None = None
    user_agent: str | None = None
    tip: str | None = None
    answers: Mapping[str, Answer] = field(default_factory=dict)
    # Asked, or "not clear yet", but never on the list. The words, or "" when there are none
    hints: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class Heard:
    """A message of the partner's."""

    turn_id: str
    text: str


@dataclass(frozen=True, slots=True)
class Asked:
    """What the agent asked about at the end of a turn: what ``next_question`` gave."""

    turn_id: str
    about: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Talk:
    draft: Draft = field(default_factory=Draft)
    heard: tuple[Heard, ...] = ()
    asked: tuple[Asked, ...] = ()
    # The description that the partner wrote or confirmed. The agent's draft of one does not belong
    # here: the agent could then quote itself
    described: str | None = None


@dataclass(frozen=True, slots=True)
class Given:
    """An answer as the agent read it."""

    fact_id: str
    value: Literal["yes", "no", "unsure"]
    quote: str
    point_id: str | None = None  # the moment of the demo that the quote is from


@dataclass(frozen=True, slots=True)
class Refused:
    fact_id: str
    code: Literal["unknown", "not_said", "not_about_this", "only_maybe"]


@dataclass(frozen=True, slots=True)
class Line:
    """One line of the summary."""

    fact_ids: tuple[str, ...]
    words: str
    group: str
    source: Source | Literal["list"] | None  # "list": nobody mentioned it. None: it is open
    quote: str | None = None
    file_id: str | None = None
    at_s: float | None = None


@dataclass(frozen=True, slots=True)
class Summary:
    """Every question of the checklist stands in exactly one of the three. What a confirmation
    stores is what stands here, also what only follows from another answer."""

    does: tuple[Line, ...]
    does_not: tuple[Line, ...]  # every "no" that would be stored
    not_clear: tuple[Line, ...]  # must-haves first
    missing: tuple[str, ...]  # "description", "type"


# --- Whose words count ---------------------------------------------------------------------------

_SENTENCE_END = re.compile(
    r"(?<!\be\.g)(?<!\bi\.e)(?<!\betc)(?<!\bvs)(?<!\bincl)"
    r"(?:[.!;]+|\?(?! (?:no|nope|never)\b))\s|\n"  # "Genie? No." is one
)
_EDGES = " \n.,;:!?\"'-"


@dataclass(frozen=True, slots=True)
class _Found:
    source: Source
    message: tuple[str, ...]  # all sentences of the text
    quoted: tuple[int, ...]  # which of them the quote touches
    answers: frozenset[str] = frozenset()  # what the question just before was about
    file_id: str | None = None
    at_s: float | None = None

    @property
    def sentences(self) -> list[str]:
        return [self.message[i] for i in self.quoted]


def _readable(text: str | None) -> str:
    return plain(without_secrets(text) or "")


def _sentences(text: str) -> list[tuple[int, int]]:
    ends = [m.end() for m in _SENTENCE_END.finditer(text)]
    spans = zip([0, *ends], [*ends, len(text)], strict=True)
    return [(a, b) for a, b in spans if text[a:b].strip()]


def _judged(text: str) -> str:
    """The words that stand for a token say nothing about the product."""
    return text.replace(plain(TAKEN_OUT), "").strip()


def _find(quote: str, text: str) -> tuple[tuple[str, ...], tuple[int, ...]] | None:
    """The sentences of ``text`` (from ``_readable``), and which of them have the quote."""
    words = _readable(quote).strip(_EDGES).split()
    if not words:
        return None
    found = re.compile(r"(?<!\w)" + r"\s".join(map(re.escape, words)) + r"(?!\w)")
    spans = [m.span() for m in found.finditer(text)]
    if not spans:
        return None
    sentences = _sentences(text)
    starts = [a for a, _ in sentences]
    quoted = {
        i for x, y in spans for i in range(bisect_right(starts, x) - 1, bisect_left(starts, y))}
    return (
        tuple(_judged(text[a:b]) for a, b in sentences),
        tuple(sorted(quoted)),
    )


def _places(talk: Talk, turn_id: str) -> Iterator[tuple[Source, str, frozenset[str]]]:
    """The partner's own texts, the newest first, each with what it answers. Messages that came
    after this turn are for the next one."""
    turns = [h.turn_id for h in talk.heard]
    upto = len(turns) - turns[::-1].index(turn_id) if turn_id in turns else len(turns)
    asked = {a.turn_id: frozenset(a.about) for a in talk.asked}
    for i in range(upto - 1, -1, -1):
        # A turn asks after its message. So this one answers what the turn before it asked
        just_before = asked.get(turns[i - 1], frozenset()) if i else frozenset()
        yield "said", _readable(talk.heard[i].text), just_before
    yield "description", _readable(talk.described), frozenset()


def _in_the_moment(given: Given, points: Sequence[Row]) -> _Found | None:
    for point in points:
        if point["point_id"] != given.point_id:
            continue
        if point["state"] == "dismissed" or point["clip_withdrawn"]:
            return None
        for name in ("title", "detail", "evidence_text"):
            if hit := _find(given.quote, _readable(point[name])):
                return _Found("demo", *hit, file_id=point["file_id"], at_s=point["start_s"])
    return None


def _why_not(given: Given, found: _Found | None, names: Sequence[str | None]) -> str | None:
    """The code of ``Refused``, or None: it counts."""
    fact = given.fact_id
    # What a demo does not show can still be there
    if found is None or (found.source == "demo" and given.value != "yes"):
        return "not_said"
    answers_it = fact in found.answers
    if given.value == "no":
        message = [with_we(s, names) for s in found.message]
        if is_plain_no(fact, message, found.quoted, asked=answers_it):
            return None
        about = answers_it or any(names_it(fact, s) for s in found.sentences)
        half = any(half_no(s, fact) for s in found.sentences)
        return "only_maybe" if about and half else "not_about_this"
    if given.value == "yes":
        if answers_it:
            no_yes = any(denies(fact, s) or no_or_unknown(s) for s in found.sentences)
        else:
            no_yes = any(half_no(s, fact) for s in found.sentences)
        return "only_maybe" if no_yes else None
    return None


def _speaks_of(fact: str, text: str, names: Sequence[str | None]) -> bool:
    """It is about this, and is not only a plain no to it."""
    found = [with_we(_judged(text[a:b]), names) for a, b in _sentences(text)]
    return any(names_it(fact, s) and not denies(fact, s) for s in found)


def _is_the_partners(answer: Answer) -> bool:
    """They said or chose it. An "unclear" without their words is only a doubt."""
    doubt = answer.value == "unclear" and answer.source == "said" and answer.quote is None
    return answer.source != "demo" and not doubt


def _names_others(fact: str, found: _Found, names: Sequence[str | None]) -> bool:
    """Asked about several things, the whole reply is plainly about the others."""
    message = [with_we(s, names) for s in found.message]
    return only_others(fact, message) and any(
        names_it(f, s) for f in found.answers - {fact} for s in message)


def take(
    talk: Talk, given: Sequence[Given], *, points: Sequence[Row], turn_id: str, at: str
) -> tuple[Draft, tuple[Refused, ...]]:
    """The draft with the answers that hold, and why each of the others does not.

    ``points`` are the demo's moments, each with ``clip_withdrawn`` (``record.clip_withdrawn``).
    A refused answer becomes a hint, so it is asked or stays open. A stored "no" does not stand
    either when the partner now says maybe, or speaks of it again in words that were not found.
    """
    before = talk.draft.answers
    answers, hints = dict(before), dict(talk.draft.hints)
    places = list(_places(talk, turn_id))
    names = (talk.draft.product_name, talk.draft.partner_name)
    now = places[0][1]
    # For each answer of this call how old its words are, 0 for this turn's own message. The
    # partner is believed: their words win over the demo
    ages: dict[str, tuple[int, int]] = {}
    refused: list[Refused] = []
    for one in given:
        fact = one.fact_id
        if fact not in LIST_WORDS:
            refused.append(Refused(fact, "unknown"))
            continue
        if one.point_id is not None:
            if fact in before and _is_the_partners(before[fact]):
                continue
            age, found = len(places), _in_the_moment(one, points)  # behind all their words
        else:
            age, found = next(
                ((i, _Found(source, *hit, answers=about))
                 for i, (source, text, about) in enumerate(places)
                 if (hit := _find(one.quote, text))), (0, None))
            if found and age and fact in before and before[fact].source != "demo":
                continue  # the agent sent an old note again
        quote = (without_secrets(one.quote) or "").strip()
        code = _why_not(one, found, names)
        if code is None:
            value: Value = "unclear" if one.value == "unsure" else one.value
            # The newest words win, whatever the order of the notes. In the same words a no is last
            rank = age, ("unclear", "yes", "no").index(value)
            if fact not in ages or rank <= ages[fact]:
                ages[fact] = rank
                answers[fact] = Answer(value, found.source, quote, found.file_id, found.at_s, at)
                hints.pop(fact, None)
            continue
        refused.append(Refused(fact, code))
        if fact in ages:
            continue
        if fact in answers and answers[fact].value == "no":
            if code == "only_maybe":
                del answers[fact]
            elif _speaks_of(fact, now, names):
                answers[fact] = Answer("unclear", "said", None, None, None, at)
        if one.value == "no" and code == "not_about_this" and _names_others(fact, found, names):
            continue  # "Only SQL": the partner confirms the others in the list
        if fact not in answers:
            hints[fact] = quote if found else ""  # never words that nobody said
    return replace(talk.draft, answers=answers, hints=hints), tuple(refused)


# --- The summary, and what is asked next ---------------------------------------------------------

_GROUP_OF = {fact: group for group, facts in LIST_GROUPS.items() for fact in facts}


@dataclass(frozen=True, slots=True)
class _Books:
    facts: tuple[str, ...]  # in the order of the checklist
    answers: Mapping[str, Answer]  # with what follows from a yes
    open: frozenset[str]  # no answer, and it cannot go on the list either
    undecided: tuple[tuple[str, ...], ...]  # the groups of ``ONE_OF`` without a yes


def _books(talk: Talk, checklist: Checklist | None) -> _Books:
    draft = talk.draft
    # Without a type nobody knows which questions there are: only what was said shows
    facts = tuple(f.id for f in checklist.facts) if checklist else tuple(
        f for f in LIST_WORDS if f in draft.answers)
    answers = {f: a for f, a in draft.answers.items() if f in facts}
    for fact, other in FOLLOWS_YES.items():
        if other in facts and fact in answers and answers[fact].value == "yes":
            answers.setdefault(other, answers[fact])
    undecided = tuple(
        group for one_of in ONE_OF if (group := tuple(f for f in one_of if f in facts))
        and not any(f in answers and answers[f].value == "yes" for f in group))
    texts = [*(h.text for h in talk.heard), talk.described or "", draft.description or ""]
    waiting = {
        f for f in facts if f not in answers and (
            f in draft.hints or any(f in group for group in undecided)
            or any(hint_in(f, text) for text in texts))
    }
    # While it is open whether they use JDBC, nobody can say that there is no SQL
    waiting |= {
        other for fact, other in FOLLOWS_YES.items() if other in facts and other not in answers
        and (fact in waiting or (fact in answers and answers[fact].value == "unclear"))
    }
    return _Books(facts, answers, frozenset(waiting), undecided)


def _rank(about: Collection[str], checklist: Checklist, facts: Sequence[str]) -> tuple[int, ...]:
    """Lowest first: settles the most must-haves, then the most items, then checklist order."""
    behind = [i for i in checklist.items if not set(about).isdisjoint(i.applies_when)]
    return -sum(i.must_pass for i in behind), -len(behind), min(facts.index(f) for f in about)


def _line(facts: tuple[str, ...], answer: Answer | None, source: Literal["list"] | None) -> Line:
    first, *more = (LIST_WORDS[f] for f in facts)
    words = ", or ".join([first, *(w[0].lower() + w[1:] for w in more)])
    group = _GROUP_OF[facts[0]]
    if answer is None:
        return Line(facts, words, group, source)
    return Line(
        facts, words, group, answer.source, answer.quote, answer.file_id, answer.at_s)


def summary(talk: Talk, checklist: Checklist | None) -> Summary:
    """What the partner is asked to confirm. ``checklist`` is that of the draft's type."""
    books = _books(talk, checklist)
    parts: dict[str, list[str]] = {"yes": [], "no": [], "unclear": []}
    for fact in books.facts:
        answer = books.answers.get(fact)
        parts[answer.value if answer else "unclear" if fact in books.open else "no"].append(fact)

    def by_group(fact: str) -> tuple[int, int]:
        return list(LIST_GROUPS).index(_GROUP_OF[fact]), books.facts.index(fact)

    no = sorted(parts["no"], key=by_group)
    joined = {f: other for f, other in FOLLOWS_NO.items() if f in no and other in no}
    does_not = []
    for fact in no:
        if fact not in joined:
            both = (fact, *(f for f, other in joined.items() if other == fact))
            does_not.append(_line(both, books.answers.get(fact), "list"))
    not_clear = parts["unclear"]
    if checklist:
        not_clear.sort(key=lambda fact: _rank((fact,), checklist, books.facts))
    draft = talk.draft
    return Summary(
        does=tuple(
            _line((f,), books.answers[f], None) for f in sorted(parts["yes"], key=by_group)),
        does_not=tuple(does_not),
        not_clear=tuple(_line((f,), books.answers.get(f), None) for f in not_clear),
        missing=tuple(name for name, value in (
            ("description", draft.description), ("type", draft.track)) if not value),
    )


def _searches_for_it(checklist: Checklist) -> bool:
    """A log search for one of its items looks for the User-Agent. A check that names no tables
    does not (``log_checks.Check``)."""
    return any(i.id in CHECKS and CHECKS[i.id].tables for i in checklist.items)


def next_question(talk: Talk, checklist: Checklist | None) -> tuple[str, ...]:
    """What to ask about now: ``TYPE``, fact ids that one question can settle, or ``USER_AGENT``.
    Empty: the talk is over."""
    # A turn in which the agent forgot to note its question counts too
    if max(len(talk.asked), len(talk.heard) - 1) >= MOST_QUESTIONS:
        return ()
    asked = {point for a in talk.asked for point in a.about}
    if talk.draft.track is None and TYPE not in asked:
        return (TYPE,)
    if checklist is None:
        return ()
    books = _books(talk, checklist)
    grouped = {f for group in books.undecided for f in group}
    points = [*books.undecided, *((f,) for f in books.facts if f not in grouped)]
    left = [
        about for point in points
        if (about := tuple(f for f in point if f in books.open and f not in asked))]
    if left:
        return min(left, key=lambda about: _rank(about, checklist, books.facts))
    if talk.draft.user_agent or USER_AGENT in asked or not _searches_for_it(checklist):
        return ()
    return (USER_AGENT,)


def with_doubts(draft: Draft, doubts: Collection[str], *, may_ask: bool, at: str) -> Draft:
    """What the second reader doubts is asked about, or is not clear yet."""
    answers, hints = dict(draft.answers), dict(draft.hints)
    for fact in doubts:
        if fact not in LIST_WORDS:
            continue
        before = answers.pop(fact, None)
        quote = before.quote if before else None
        if may_ask:
            hints[fact] = quote or ""
        else:
            hints.pop(fact, None)
            answers[fact] = replace(before, value="unclear", heard_at=at) if before else Answer(
                "unclear", "said", None, None, None, at)
    return replace(draft, answers=answers, hints=hints)
