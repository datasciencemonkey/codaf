"""The bookkeeping of the interview (#568). Pure functions: no database, no model, no clock.

The agent words the questions and reads the answers. What counts is decided here: whose words are
good enough for a yes or a no, what goes on the list that the partner confirms, what is asked
next, and when the talk is over. A draft counts for nothing until the partner confirms it.

A wrong "no" silently takes a requirement away, so in doubt a point stays open.
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any, Literal

from codaf.validation.file_checks import TAKEN_OUT, without_secrets
from codaf.validation.interview_words import (
    LIST_WORDS,
    denies,
    half_no,
    hint_in,
    no_or_unknown,
    only_maybe,
    plain,
)

Row = Mapping[str, Any]
Value = Literal["yes", "no", "unclear"]
Source = Literal["said", "description", "demo", "card", "stored"]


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


# --- Whose words count ---------------------------------------------------------------------------

_SENTENCE_END = re.compile(
    r"(?<!\be\.g)(?<!\bi\.e)(?<!\betc)(?<!\bvs)(?<!\bincl)"
    r"(?:[.!;]+|\?(?! (?:no|nope|never)\b))\s|\n"  # "Genie? No." is one
)
# The next sentence takes something back
_GOES_ON = re.compile(
    r"(?:well,? )?(?:except|unless|apart from|other than|only|but|though|although|however|maybe)\b")
_STARTS_WITH_YES = re.compile(r"\W*(?:yes|yeah|yep|yup|sure|of course)\b")
_EDGES = " \n.,;:!?\"'-"


@dataclass(frozen=True, slots=True)
class _Found:
    source: Source
    sentences: tuple[str, ...]  # each one that the quote touches
    context: str  # with the sentence after them, if that one takes something back
    answers: frozenset[str] = frozenset()  # what the question just before was about
    file_id: str | None = None
    at_s: float | None = None


def _readable(text: str | None) -> str:
    return plain(without_secrets(text) or "")


def _find(quote: str, text: str) -> tuple[tuple[str, ...], str] | None:
    """The sentences of ``text`` (from ``_readable``) that have the quote, everywhere it stands."""
    words = _readable(quote).strip(_EDGES).split()
    if not words:
        return None
    found = re.compile(r"(?<!\w)" + r"\s".join(map(re.escape, words)) + r"(?!\w)")
    spans = [m.span() for m in found.finditer(text)]
    if not spans:
        return None
    ends = [m.end() for m in _SENTENCE_END.finditer(text)]
    sentences = list(zip([0, *ends], [*ends, len(text)], strict=True))
    touched: list[str] = []
    context: list[str] = []
    before = False
    for start, end in sentences:
        # The words that stand for a token say nothing about the product
        sentence = text[start:end].replace(plain(TAKEN_OUT), "").strip()
        if any(a < end and start < b for a, b in spans):
            touched.append(sentence)
            context.append(sentence)
            before = True
        else:
            if before and _GOES_ON.match(sentence):
                context.append(sentence)
            before = False
    return tuple(touched), " ".join(context)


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


def _why_not(given: Given, found: _Found | None) -> str | None:
    """The code of ``Refused``, or None: it counts."""
    fact = given.fact_id
    # What a demo does not show can still be there
    if found is None or (found.source == "demo" and given.value != "yes"):
        return "not_said"
    answers_it = fact in found.answers
    denied = any(denies(fact, s) for s in found.sentences)
    if given.value == "no":
        says_yes = any(
            _STARTS_WITH_YES.match(s) or (hint_in(fact, s) and not denies(fact, s))
            for s in found.sentences)
        if says_yes or not (denied or answers_it):
            return "not_about_this"
        return "only_maybe" if only_maybe(found.context, fact) else None
    if given.value == "yes":
        if answers_it:
            no_yes = denied or any(no_or_unknown(s) for s in found.sentences)
        else:
            no_yes = any(half_no(s, fact) for s in found.sentences)
        return "only_maybe" if no_yes else None
    return None


def take(
    talk: Talk, given: Sequence[Given], *, points: Sequence[Row], turn_id: str, at: str
) -> tuple[Draft, tuple[Refused, ...]]:
    """The draft with the answers that hold, and why each of the others does not.

    ``points`` are the demo's moments, each with ``clip_withdrawn`` (``record.clip_withdrawn``).
    A refused answer becomes a hint, so it is asked or stays open. It also opens a stored "no"
    again if the partner's own words now say maybe.
    """
    answers, hints = dict(talk.draft.answers), dict(talk.draft.hints)
    places = list(_places(talk, turn_id))
    refused: list[Refused] = []
    for one in given:
        fact = one.fact_id
        if fact not in LIST_WORDS:
            refused.append(Refused(fact, "unknown"))
            continue
        if one.point_id is not None:
            found = _in_the_moment(one, points)
        else:
            found = next(
                (_Found(source, *hit, answers=about) for source, text, about in places
                 if (hit := _find(one.quote, text))), None)
        quote = (without_secrets(one.quote) or "").strip()
        code = _why_not(one, found)
        if code is None:
            value: Value = "unclear" if one.value == "unsure" else one.value
            answers[fact] = Answer(value, found.source, quote, found.file_id, found.at_s, at)
            hints.pop(fact, None)
            continue
        refused.append(Refused(fact, code))
        if code == "only_maybe" and fact in answers and answers[fact].value == "no":
            del answers[fact]
        if fact not in answers:
            hints[fact] = quote if found else ""  # never words that nobody said
    return replace(talk.draft, answers=answers, hints=hints), tuple(refused)
