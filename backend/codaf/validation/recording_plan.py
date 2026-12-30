"""The partner's demo script (#568). Pure functions: no database, no model, no clock.

``build`` takes one fixed sentence, with its page in the framework, for each item that applies to
this product and that a demo can show. ``faults`` looks at the finished script again before the
partner sees it. It works from the checklist and the answers and calls nothing that ``build``
calls: a check that asked the same code would only agree with it. Only the sentences are the same
file, one for each checklist version in ``film/``, never edited after its release.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from datetime import date
from functools import lru_cache
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from codaf.validation.checklist import Checklist, Item, ProofSource, load_ref
from codaf.validation.file_checks import MAX_DEMO_SECONDS

FILM_DIR = Path(__file__).parent / "film"
# Also for the whole setup. It is filmed once: the sign-in and the choice of a connector are seen in
# it and have seconds of their own, so more for it would count the same minutes twice
SECONDS_A_LINE = 30
MOST_SECONDS_A_CLIP = 180  # 24 MB is about 3 minutes
MOST_OPEN = 3


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


class Shot(_Strict):
    part: str
    film: str
    rest: str | None = None  # what the item also asks for and no video shows


class Film(_Strict):
    parts: tuple[str, ...]  # in the order to record them
    whole: Mapping[str, str]  # by item: what all clips together show
    when: Mapping[str, str]  # by question: how a line begins while it has no answer
    film: Mapping[str, Shot]  # by item, in the order to record them


@dataclass(frozen=True, slots=True)
class Line:
    item_id: str
    text: str
    page: str
    must: bool
    # What can show it instead. Only on a line of ``Plan.elsewhere``
    proof: tuple[ProofSource, ...] = ()


@dataclass(frozen=True, slots=True)
class Part:
    """One clip."""

    title: str
    seconds: int
    lines: tuple[Line, ...]


@dataclass(frozen=True, slots=True)
class Open:
    """A question without an answer, and what to film if it is a yes."""

    fact_id: str
    when: str
    lines: tuple[Line, ...]


@dataclass(frozen=True, slots=True)
class Plan:
    number: int | None  # None: the answers are older than the numbers (``plan_number``)
    made_on: date
    whole: Line | None
    parts: tuple[Part, ...]
    elsewhere: tuple[Line, ...]
    not_clear: tuple[Open, ...]
    more_open: int  # questions about the demo that are open too and not in ``not_clear``
    more_must: int  # the must-haves that wait and are in no line of ``not_clear``
    tip: str | None

    @property
    def seconds(self) -> int:
        return sum(part.seconds for part in self.parts)


@lru_cache(maxsize=32)
def load_film(ref: str) -> Film:
    """The sentences for a checklist such as ``connected_isv@1``; ``LookupError`` without a file."""
    checklist, _ = load_ref(ref)
    path = FILM_DIR / f"{checklist.id}.v{checklist.version}.json"
    if not path.is_file():
        raise LookupError(f"no demo script for {ref}")
    return Film.model_validate_json(path.read_bytes())


# -- making it --


def _ruled_out(item: Item, facts: Mapping[str, bool]) -> bool:
    return any(facts.get(q) is False for q in item.applies_when)


def _first_open(item: Item, facts: Mapping[str, bool]) -> str | None:
    return next((q for q in item.applies_when if facts.get(q) is None), None)


def _clips(title: str, lines: list[Line]) -> Iterator[Part]:
    """One clip, or as many of about the same length as the longest clip needs."""
    count = -(-len(lines) * SECONDS_A_LINE // MOST_SECONDS_A_CLIP)
    for n in range(count):
        some = lines[n * len(lines) // count : (n + 1) * len(lines) // count]
        name = f"{title} ({n + 1} of {count})" if count > 1 else title
        yield Part(name, len(some) * SECONDS_A_LINE, tuple(some))


def build(
    checklist: Checklist, facts: Mapping[str, bool], *, number: int | None, made_on: date,
    tip: str | None,
) -> Plan:
    """The script from the answers. A question that is not in ``facts`` is open.

    An item without a sentence is left out here, and ``faults`` then says what is missing.
    """
    film = load_film(checklist.ref)
    whole: Line | None = None
    lines: dict[str, Line] = {}
    waiting: dict[str, list[Line]] = {f.id: [] for f in checklist.facts}
    open_ones: set[str] = set()
    elsewhere: list[Line] = []
    for item in checklist.items:
        if _ruled_out(item, facts):
            continue
        sources = tuple(dict.fromkeys(s for group in item.proof for s in group))
        others = tuple(s for s in sources if s != "demo")
        question = _first_open(item, facts)
        if question and "demo" in sources:
            open_ones.update(q for q in item.applies_when if facts.get(q) is None)
        shot = film.film.get(item.id)
        apart = shot.rest if shot else item.title
        if "demo" in sources:
            if item.id in film.whole:
                line = Line(item.id, film.whole[item.id], item.source_url, item.must_pass)
                if question:
                    waiting[question].append(line)
                else:
                    whole = line
                continue
            if shot is None:
                continue
            line = Line(item.id, shot.film, item.source_url, item.must_pass)
            if question:
                waiting[question].append(line)
            else:
                lines[item.id] = line
        elif item.id.endswith(".diagram"):
            continue  # it has a step of its own
        if apart and others and not question:
            elsewhere.append(Line(item.id, apart, item.source_url, item.must_pass, others))
    questions = [Open(q, film.when[q], tuple(w)) for q, w in waiting.items() if w]
    questions.sort(key=lambda o: (-sum(line.must for line in o.lines), -len(o.lines)))
    return Plan(
        number=number, made_on=made_on, whole=whole,
        parts=tuple(
            clip for title in film.parts
            for clip in _clips(
                title, [lines[i] for i, s in film.film.items() if i in lines and s.part == title])
        ),
        elsewhere=tuple(elsewhere), not_clear=tuple(questions[:MOST_OPEN]),
        more_open=len(open_ones - {o.fact_id for o in questions[:MOST_OPEN]}),
        more_must=sum(line.must for o in questions[MOST_OPEN:] for line in o.lines), tip=tip,
    )


# -- checking it --


def faults(plan: Plan, checklist: Checklist, facts: Mapping[str, bool]) -> tuple[str, ...]:
    """What is wrong with a script, as codes; empty when the partner may see it.

    ``must_have_missing``, ``said_no``, ``not_answered`` (filmed, but the question is open),
    ``no_page``, ``too_long``, ``wrong_time``, ``unknown_item`` (also: it does not belong in that
    list), ``twice``, ``wrong_words``, ``elsewhere_missing`` and ``open_questions`` (not three at
    most with the must-haves first, or the rest is counted wrongly).
    It does not say that a filmed line is missing which is only good to have.
    """
    found: set[str] = set()
    yes = {q for q, answer in facts.items() if answer is True}
    no = {q for q, answer in facts.items() if answer is False}
    items = {i.id: i for i in checklist.items}
    film = load_film(checklist.ref)
    filmed = [line for part in plan.parts for line in part.lines]
    asked = [line for o in plan.not_clear for line in o.lines]
    to_show = [*([plan.whole] if plan.whole else []), *filmed]

    for line in (*to_show, *asked, *plan.elsewhere):
        item = items.get(line.item_id)
        if item is None:
            found.add("unknown_item")
            continue
        if line.page != item.source_url:
            found.add("no_page")
        if no.intersection(item.applies_when):
            found.add("said_no")
        if line.must is not item.must_pass:
            found.add("wrong_words")
    for line in (*to_show, *asked):
        item = items.get(line.item_id)
        if item and not any(source == "demo" for group in item.proof for source in group):
            found.add("unknown_item")
        shot = film.film.get(line.item_id)
        if line.text != (shot.film if shot else film.whole.get(line.item_id)):
            found.add("wrong_words")
    for line in (*to_show, *plan.elsewhere):
        if line.item_id in items and set(items[line.item_id].applies_when) - yes - no:
            found.add("not_answered")
    for ids in (
        [line.item_id for line in (*to_show, *asked)],
        [line.item_id for line in plan.elsewhere], [o.fact_id for o in plan.not_clear],
    ):
        if len(ids) != len(set(ids)):
            found.add("twice")

    apart = {}
    for item in checklist.items:
        by_other = any(source != "demo" for group in item.proof for source in group)
        if by_other and yes.issuperset(item.applies_when) and item.id not in film.whole:
            words = film.film[item.id].rest if item.id in film.film else item.title
            if words and not item.id.endswith(".diagram"):
                apart[item.id] = words
    for line in plan.elsewhere:
        if line.item_id not in apart:
            found.add("unknown_item")
        elif line.text != apart[line.item_id]:
            found.add("wrong_words")
    if apart.keys() - {line.item_id for line in plan.elsewhere}:
        found.add("elsewhere_missing")

    if plan.whole and plan.whole.item_id not in film.whole:
        found.add("wrong_words")
    homes = []
    for part in plan.parts:
        if part.seconds != len(part.lines) * SECONDS_A_LINE:
            found.add("wrong_time")
        if len(part.lines) * SECONDS_A_LINE > MOST_SECONDS_A_CLIP:
            found.add("too_long")
        # None for what is no line of a clip, such as the whole
        home = [film.film[x.item_id].part if x.item_id in film.film else None for x in part.lines]
        homes.append(home[0] if home and home.count(home[0]) == len(home) else None)
    for n, (part, title) in enumerate(zip(plan.parts, homes, strict=True)):
        if title and homes.count(title) > 1:
            title = f"{title} ({homes[: n + 1].count(title)} of {homes.count(title)})"
        if part.title != title:
            found.add("wrong_words")
    if len(filmed) * SECONDS_A_LINE > MAX_DEMO_SECONDS:
        found.add("too_long")

    known = {f.id for f in checklist.facts}
    for o in plan.not_clear:
        if o.fact_id not in known:
            found.add("unknown_item")
        elif o.fact_id in no:
            found.add("said_no")
        elif o.fact_id in yes or o.when != film.when.get(o.fact_id):
            found.add("open_questions")
        if any(x.item_id in items and o.fact_id not in items[x.item_id].applies_when
               for x in o.lines):
            found.add("open_questions")
    full = len(plan.not_clear) == MOST_OPEN and all(
        any(line.must for line in o.lines) for o in plan.not_clear)
    if len(plan.not_clear) > MOST_OPEN:
        found.add("open_questions")
    open_ones: set[str] = set()
    not_said = 0
    shown_ids, asked_ids = {x.item_id for x in to_show}, {x.item_id for x in asked}
    for item in checklist.items:
        if not any("demo" in group for group in item.proof):
            continue
        if yes.issuperset(item.applies_when):
            if item.must_pass and item.id not in shown_ids:
                found.add("must_have_missing")
        elif no.isdisjoint(item.applies_when):
            open_ones |= set(item.applies_when) - yes
            if item.must_pass and item.id not in asked_ids:
                not_said += 1
    if not_said and not full:
        found.add("open_questions")
    hidden = len(open_ones - {o.fact_id for o in plan.not_clear})
    if (plan.more_open, plan.more_must) != (hidden, not_said):
        found.add("open_questions")
    return tuple(sorted(found))
