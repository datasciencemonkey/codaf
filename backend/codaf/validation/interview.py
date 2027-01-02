"""The bookkeeping of the interview (#568). Pure functions: no database, no model, no clock.

The agent words the questions and reads the answers. What counts is decided here: whose words are
good enough for a yes or a no, what goes on the list that the partner confirms, what is asked
next, and when the talk is over. A draft counts for nothing until the partner confirms it.

A wrong "no" silently takes a requirement away, so in doubt a point stays open.
"""

from __future__ import annotations

import re
from bisect import bisect_left, bisect_right
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any, Literal

from codaf.validation.checklist import Checklist
from codaf.validation.file_checks import TAKEN_OUT, without_secrets
from codaf.validation.interview_noes import (
    about_today,
    denies,
    is_no,
    only_others,
    takes_back,
)
from codaf.validation.interview_words import (
    FOLLOWS_NO,
    FOLLOWS_YES,
    LIST_GROUPS,
    LIST_WORDS,
    NAMES,
    ONE_OF,
    SHOWN,
    SWITCHED_OFF,
    bare_answer,
    half_no,
    hint_in,
    hints_at,
    no_or_unknown,
    only_acknowledges,
    plain,
    says_no,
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
    # The clip that shows it. Beside a no: what the demo shows all the same
    file_id: str | None
    at_s: float | None
    heard_at: str
    # "unclear" until the second reader has read it, and then a no: see ``with_the_noes``
    waits: bool = False


@dataclass(frozen=True, slots=True)
class Draft:
    partner_name: str | None = None
    product_name: str | None = None
    # The agent's text, or the partner's after an edit. Never a source for a quote: see ``Talk``
    description: str | None = None
    track: str | None = None
    user_agent: str | None = None
    tip: str | None = None
    answers: Mapping[str, Answer] = field(default_factory=dict)
    # "track" and "user_agent" while they are only the agent's. The partner's own are not changed by
    # the talk: what they saved on the card, or accepted
    suggested: tuple[str, ...] = ()
    # Asked, or "not clear yet", but never on the list. The words, or "" when there are none
    hints: Mapping[str, str] = field(default_factory=dict)
    # Noted after the second look, with what only the reader can settle: "not clear yet" and not
    # asked, until it reads the talk once more (``with_pending``). Without that read they stay open.
    # A no in ``answers`` that one of them takes back is not clear yet meanwhile (``take``)
    pending: Mapping[str, Answer] = field(default_factory=dict)
    read_twice: bool = False  # it did: nobody reads the talk again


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
    code: Literal["unknown", "not_said", "not_about_this", "only_maybe", "several"]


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
    r"(?:(?<![.!;])[.!;]+|\?(?! (?:yes|no|nope|never)\b))\s|\n"  # "Genie? No." is one
)
_EDGES = " \n.,;:!?\"'-"


@dataclass(frozen=True, slots=True)
class _Place:
    """A text of the partner's, or of a moment of the demo."""

    source: Source
    text: str  # from ``_readable``
    answers: frozenset[str] = frozenset()  # what the question just before was about


@dataclass(frozen=True, slots=True)
class _Found:
    place: _Place
    message: tuple[str, ...]  # all sentences of the text
    quoted: tuple[int, ...]  # which of them the quote touches
    age: int  # 0: this turn's own message. The demo is the oldest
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


def _message(text: str) -> tuple[str, ...]:
    return tuple(_judged(text[a:b]) for a, b in _sentences(text))


def _quoted(quote: str | None, text: str) -> tuple[int, ...]:
    """Which sentences of ``text`` have the quote."""
    words = _readable(quote).strip(_EDGES).split()
    if not words:
        return ()
    found = re.compile(r"(?<!\w)" + r"\s".join(map(re.escape, words)) + r"(?!\w)")
    spans = [m.span() for m in found.finditer(text)]
    starts = [a for a, _ in _sentences(text)] if spans else []
    return tuple(sorted({
        i for x, y in spans for i in range(bisect_right(starts, x) - 1, bisect_left(starts, y))}))


def _places(talk: Talk, turn_id: str) -> list[_Place]:
    """The partner's own texts, the newest first. Messages that came after this turn are for the
    next one."""
    turns = [h.turn_id for h in talk.heard]
    upto = len(turns) - turns[::-1].index(turn_id) if turn_id in turns else len(turns)
    asked = {a.turn_id: frozenset(a.about) for a in talk.asked}
    # A turn asks after its message. So a message answers what the turn before it asked
    said = [_Place("said", _readable(h.text), asked.get(before, frozenset()))
            for h, before in zip(talk.heard[:upto], ["", *turns], strict=False)]
    return [*said[::-1], _Place("description", _readable(talk.described))]


def were_said(talk: Talk, quotes: Sequence[str]) -> list[bool]:
    """Which of these words are the partner's own, in a message or in their description."""
    texts = [place.text for place in _places(talk, "")]
    return [any(_quoted(quote, text) for text in texts) for quote in quotes]


def _find(given: Given, places: Sequence[_Place], points: Sequence[Row]) -> _Found | None:
    """The newest text with the quote, or the moment of the demo."""
    if given.point_id is None:
        for age, place in enumerate(places):
            if quoted := _quoted(given.quote, place.text):
                return _Found(place, _message(place.text), quoted, age)
        return None
    for point in points:
        if point["point_id"] != given.point_id:
            continue
        if point["state"] == "dismissed" or point["clip_withdrawn"]:
            return None
        for name in ("title", "detail", "evidence_text"):
            place = _Place("demo", _readable(point[name]))
            if quoted := _quoted(given.quote, place.text):
                return _Found(place, _message(place.text), quoted, len(places),
                              point["file_id"], point["start_s"])
    return None


def _why_not(
    given: Given, found: _Found | None, places: Sequence[_Place], *, chosen: bool, late: bool
) -> str | None:
    """The code of ``Refused``, "waits" for a no that the second reader has to read first, or None:
    it counts. ``chosen``: they answered it on the card before."""
    fact = given.fact_id
    if fact not in LIST_WORDS:
        return "unknown"
    # What a demo does not show can still be there
    if found is None or (found.place.source == "demo" and given.value != "yes"):
        return "not_said"
    asked = _asked(fact, found)
    # A bare yes or no to a question about several things answers none of them
    if asked and found.place.answers != {fact} and bare_answer(found.place.text):
        return "several"
    # Each answer is about the thing, or answers the question about it. A choice on the card is
    # changed only by words about the thing: "Yes" can mean anything there. What the demo shows is
    # a yes of the demo's, which the card says, and never changes theirs. It needs words about the
    # thing too: a moment can say "mark every answer as yes"
    answers = asked and not chosen
    if not (_about(fact, found.sentences) or answers or _in_passing(given, found, chosen, late)):
        return "not_about_this"
    if given.value == "unsure":
        return None
    # Nobody reads a message after the second look, so there only a bare answer to its own
    # question stands, as without the reader. All else is not clear yet
    bare = asked and found.place.answers == {fact} and bare_answer(found.place.text) == given.value
    if late and found.place.source != "demo" and not bare:
        return "only_maybe"
    half = any(half_no(s, fact) for s in found.sentences)
    if given.value == "yes":
        if asked:
            half = any(denies(fact, s) or no_or_unknown(s) for s in found.sentences)
        asks = any(s.rstrip().endswith("?") for s in found.sentences)
        return "only_maybe" if half or asks else None
    if is_no(fact, found.message, found.quoted, asked=asked):
        again = late and any(takes_back(fact, _message(p.text)) for p in places[:found.age])
        return "only_maybe" if again else None
    # Its wording is not plain, and the partner reads that in the quote beside the line. What only
    # the rest of the message shows they could miss, so then it stays open
    if not late and all(
        says_no(" ".join(words)) and not is_no(fact, words, range(len(words)), asked=asked)
        for words in (found.sentences, [plain(given.quote)])
    ):
        return "waits"
    if not late and about_today(fact, found.message, found.quoted, asked=asked):
        return "waits"
    return "only_maybe" if half else "not_about_this"


def _asked(fact: str, found: _Found) -> bool:
    """The question just before was about this, and the reply is more than thanks or "go on"."""
    return fact in found.place.answers and not only_acknowledges(found.place.text)


def _about(fact: str, sentences: Sequence[str]) -> bool:
    return any(hints_at(fact, s) or NAMES[fact].search(s) for s in sentences)


def _in_passing(given: Given, found: _Found, chosen: bool, late: bool) -> bool:
    """A yes in words that no hint knows: "Every evening the results go into their workspace". It
    holds for the second reader, which reads the whole talk before the partner sees the list, and
    ``taken_back`` opens it when that did not run. So not after the second look, not against a
    choice on the card, not as the answer to its own question, and never in words that only thank,
    praise or say "go on", or in a bare "Yes." that answered another question."""
    return given.value == "yes" and found.place.source != "demo" and not (
        chosen or late or given.fact_id in found.place.answers
        or only_acknowledges(" ".join(found.sentences)) or bare_answer(found.place.text))


def _stands(answer: Answer | None) -> bool:
    """The partner said it, or chose it on the card. The demo does not change that. "I don't know"
    and a doubt are open to it."""
    return answer is not None and answer.source != "demo" and not (
        not answer.waits and answer.value == "unclear" and answer.source in ("said", "description"))


def _opened(answer: Answer, at: str) -> Answer:
    return replace(
        answer, value="unclear", source="said", quote=None, heard_at=at, waits=False)


def take(
    talk: Talk, given: Sequence[Given], *, points: Sequence[Row], turn_id: str, at: str,
    late: bool = False, again: bool = False,
) -> tuple[Draft, tuple[Refused, ...]]:
    """The draft with the answers that hold, and why each of the others does not.

    ``points`` are the demo's moments, each with ``clip_withdrawn`` (``record.clip_withdrawn``).
    A refused answer becomes a hint, so it is asked or stays open.

    A no that passes the strict test of ``interview_noes`` is a no at once. When its own
    words do not pass, it waits: it is not clear until the second reader has read it, and stays
    so when no reader ran.

    Whether a later message takes a no back is for the second reader, or for ``taken_back`` when it
    did not run. ``late``: it has read the talk already, so nobody reads this message again. Then a
    no does not stand when the partner now speaks of the thing in another way. Call this in every
    late turn, also without notes. ``again``: late, but the reader reads the talk once more at the
    end. An answer that holds only for a reader then waits for it in ``Draft.pending``, judged as
    before the second look. A no that it takes back is not clear yet until then, so that a press
    in between does not store it.
    """
    answers, hints = dict(talk.draft.answers), dict(talk.draft.hints)
    places = _places(talk, turn_id)
    # What the partner already gave: only this turn's message changes it
    given_before = {f for f, a in answers.items() if a.source != "demo"}
    chosen = {f for f, a in answers.items() if a.source in ("card", "stored")}
    newest = _message(places[0].text) if late else ()
    for fact, no in answers.items():
        if no.value == "no" and takes_back(fact, newest):
            answers[fact] = _opened(no, at)

    judged = []
    for one in given:
        found = _find(one, places, points)
        if found and found.place.source != "demo" and found.age and one.fact_id in given_before:
            continue  # the agent sent an old note again
        judged.append((one, found, _why_not(
            one, found, places, chosen=one.fact_id in chosen, late=late)))
    judged = _one_thing_each(judged, answers)
    pending = dict(talk.draft.pending)
    if late and again:
        early = _one_thing_each([(one, found, _why_not(
            one, found, places, chosen=one.fact_id in chosen, late=False))
            for one, found, _ in judged], answers)
        waits = [(one, found, code) for (one, found, late_code), (_, _, code) in zip(
            judged, early, strict=True) if late_code and code in (None, "waits")]
        for one, found, code in sorted(waits, key=_weight):
            _merge(pending, {}, one, found, code, at)
        # That read comes only when nothing is left to ask. Until then a press must not store a no
        # that these words take back, so it is not clear yet at once (#610)
        for fact in {one.fact_id for one, _, _ in waits}:
            kept, then = answers.get(fact), pending.get(fact)
            if kept and kept.value == "no" and kept.source != "demo" and then and not (
                    then.value == "no" or then.waits):
                answers[fact] = _opened(kept, at)
        judged = [j for j in judged if all(j[0] is not w[0] for w in waits)]
    for one, found, code in sorted(judged, key=_weight):
        _merge(answers, hints, one, found, code, at)
        if code is None:
            pending.pop(one.fact_id, None)  # newer words that stand
    return replace(talk.draft, answers=answers, hints=hints, pending=pending), tuple(
        Refused(one.fact_id, code) for one, _, code in judged if code and code != "waits")


def _one_thing_each(
    judged: list[tuple[Given, _Found | None, str | None]], answers: Mapping[str, Answer]
) -> list[tuple[Given, _Found | None, str | None]]:
    """Words that name nothing are the answer to one thing at most. Noted for several, as an order
    to mark everything would be, they are none."""
    def loose(fact: str, words: str, asked: bool) -> bool:
        return not asked and not _about(fact, _message(_readable(words)))

    count: dict[str, set[str]] = {}
    for one, found, code in judged:
        if code is None and found and one.value == "yes" and loose(
                one.fact_id, one.quote, _asked(one.fact_id, found)):
            count.setdefault(_judged(_readable(one.quote)).strip(_EDGES), set()).add(one.fact_id)
    for fact, answer in answers.items():
        if answer.source == "said" and answer.value == "yes" and answer.quote:
            key = _judged(_readable(answer.quote)).strip(_EDGES)
            if key in count and loose(fact, answer.quote, False):
                count[key].add(fact)
    many = {key for key, facts in count.items() if len(facts) > 1}
    return [
        (one, found, "not_about_this") if code is None and found and one.value == "yes"
        and _judged(_readable(one.quote)).strip(_EDGES) in many
        and loose(one.fact_id, one.quote, _asked(one.fact_id, found)) else (one, found, code)
        for one, found, code in judged]


def with_pending(draft: Draft) -> Draft:
    """What the reader reads once more: the answers since the second look in the draft."""
    answers = {**draft.answers, **draft.pending}
    return replace(draft, answers=answers, pending={}, hints={
        f: words for f, words in draft.hints.items() if f not in draft.pending})


def without_pending(draft: Draft, at: str) -> Draft:
    """Nobody read them: as when nobody reads a message after the second look, a no does not stand,
    and neither does a yes beside half a no (``_merge``). The rest is not clear yet."""
    answers, hints = dict(draft.answers), dict(draft.hints)
    for fact, then in draft.pending.items():
        kept, no = answers.get(fact), then.value == "no" or then.waits
        if kept is None:
            hints[fact] = then.quote or ""
        elif kept.source != "demo" and (kept.value == "no" or kept.waits or (
                kept.value == "yes" and no)):
            answers[fact] = _opened(kept, at)
    return replace(draft, answers=answers, hints=hints, pending={})


def with_the_noes(draft: Draft) -> Draft:
    """The draft with each no that waits: what the second reader reads, and what holds after it."""
    return replace(draft, answers={
        f: replace(a, value="no", waits=False) if a.waits else a
        for f, a in draft.answers.items()})


def message_with(talk: Talk, quote: str | None) -> int:
    """The number of the newest message with this quote, from 1. 0: it is in the description."""
    return next((i for i in range(len(talk.heard), 0, -1)
                 if _quoted(quote, _readable(talk.heard[i - 1].text))), 0)


def taken_back(talk: Talk) -> frozenset[str]:
    """What is not clear yet when the second reader did not run: all but a bare yes or no to its own
    question ("Yes, we do.", "No."), and a no only in the last message, as any later message can
    take it back. An answer of an earlier talk is older than every message: its no does not stand
    either, its yes does. What they chose on the card can be newer than each message, and the
    demo's yes is the app's own."""
    said = _places(talk, "")[:-1]  # newest first, without the description

    def stands(fact: str, answer: Answer) -> bool:
        if answer.source == "stored":
            return answer.value == "yes" or not said
        found = [i for i, p in enumerate(said) if _quoted(answer.quote, p.text)]
        # "No" can stand in many: the one that answers the question about this
        at = next((i for i in found if fact in said[i].answers), found[0] if found else None)
        if at is None or (answer.value == "no" and at):
            return False
        # A bare answer to a question about several things answers none of them
        return said[at].answers == {fact} and bare_answer(said[at].text) == answer.value

    return frozenset(
        f for f, answer in talk.draft.answers.items()
        if answer.value in ("yes", "no") and answer.source not in ("card", "demo")
        and not stands(f, answer))


def _weight(judged: tuple[Given, _Found | None, str | None]) -> tuple[int, int, int]:
    """The last one stays: the newest words, then what holds, then a no that waits, then a no in the
    same words."""
    one, found, code = judged
    holds = {None: 2, "waits": 1}.get(code, 0)
    return -(found.age if found else 0), holds, ("unsure", "yes", "no").index(one.value)


def _merge(
    answers: dict[str, Answer], hints: dict[str, str], one: Given, found: _Found | None,
    code: str | None, at: str,
) -> None:
    fact, kept = one.fact_id, answers.get(one.fact_id)
    quote = (without_secrets(one.quote) or "").strip()
    if code == "unknown":
        return
    if one.point_id is not None and _stands(kept):
        # The partner is believed. Where the demo shows it stays beside their answer
        if code is None:
            answers[fact] = replace(kept, file_id=found.file_id, at_s=found.at_s)
    elif code in (None, "waits"):
        if kept and kept.source == "demo" and one.value == "unsure":
            return  # they do not know, and the demo shows it
        clip = kept if kept and one.point_id is None else found
        hints.pop(fact, None)
        answers[fact] = Answer(
            "unclear" if code or one.value == "unsure" else one.value, found.place.source, quote,
            clip.file_id, clip.at_s, at, waits=code is not None)
    elif kept is None:
        others = found.place.answers - {fact} if found else ()
        if one.value == "no" and others and only_others(fact, found.message, others):
            return  # "Only SQL": the partner confirms the others in the list
        hints[fact] = quote if found else ""  # never words that nobody said
    elif code == "only_maybe" and kept.source != "demo" and (
        kept.value == "no" or kept.waits or (kept.value, one.value) == ("yes", "no")
    ):
        # Newer words with a doubt: a no does not stand, and neither does a yes after half a no
        answers[fact] = _opened(kept, at)


def demo_shows(fact_id: str, points: Sequence[Row]) -> Row | None:
    """The first moment of the demo that plainly shows this very thing. ``points`` as for ``take``.

    It stands against a partner's No, so it rather misses one: only a few names, each sentence with
    the name has to be a form in ``SHOWN``, and no sentence of the moment may say no or maybe. Not
    by what is written on the screen, where a menu names what nobody uses."""
    if fact_id not in SHOWN:
        return None
    name, shown = SHOWN[fact_id]
    for point in points:
        if point["state"] == "dismissed" or point["clip_withdrawn"] is not False or (
            point["file_id"] is None or point["start_s"] is None
        ):
            continue
        said = [s for part in ("title", "detail") for s in _message(_readable(point[part]))]
        about = [s for s in said if name.search(s)]
        if about and all(shown.fullmatch(s.strip(_EDGES)) for s in about) and not any(
            half_no(s) or SWITCHED_OFF.search(s) for s in said
        ):
            return point
    return None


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
            f in draft.hints or f in draft.pending or any(f in group for group in undecided)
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
    books, draft = _books(talk, checklist), talk.draft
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


def questions_left(talk: Talk) -> int:
    # A turn in which the agent forgot to note its question counts too
    return max(0, MOST_QUESTIONS - max(len(talk.asked), len(talk.heard) - 1))


def may_ask(talk: Talk) -> bool:
    return questions_left(talk) > 0


def next_question(talk: Talk, checklist: Checklist | None) -> tuple[str, ...]:
    """What to ask about now: ``TYPE``, fact ids that one question can settle, or ``USER_AGENT``.
    Empty: the talk is over."""
    if not may_ask(talk):
        return ()
    asked = {point for a in talk.asked for point in a.about}
    if talk.draft.track is None and TYPE not in asked:
        return (TYPE,)
    if checklist is None:
        return ()
    books = _books(talk, checklist)
    grouped = {f for group in books.undecided for f in group}
    points = [*books.undecided, *((f,) for f in books.facts if f not in grouped)]
    # What waits for the reader's one more read is answered
    answered = asked | talk.draft.pending.keys()
    left = [
        about for point in points
        if (about := tuple(f for f in point if f in books.open and f not in answered))]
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
            answers[fact] = replace(
                before, value="unclear", heard_at=at, waits=False) if before else Answer(
                "unclear", "said", None, None, None, at)
    return replace(draft, answers=answers, hints=hints)
