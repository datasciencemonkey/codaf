"""The draft of the interview, and its confirmation (#568).

The draft counts for nothing: every function here but ``confirm`` writes only
``codaf.validation_interviews``. ``confirm`` is the partner's own press. It stores what stands on
the card, all of it or nothing, through the functions of ``record.py``.

**The card is worked out on each read,** from the draft and from what is stored already. So it also
works with no talk and no model, and for a validation that has its answers. What is stored
elsewhere after the draft was saved last wins over the draft.

**A press names the card that was on the screen,** by its ``digest`` (as ``record.digest_of`` does
for the list after the demo). If the card is another one now, nothing is stored.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, field, replace
from datetime import UTC, datetime
from typing import Any, Final, Literal

import psycopg
from psycopg.types.json import Jsonb

from codaf.db.pool import DbTarget
from codaf.validation import plan_number, record
from codaf.validation.checklist import Checklist, current_version, load_checklist
from codaf.validation.file_checks import TAKEN_OUT, without_secrets
from codaf.validation.interview import (
    Answer,
    Asked,
    Draft,
    Heard,
    Line,
    Summary,
    Talk,
    Value,
    demo_shows,
    summary,
)
from codaf.validation.interview_words import FOLLOWS_YES, LIST_WORDS
from codaf.validation.log_checks import PermanentFailure, parse_user_agent
from codaf.validation.record import RecordError, Row, Snapshot

State = Literal["none", "talking", "ready", "confirmed"]
SecondLook = Literal["done", "not_run"]
# As long as a message in the chat can be. Masking and matching read all of it for each answer
MAX_MESSAGE: Final = 8000
_MAX_READ: Final = 4 * MAX_MESSAGE  # of a message, when it is looked at for tokens
MAX_MESSAGES: Final = 40
MAX_TIP: Final = 200
MAX_REASON: Final = 1000
_IN_THE_LIST: Final = "Confirmed in the list before the demo script, "
# The fields of the draft that the validation has too: the draft's name and the column
_FIELDS: Final = {
    "partner_name": "partner_name", "product_name": "product_name",
    "description": "expectations", "track": "track", "user_agent": "user_agent_product",
}


@dataclass(frozen=True, slots=True)
class Card:
    """The card as the partner saved it. A field that is None or empty stays as it is.

    ``choices``: for each line that they answered. "Fill it in myself" sends one for every line,
    because then nobody asks about what is left open."""

    partner_name: str | None = None
    product_name: str | None = None
    description: str | None = None
    track: str | None = None
    user_agent: str | None = None
    choices: Mapping[str, Value] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class Interview:
    talk: Talk
    summary: Summary  # what stands on the card
    checklist: Checklist | None  # of the draft's type
    digest: str  # of the card. A press and an edit name it
    changes: tuple[str, ...]  # what a press would change: names of ``Draft``'s fields and fact ids
    state: State
    second_look: SecondLook | None
    confirmed_at: datetime | None  # the last press. None: there was none
    tip: str | None  # the confirmed one, for the plan. The draft has its own
    plan_number: int | None
    plan_made_at: datetime | None
    plan_changes: tuple[Row, ...]  # what made this number: ``what``, ``before``, ``after``


@dataclass(frozen=True, slots=True)
class _Open:
    """An interview with what it was worked out from."""

    interview: Interview
    now: Snapshot
    row: Row | None


# --- Pure ---------------------------------------------------------------------------------------


def _clean(text: str | None) -> str | None:
    """Without tokens, and without the characters that Postgres refuses. None if nothing is left."""
    if text is None:
        return None
    text = text.encode("utf-8", "ignore").decode().replace("\x00", "")
    return (without_secrets(text) or "").strip() or None


def _message(text: str) -> str:
    """A message to keep. Masked before it is cut: half a token would not be found. The cut is
    between two words, or a "nothing" could end as a "no", if there is a space close by."""
    if len(text) > _MAX_READ:
        # After the last space or line break, however far back: a password can hold any other
        # character, and masking can make the rest short, so the end of this cut can be kept.
        # With neither, nothing of the text is kept
        text = text[:_MAX_READ]
        text = text[: max(text.rfind(" "), text.rfind("\n"), 0)]
    text = _clean(text) or ""
    if len(text) <= MAX_MESSAGE:
        return text
    head = text[:MAX_MESSAGE]
    end = max(head.rfind(" "), head.rfind("\n"))
    return (head[:end] if end > MAX_MESSAGE - 200 else head).strip()


def _clean_talk(talk: Talk) -> Talk:
    draft = talk.draft
    return Talk(
        draft=replace(
            draft,
            **{name: _clean(getattr(draft, name)) for name in _FIELDS},
            tip=(_clean(draft.tip) or "")[:MAX_TIP].strip() or None,
            answers={f: replace(a, quote=_clean(a.quote)) for f, a in draft.answers.items()
                     if f in LIST_WORDS},
            hints={f: _clean(words) or "" for f, words in draft.hints.items()
                   if f in LIST_WORDS},
        ),
        heard=tuple(Heard(h.turn_id, _message(h.text)) for h in talk.heard[-MAX_MESSAGES:]),
        asked=talk.asked[-MAX_MESSAGES:],
        described=_clean(talk.described),
    )


def _talk_of(row: Row | None) -> Talk:
    if row is None:
        return Talk()
    drafted = row["draft"]
    return Talk(
        draft=Draft(**{
            **{k: v for k, v in drafted.items() if k in Draft.__dataclass_fields__},
            "suggested": tuple(drafted.get("suggested", ())),
            "answers": {f: Answer(**a) for f, a in drafted.get("answers", {}).items()},
            "pending": {f: Answer(**a) for f, a in drafted.get("pending", {}).items()}}),
        heard=tuple(Heard(**h) for h in row["heard"]),
        asked=tuple(Asked(a["turn_id"], tuple(a["about"])) for a in row["asked"]),
        described=row["described"],
    )


def _points(now: Snapshot) -> list[Row]:
    return [{**p, "clip_withdrawn": record.clip_withdrawn(p, now.files)} for p in now.points]


def _clip(now: Snapshot, sha256: str | None, at_s: float | None) -> str | None:
    """This check's clip with these contents. None: it is gone, or the partner said that what it
    seems to show there is not so."""
    clip = next((f["file_id"] for f in now.files
                 if f["state"] == "checked" and f["sha256"] == sha256), None)
    no_more = any(p["file_id"] == clip and p["start_s"] == at_s and p["state"] == "dismissed"
                  for p in now.points)
    return None if no_more else clip


def _stored_answer(fact: Row, now: Snapshot) -> Answer:
    reason = fact["reason"] if fact["value"] is False else None
    clip = _clip(now, fact["shown_sha256"], fact["shown_at_s"])
    return Answer(
        value="yes" if fact["value"] else "no", source="stored",
        quote=None if reason and reason.startswith(_IN_THE_LIST) else reason,
        file_id=clip, at_s=fact["shown_at_s"] if clip else None,
        heard_at=fact["answered_at"].isoformat(),
    )


def _with_the_record(
    talk: Talk, base: Mapping[str, Any], now: Snapshot, sha_of: Mapping[str, str]
) -> Talk:
    """The draft with what is stored. ``base``: what was stored when the draft was saved last. A
    value that is another one now was changed elsewhere since, and wins. ``sha_of``: the contents
    of every file of the validation, because a new check has copies with other ids."""
    draft, said = talk.draft, now.validation
    fields = {}
    for name, column in _FIELDS.items():
        stored, drafted = said[column], getattr(draft, name)
        since = stored is not None and stored != base.get(name)
        fields[name] = stored if drafted is None or since else drafted
    answers = {}
    for fact, answer in draft.answers.items():
        clip = _clip(now, sha_of.get(answer.file_id or ""), answer.at_s)
        if answer.source == "demo" and clip is None:
            continue  # the clip is gone, and nobody else said it
        answers[fact] = replace(answer, file_id=clip, at_s=answer.at_s if clip else None)
    before = base.get("facts", {})
    for fact, row in now.facts.items():
        own = answers.get(fact)
        if own is None or (own.value != ("yes" if row["value"] else "no")
                           and before.get(fact) is not row["value"]):
            stored_one = _stored_answer(row, now)
            answers[fact] = stored_one if own is None or stored_one.file_id else replace(
                stored_one, file_id=own.file_id, at_s=own.at_s)
    described = talk.described
    if described is None or said["expectations"] not in (None, base.get("description")):
        described = said["expectations"]
    suggested = tuple(name for name in draft.suggested if fields[name] == getattr(draft, name))
    return replace(talk, draft=replace(
        draft, **fields, suggested=suggested, answers=answers), described=described)


def _base(now: Snapshot) -> Row:
    return {**{name: now.validation[column] for name, column in _FIELDS.items()},
            "facts": {f: row["value"] for f, row in now.facts.items()}}


def _checklist(track: str | None, now: Snapshot) -> Checklist | None:
    """The open check keeps the version that it began with, for as long as the type is the same."""
    if track is None:
        return None
    if now.checklist is not None and now.validation["track"] == track:
        return now.checklist
    return load_checklist(track, current_version(track))[0]


def _with_the_video(card: Summary, points: Sequence[Row]) -> Summary:
    """Each "does not" with the moment of the demo that seems to show it. The partner's answer
    stands, and they see both before they press."""
    def line(one: Line) -> Line:
        if one.at_s is not None:
            return one
        seen = next((p for f in one.fact_ids if (p := demo_shows(f, points))), None)
        return replace(one, file_id=seen["file_id"], at_s=seen["start_s"]) if seen else one

    return replace(card, does_not=tuple(map(line, card.does_not)))


def _digest(draft: Draft, card: Summary) -> str:
    """All that is on the card, in its order: each field, and each line with its words, its quote
    and what the demo shows."""
    seen = [[getattr(draft, name) for name in (*_FIELDS, "tip")], asdict(card)]
    return hashlib.sha256(json.dumps(seen, sort_keys=True).encode()).hexdigest()[:16]


def _wanted(card: Summary, checklist: Checklist | None) -> dict[str, bool | None]:
    """What the card says about each question of the checklist. None: it is open."""
    wanted: dict[str, bool | None] = {f.id: None for f in checklist.facts} if checklist else {}
    for value, lines in ((True, card.does), (False, card.does_not)):
        wanted |= {fact: value for line in lines for fact in line.fact_ids}
    return wanted


def _changes(draft: Draft, card: Summary, checklist: Checklist | None, now: Snapshot
             ) -> tuple[str, ...]:
    stored = {f: row["value"] for f, row in now.facts.items()}
    return (
        *(name for name, column in _FIELDS.items()
          if getattr(draft, name) != now.validation[column]),
        *(f for f, value in _wanted(card, checklist).items() if stored.get(f) is not value),
    )


def against_a_no(now: Snapshot) -> dict[str, tuple[str, float]]:
    """Per question that the partner answered with no, the clip and the second that seem to show
    the opposite. It changes nothing: both sides see it, and the people settle it.

    What was found in the talk is stored with the answer. For a demo that came later, or with no
    talk at all, it is worked out from the moments that the reader saw."""
    points, found = _points(now), {}
    for fact, row in now.facts.items():
        if row["value"]:
            continue
        if (clip := _clip(now, row["shown_sha256"], row["shown_at_s"])) is not None:
            found[fact] = (clip, row["shown_at_s"])
        elif seen := demo_shows(fact, points):
            found[fact] = (seen["file_id"], seen["start_s"])
    return found


# --- Reading and drafting -----------------------------------------------------------------------


async def _open(
    conn: psycopg.AsyncConnection, validation_id: str, owner: str, *, lock: bool = True
) -> _Open:
    now = await record.snapshot_in(conn, validation_id, owner=owner, lock=lock)
    row = await record._one(
        conn, "SELECT * FROM codaf.validation_interviews WHERE validation_id = %s", validation_id)
    files = await record._all(
        conn, "SELECT f.file_id, f.sha256 FROM codaf.validation_files f"
        " JOIN codaf.validation_cycles c USING (cycle_id) WHERE c.validation_id = %s",
        validation_id)
    talk = _clean_talk(_with_the_record(
        _talk_of(row), row["base"] if row else {}, now,
        {f["file_id"]: f["sha256"] for f in files}))
    checklist = _checklist(talk.draft.track, now)
    card = _with_the_video(summary(talk, checklist), _points(now))
    return _Open(Interview(
        talk=talk, summary=card, checklist=checklist, digest=_digest(talk.draft, card),
        changes=_changes(talk.draft, card, checklist, now),
        state=row["state"] if row else "none",
        plan_changes=tuple(row["plan_changes"]) if row else (),
        **{name: row[name] if row else None for name in (
            "second_look", "confirmed_at", "tip", "plan_number", "plan_made_at")},
    ), now, row)


async def _save(
    conn: psycopg.AsyncConnection, now: Snapshot, talk: Talk, **columns: Any
) -> None:
    """``now``: what is stored, which the draft is compared with from here on."""
    talk = _clean_talk(talk)
    row = {
        "draft": Jsonb(asdict(talk.draft)), "base": Jsonb(_base(now)),
        "heard": Jsonb([asdict(h) for h in talk.heard]),
        "asked": Jsonb([asdict(a) for a in talk.asked]), "described": talk.described, **columns,
    }
    names = ", ".join(row)
    await conn.execute(
        f"INSERT INTO codaf.validation_interviews AS i (validation_id, team_id, launched_by,"  # noqa: S608 - names from this file
        f" factory_id, {names}) VALUES (%s, %s, %s, %s{', %s' * len(row)})"
        f" ON CONFLICT (validation_id) DO UPDATE SET"
        f" {', '.join(f'{name} = EXCLUDED.{name}' for name in row)}, updated_at = NOW()"
        # Something was changed elsewhere, so the card that was accepted is not what is stored
        + ("" if "confirmed_digest" in row else ", confirmed_digest = CASE WHEN i.base"
           " = EXCLUDED.base THEN i.confirmed_digest END"),
        (*(now.validation[k] for k in ("validation_id", "team_id", "launched_by", "factory_id")),
         *row.values()),
    )


async def read(db: DbTarget, validation_id: str, *, owner: str) -> Interview:
    """The interview as it stands. Without a draft it has what is stored."""
    async with record._tx(db) as conn:
        return (await _open(conn, validation_id, owner, lock=False)).interview


async def start(db: DbTarget, validation_id: str, *, owner: str) -> Interview:
    """An empty talk, also when there was one. What is stored stays, and is not asked again."""
    async with record._tx(db) as conn:
        now = await record.snapshot_in(conn, validation_id, owner=owner)
        await _save(conn, now, Talk(), state="talking", second_look=None)
        return (await _open(conn, validation_id, owner)).interview


async def hear(
    db: DbTarget, validation_id: str, turn_id: str, text: str, *, owner: str
) -> None:
    """Keep a message of the partner's, once for each turn: masked, at most ``MAX_MESSAGE``
    characters of it, and only the newest ``MAX_MESSAGES``."""
    async with record._tx(db) as conn:
        found = await _open(conn, validation_id, owner)
        talk = found.interview.talk
        if any(h.turn_id == turn_id for h in talk.heard):
            return
        await _save(conn, found.now, replace(
            talk, heard=(*talk.heard, Heard(turn_id, _message(text)))))


async def note(
    db: DbTarget, validation_id: str, change: Callable[[Talk], Talk], *,
    second_look: SecondLook | None = None, owner: str,
) -> Interview:
    """Change the draft. ``second_look``: the talk is over, so the card is ready."""
    async with record._tx(db) as conn:
        found = await _open(conn, validation_id, owner)
        await _save(conn, found.now, change(found.interview.talk), **(
            {"state": "ready", "second_look": second_look} if second_look else {}))
        return (await _open(conn, validation_id, owner)).interview


async def edit(
    db: DbTarget, validation_id: str, digest: str, card: Card, *, owner: str
) -> Interview:
    """The partner changed the card. Nothing is stored: they see the card again and press then.
    ``card_changed`` if it is another card than the one they changed, unless it has all of this
    already: they pressed twice, or the reply was lost."""
    async with record._tx(db) as conn:
        found = await _open(conn, validation_id, owner)
        before = found.interview
        edited = _edited(before, card)
        if digest != before.digest:
            if edited == before.talk:
                return before
            raise RecordError("card_changed")
        await _save(conn, found.now, edited, state="ready")
        return (await _open(conn, validation_id, owner)).interview


def _edited(before: Interview, card: Card) -> Talk:
    talk, draft = before.talk, before.talk.draft
    fields: dict[str, str] = {}
    for name, what, limit in (
        ("partner_name", "partner_name", 80), ("product_name", "product_name", 120),
        ("description", "expectations", 8000),
    ):
        if (text := (getattr(card, name) or "").strip()) and text != getattr(draft, name):
            # Masked before it is measured: the words that stand for a token can be longer
            fields[name] = record._text(what, without_secrets(text) or "", limit)
    if card.track:
        try:
            current_version(card.track)
        except LookupError:
            raise RecordError("unknown_track") from None
        fields["track"] = card.track
    if (agent := (card.user_agent or "").strip()) and agent != draft.user_agent:
        try:
            fields["user_agent"] = parse_user_agent(agent)[0]
        except PermanentFailure as exc:
            raise RecordError(exc.code) from None
    if not card.choices.keys() <= LIST_WORDS.keys():
        raise RecordError("fact_not_found")
    at, answers, hints = datetime.now(UTC).isoformat(), dict(draft.answers), dict(draft.hints)
    pending = {f: a for f, a in draft.pending.items() if f not in card.choices}  # theirs is newer
    for fact, value in card.choices.items():
        kept = answers.get(fact)
        if kept is not None and kept.value == value and not kept.waits:
            continue  # with their own words, or where the demo shows it
        answers[fact] = Answer(
            value, "card", None, kept.file_id if kept else None, kept.at_s if kept else None, at)
        hints.pop(fact, None)
    for fact, other in FOLLOWS_YES.items():
        # Who loads data touches data, though only the first was ticked
        if fact in answers and answers[fact].value == "yes" and card.choices.get(other) == "no":
            kept = draft.answers.get(other)
            answers[other] = kept if kept is not None and kept.value == "yes" else Answer(
                "yes", "card", None, None, None, at)
    return replace(
        talk, draft=replace(
            draft, **fields, suggested=tuple(n for n in draft.suggested if n not in fields),
            answers=answers, hints=hints, pending=pending),
        described=fields.get("description", talk.described))


# --- The press ----------------------------------------------------------------------------------


async def confirm(
    db: DbTarget, validation_id: str, digest: str, *, new_check: bool = False, owner: str
) -> bool:
    """The partner accepts the card that was on their screen: store all of it, or nothing.

    Only what is another value than before is stored, so evidence that nothing changed for is not
    asked about again. The same press again succeeds and changes nothing (False). ``new_check``:
    when the last check was sent, a new one opens for it, and what was sent stays as it is.
    """
    async with record._tx(db) as conn:
        found = await _open(conn, validation_id, owner)
        now, interview, row = found.now, found.interview, found.row
        # After "start" or an edit the same card is a new press, which ends the talk
        if (
            row is not None and row["state"] == "confirmed" and row["base"] == _base(now)
            and digest == row["confirmed_digest"]
            and (digest != interview.digest or not interview.changes)
        ):
            return False  # it is stored. The card can look different since, as it says where from
        if digest != interview.digest:
            raise RecordError("card_changed")
        draft, said = interview.talk.draft, now.validation
        if interview.summary.missing or draft.description is None or draft.track is None:
            raise RecordError("draft_incomplete")
        if TAKEN_OUT in f"{draft.partner_name} {draft.product_name}":
            raise RecordError("secret_found")  # the words that stand for a token are no name
        if not now.is_open and new_check:
            await record.open_resubmit(conn, validation_id, owner=owner)
        names = draft.partner_name or "", draft.product_name or ""
        renamed = names != (said["partner_name"], said["product_name"])
        if renamed and draft.track == said["track"]:
            await record.set_names(conn, validation_id, *names, owner=owner)
        # Before the type, which ends the look for a proposal of one that this starts
        if draft.description != said["expectations"]:
            await record.confirm_expectations(
                conn, validation_id, draft.description, owner=owner)
        await record.confirm_track(
            conn, validation_id, draft.track, names=names if renamed else None, owner=owner)
        await _store_answers(conn, validation_id, interview, now, owner)
        if draft.user_agent and draft.user_agent != said["user_agent_product"]:
            await record.set_user_agent(conn, validation_id, draft.user_agent, owner=owner)
        stored = await record.snapshot_in(conn, validation_id, owner=owner)
        await _save(
            conn, stored, replace(
                interview.talk, draft=replace(draft, suggested=()), described=draft.description),
            state="confirmed",
            tip=draft.tip, confirmed_at=datetime.now(UTC), confirmed_digest=digest)
        await plan_number.first_plan(conn, validation_id)
        return True


async def _store_answers(
    conn: psycopg.AsyncConnection, validation_id: str, interview: Interview, before: Snapshot,
    owner: str,
) -> None:
    stored = (await record.snapshot_in(conn, validation_id, owner=owner)).facts
    sha_of = {f["file_id"]: f["sha256"] for f in before.files}
    for fact, value in _wanted(interview.summary, interview.checklist).items():
        was = stored.get(fact)
        if value is None:
            await record.clear_fact(conn, validation_id, fact, owner=owner)
            continue
        own = interview.talk.draft.answers.get(fact)
        # What only the words of a moment say is worked out again each time (``against_a_no``)
        shown = (sha_of[own.file_id], own.at_s) if (
            not value and own is not None and own.file_id in sha_of and own.at_s is not None
        ) else None
        if was is not None and was["value"] is value and (
            shown is None or shown == (was["shown_sha256"], was["shown_at_s"])
        ):
            continue
        reason = None
        if not value:
            # Their own words about this very thing, or that they accepted its line
            reason = (was["reason"] if was is not None and was["value"] is False else None) or (
                own.quote[:MAX_REASON] if own is not None and own.quote else
                # No full stop: the package's pages set one after a reason
                f"{_IN_THE_LIST}{datetime.now(UTC):%Y-%m-%d}")
        await record.set_fact(
            conn, validation_id, fact, value, reason, shown=shown, owner=owner)


