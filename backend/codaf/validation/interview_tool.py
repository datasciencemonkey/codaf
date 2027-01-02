"""The talk about the product, from the agent's side (#568).

``listen`` keeps the partner's message before the model runs, so it stays when the model fails.
``note_product`` is the agent's one way to write: into the draft of the validation that is open on
the page, for the signed-in owner. The model names no validation, and a draft counts for nothing
until the partner accepts the card. What counts as a yes or a no, what is asked next and when the
talk is over is decided in ``interview.py``.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Any, Final

from agents import FunctionTool

from codaf.agentbricks.tools import json_tool
from codaf.api import _validation_signals as signals
from codaf.db.pool import DbTarget
from codaf.interfaces.main_agent import MainAgentTurn
from codaf.security.untrusted_text import clip
from codaf.validation import interview_store as store
from codaf.validation import record
from codaf.validation.checklist import TRACKS, Checklist, current_version, load_checklist
from codaf.validation.file_checks import without_secrets
from codaf.validation.interview import (
    TYPE,
    USER_AGENT,
    Asked,
    Given,
    Talk,
    may_ask,
    next_question,
    questions_left,
    summary,
    take,
    were_said,
    with_pending,
    with_the_noes,
    without_pending,
)
from codaf.validation.interview_reader import Doubts, read_again, with_second_look
from codaf.validation.interview_skills import skill_text
from codaf.validation.interview_store import Interview
from codaf.validation.interview_words import LIST_WORDS, ONE_OF, hint_in
from codaf.validation.log_checks import PermanentFailure, parse_user_agent
from codaf.validation.record import RecordError, Row

NOTE_PRODUCT: Final = "note_product"
DESCRIPTION: Final = "description"  # asked about like ``TYPE``, when nobody said what it does
MAX_DESCRIPTION: Final = 1200
MAX_QUOTE: Final = 1000
MAX_NOTES: Final = 60
MAX_MOMENTS: Final = 12
_TRIES: Final = 3

SecondReader = Callable[[Talk, Any], Awaitable[Doubts | None]]

# --- What the agent is told ----------------------------------------------------------------------

_WHY: Final = {
    "unknown": "there is no such question",
    "not_said": "these words are not in their messages: copy them exactly, or leave it",
    "not_about_this": "these words are no plain answer to this question: leave it",
    "only_maybe": "their words have a doubt or an exception in them: it stays open",
    "several": "a bare yes or no to a question about several things answers none of them: ask"
    " about one thing at a time",
    "theirs": "the partner wrote, chose or accepted this on the page, and the talk does not change"
    " it. If they now ask for another one, say that they can change it there, with \"Change"
    " something\"",
    "older": "a newer message of theirs says otherwise: only their newest message changes it",
    "no_user_agent": "this is no name and version of a product, such as Acme_Sync/1.2",
}
_CONNECTS, _WHO, _DATA = ONE_OF
_HOW: Final[dict[str, str]] = {
    TYPE: "It is not clear yet which of the four types it is. Ask what tells them apart, in plain"
    " words, such as whose Databricks it uses. Do not use the names of the types.",
    DESCRIPTION: "It is not clear yet what the product does. Ask what it does for its users and"
    " where Databricks comes in.",
    USER_AGENT: "Ask for the name and version that the product sends along with its requests to"
    " Databricks, such as {example}. Developers call it the User-Agent. Say that they can also add"
    " it on the page later.",
}
_MENTIONED: Final = (
    "They mentioned this, in the words under they_said, and it is not clear what it means for the"
    " product. Ask what their product does there, with their word. Ask one question about the thing"
    " itself, so that a \"No\" means that it does not do it. Never ask them to confirm how you"
    " understood them, as in \"do I have that right that it never ...\" or \"Is that right?\"."
)
_NOT_MENTIONED: Final[dict[tuple[str, ...], str]] = {
    _CONNECTS: "They did not say how the product reaches Databricks. Ask that openly. Name no"
    " driver, API or service that they have not named.",
    _WHO: "They did not say as whom it connects. Ask if each person signs in with their own"
    " account, or if it also works by itself when nobody is there.",
    _DATA: "They did not say what it does with the data. Ask that openly.",
}
_DOUBT: Final = (
    "Before the summary, one thing does not fit together: something that they said speaks against"
    " this answer. Ask which is right today, in one friendly sentence. Do not say that they made a"
    " mistake."
)
_FINISH: Final = (
    "The talk is over. Ask nothing more, also no optional question. Thank them in a few words, and"
    " say in one sentence that the summary is on the page for them to check and accept."
)
# The press refuses a card while one of these is missing: they fill it in there first
_FINISH_MISSING: Final = (
    "The talk is over. Ask nothing more, also no optional question. Thank them in a few words, and"
    " say in one sentence that the summary is on the page, where they fill in {missing} before"
    " they can accept it."
)
_MISSING_WORDS: Final = {"type": "the partner type", "description": "what the product does"}
_DOUBT_NOT_MENTIONED: Final = (
    "Before the summary, one last question: they described something that can be this, and did not"
    " name it. Ask openly what does that in their product. Do not name it either."
)
_TIP: Final = (
    "The talk can end now. Call note_product once more with `tip`, and then you get your last"
    " step. Write nothing before that."
)
_CHANGED: Final = (
    "Say in one sentence that this change is on the page and counts once they accept it."
)
_NO_TALK: Final = (
    "No talk about a product is open on the owner's page, so nothing was kept. It is started on the"
    " page of the validation."
)
_BUSY: Final = "The card was changed at the same moment. Call note_product once more."

_DESCRIPTION_CLOSED: Final = (
    "Keep what the owner says about their product, for the summary that they check. It works only"
    " while the current state has `first_talk`."
)
_DESCRIPTION_OPEN: Final = (
    "Keep what the partner just said about their product, and get the next thing to ask about. Call"
    " it once before each reply while `first_talk` is in the current state, also when there is"
    " nothing to note. It writes a draft only: nothing counts before the owner accepts the summary"
    " on the page. Note only what they said. Every quote is copied exactly from their messages, in"
    " their language and spelling. Then ask about `ask_about` and nothing else, or end the talk"
    " when it says `finish`.\n\n"
)


@dataclass(frozen=True, slots=True)
class OpenTalk:
    """The interview of the validation that is on the owner's screen, in this turn."""

    validation_id: str
    owner: str
    turn_id: str  # of the message in ``Talk.heard``
    text: str
    interview: Interview

    @property
    def is_open(self) -> bool:
        return self.interview.state != "none"

    @property
    def is_late(self) -> bool:
        """The second reader is done, or the partner accepted: nobody reads the talk again."""
        return self.interview.second_look is not None or self.interview.state == "confirmed"


class _Moved(ValueError):
    """The partner changed the card meanwhile. The message is for the model."""


def _now() -> str:
    return datetime.now(UTC).isoformat()


async def listen(db: DbTarget, turn: MainAgentTurn) -> OpenTalk | None:
    """Keep the owner's message, if a talk is open for the validation on their screen. None:
    there is no such validation of theirs."""
    if not turn.validation_id or not turn.turn_id:
        return None
    try:
        interview = await store.read(db, turn.validation_id, owner=turn.owner_user)
    except RecordError:
        return None
    talk = interview.talk
    turn_id = turn.turn_id
    # They sent it again, because the agent could not answer: that is no second answer
    if talk.heard and talk.heard[-1].text == (without_secrets(turn.prompt) or "").strip() and all(
        a.turn_id != talk.heard[-1].turn_id for a in talk.asked
    ):
        turn_id = talk.heard[-1].turn_id
    found = OpenTalk(turn.validation_id, turn.owner_user, turn_id, turn.prompt, interview)
    return await _hear(db, found) if interview.state in ("talking", "ready") else found


async def _hear(db: DbTarget, found: OpenTalk) -> OpenTalk:
    await store.hear(
        db, found.validation_id, found.turn_id, found.text, owner=found.owner)
    if found.is_late:  # also when the agent notes nothing
        interview = await _change(db, found, lambda talk: replace(talk, draft=take(
            talk, (), points=(), turn_id=found.turn_id, at=_now(), late=True)[0]))
    else:
        interview = await store.read(db, found.validation_id, owner=found.owner)
    signals.changed(found.validation_id)
    return replace(found, interview=interview)


async def _change(
    db: DbTarget, found: OpenTalk, change: Callable[[Talk], Talk],
    **given: Any,
) -> Interview:
    """``change`` looks for quotes, which takes long in a hostile talk. So it runs in a thread and
    with no row locked, and starts again if the partner changed the card meanwhile."""
    for _ in range(_TRIES):
        seen = (await store.read(db, found.validation_id, owner=found.owner)).talk
        changed = await asyncio.to_thread(change, seen)

        def put(talk: Talk, seen: Talk = seen, changed: Talk = changed) -> Talk:
            if talk != seen:
                raise _Moved(_BUSY)
            return changed

        try:
            return await store.note(db, found.validation_id, put, owner=found.owner, **given)
        except _Moved:
            continue
    raise _Moved(_BUSY)


async def _points(db: DbTarget, found: OpenTalk) -> list[Row]:
    now = await record.get_validation(db, found.validation_id, owner=found.owner)
    return [{**p, "clip_withdrawn": record.clip_withdrawn(p, now.files)} for p in now.points]


def _untrusted(text: str | None, limit: int) -> dict[str, str] | None:
    return {"untrusted": clip(text, limit)} if text else None


async def told(db: DbTarget, found: OpenTalk) -> dict[str, Any]:
    """Where the talk stands, for the agent's current state."""
    interview, talk = found.interview, found.interview.talk
    values = {v: [f for f, a in talk.draft.answers.items() if a.value == v]
              for v in ("yes", "no", "unclear")}
    last = next((a.about for a in reversed(talk.asked) if a.turn_id != found.turn_id), ())
    return {
        "state": interview.state,
        "you_asked_last_about": list(last),
        "questions_left": questions_left(talk),
        "partner_type": talk.draft.track,
        "description": _untrusted(talk.draft.description, 600),
        "user_agent": _untrusted(talk.draft.user_agent, 80),
        "tip": _untrusted(talk.draft.tip, store.MAX_TIP),
        "does": values["yes"], "does_not": values["no"], "not_clear_yet": values["unclear"],
        "moments_of_the_demo": [
            {"point_id": p["point_id"], "at_s": p["start_s"], "seen": _untrusted(p["title"], 100)}
            for p in await _points(db, found)
            if p["source"] == "demo" and p["state"] != "dismissed"
            and p["clip_withdrawn"] is False
        ][:MAX_MOMENTS],
    }


# --- The tool -------------------------------------------------------------------------------------


def _words(value: Any, limit: int = MAX_QUOTE) -> str:
    return value.strip()[:limit] if isinstance(value, str) else ""


def _list(value: Any) -> list[Any]:
    return value[:MAX_NOTES] if isinstance(value, list) else []


def _given(args: Mapping[str, Any]) -> tuple[list[Given], list[dict[str, str]]]:
    """One bad note does not stop the others."""
    given, refused = [], []
    for one in _list(args.get("answers")):
        one = one if isinstance(one, dict) else {}
        fact, value, point = one.get("fact_id"), one.get("value"), one.get("point_id")
        if isinstance(fact, str) and fact in LIST_WORDS and value in ("yes", "no", "unsure"):
            given.append(Given(fact, value, _words(one.get("quote")),
                               point if isinstance(point, str) and point else None))
        else:
            # Not its text: it can be a token
            refused.append(_refusal("one of the answers", "unknown"))
    return given, refused


def _refusal(what: str, code: str) -> dict[str, str]:
    return {"what": what, "why": _WHY[code]}


def _type_and_agent(
    talk: Talk, args: Mapping[str, Any]
) -> tuple[dict[str, Any], list[dict[str, str]]]:
    """The type is the agent's conclusion from their words, and the User-Agent stands in them. Both
    are suggestions for the card. What the partner saved or accepted there stays."""
    fields: dict[str, Any] = {}
    refused = []
    suggested = set(talk.draft.suggested)
    newest = Talk(heard=talk.heard[-1:])
    for name, field in (("partner_type", "track"), ("user_agent", "user_agent")):
        one, before = args.get(name), getattr(talk.draft, field)
        if not isinstance(one, dict) or not (value := _words(one.get("value"))):
            continue
        quote, code = _words(one.get("quote")), None
        if name == "partner_type" and value not in TRACKS:
            code = "unknown"
        elif name == "user_agent":
            try:
                value = parse_user_agent(value)[0]
            except PermanentFailure:
                code = "no_user_agent"
        if value == before:
            continue
        if code is None and before and field not in suggested:
            code = "theirs"
        said = were_said(talk, [quote])[0] and (name == "partner_type" or re.search(
            rf"(?<![\w.-]){re.escape(value)}(?![\w.-])", quote))
        if code is None and not said:
            code = "not_said"
        if code is None and before and not were_said(newest, [quote])[0]:
            code = "older"
        if code:
            refused.append(_refusal(name, code))
        else:
            fields[field] = value
            suggested.add(field)
    return {**fields, "suggested": tuple(sorted(suggested))}, refused


def _checklist_of(track: str | None, interview: Interview) -> Checklist | None:
    if track is None or track == interview.talk.draft.track:
        return interview.checklist
    return load_checklist(track, current_version(track))[0]


def _ask_about(talk: Talk, checklist: Checklist | None, before: tuple[str, ...]) -> tuple[str, ...]:
    """What to ask at the end of this turn. ``before``: what an earlier call in this turn gave. It
    stays while it is open, also when it came from the second reader."""
    draft = talk.draft
    if before:
        fields = {TYPE: draft.track, DESCRIPTION: draft.description, USER_AGENT: draft.user_agent}
        answered = {f for f, a in draft.answers.items() if a.waits} | draft.pending.keys()
        waiting = {f for line in summary(talk, checklist).not_clear for f in line.fact_ids
                   if f not in answered}
        left = tuple(p for p in before if (fields[p] is None if p in fields else p in waiting))
        if left:
            return left
    about = next_question(talk, checklist)
    if about == (TYPE,) or draft.description is not None or not may_ask(talk):
        return about
    return about if any(DESCRIPTION in a.about for a in talk.asked) else (DESCRIPTION,)


def _said_about(fact: str, talk: Talk) -> str | None:
    """Their own word that raised the question."""
    if words := talk.draft.hints.get(fact):
        return words
    texts = [*(h.text for h in reversed(talk.heard)), talk.described or ""]
    return next((word for text in texts if (word := hint_in(fact, text))), None)


def _question(about: tuple[str, ...], talk: Talk, doubt: Mapping[str, str | None]
              ) -> dict[str, Any]:
    if about[0] in _HOW:
        name = re.sub(r"\W+", "_", talk.draft.product_name or "")[:40].strip("_") or "Acme_Sync"
        return {"what": about[0], "how": _HOW[about[0]].replace("{example}", f"{name}/1.2")}
    points = [{"fact_id": f, "what": LIST_WORDS[f], "they_said": _untrusted(
        doubt[f] if f in doubt else _said_about(f, talk), 300)} for f in about]
    if doubt:
        how = _DOUBT if any(doubt.values()) else _DOUBT_NOT_MENTIONED
    elif any(p["they_said"] for p in points):
        how = _MENTIONED
    else:
        how = next((_NOT_MENTIONED[g] for g in ONE_OF if set(about) <= set(g)),
                   "Ask about this openly, in a few plain words.")
    return {"points": points, "how": how}


def build_note_tool(
    db: DbTarget, turn: MainAgentTurn, *, found: OpenTalk | None, second_reader: SecondReader,
    secrets: tuple[str, ...],
) -> FunctionTool:
    """``found``: what ``listen`` gave before the turn."""
    # In this turn
    was_read = told_of_tip = False

    async def note(args: dict[str, Any]) -> dict[str, Any]:
        nonlocal was_read, told_of_tip
        talking = found or await listen(db, turn)
        if talking is None or not talking.is_open:
            raise ValueError(_NO_TALK)
        if talking.interview.state == "confirmed":
            talking = await _hear(db, talking)  # what changed since they accepted
        given, bad = _given(args)
        if was_read:
            given = []  # or the same note again would undo what was doubted
        points = await _points(db, talking) if any(g.point_id for g in given) else []
        now = await store.read(db, talking.validation_id, owner=talking.owner)
        talking = replace(talking, interview=now)
        late, out = talking.is_late, {}

        def change(talk: Talk) -> Talk:
            draft, no = take(
                talk, given, points=points, turn_id=talking.turn_id, at=_now(), late=late,
                again=late and now.state == "ready" and not talk.draft.read_twice)
            fields, more = _type_and_agent(talk, args)
            refused = [*bad, *(_refusal(r.fact_id, r.code) for r in no), *more]
            if text := _words(args.get("description"), MAX_DESCRIPTION):
                if talk.described is None:
                    fields["description"] = text
                elif text != draft.description:
                    refused.append(_refusal("description", "theirs"))
            # Nobody checks a tip that comes after the second look
            if not late and (tip := _words(args.get("tip"), store.MAX_TIP)):
                fields["tip"] = tip
            hints = {f: "" for f in _list(args.get("hints"))
                     if isinstance(f, str) and f in LIST_WORDS and f not in draft.answers}
            draft = replace(draft, **fields, hints={**hints, **draft.hints})
            before = next((a.about for a in talk.asked if a.turn_id == talking.turn_id), ())
            talk = replace(talk, draft=draft, asked=tuple(
                a for a in talk.asked if a.turn_id != talking.turn_id))
            about = _ask_about(talk, _checklist_of(draft.track, now), before)
            out.update(refused=refused, about=about)
            return _asking(talk, talking.turn_id, about)

        interview = await _change(db, talking, change)
        if not out["about"] and not late and interview.talk.draft.tip is None and not told_of_tip:
            told_of_tip = True
            signals.changed(talking.validation_id)
            return {"not_noted": out["refused"], "still_needed": _TIP}
        doubt: dict[str, str | None] = {}
        if not out["about"] and (not late or _reads_again(interview)):
            interview, out["about"], doubt = await _look_again(
                db, talking, interview, second_reader)
            was_read = True
        signals.changed(talking.validation_id)
        talk = interview.talk
        reply: dict[str, Any] = {
            "saved": "in the draft. It counts once they accept the summary on the page",
            "not_noted": out["refused"], "questions_left": questions_left(talk),
        }
        if out["about"]:
            return {**reply, "ask_about": _question(out["about"], talk, doubt)}
        if interview.state == "confirmed":
            return {**reply, "finish": _CHANGED if interview.changes else "Nothing changed."}
        missing = interview.summary.missing
        return {**reply, "finish": _FINISH_MISSING.format(missing=" and ".join(
            _MISSING_WORDS[m] for m in missing)) if missing else _FINISH}

    is_open = found is not None and found.is_open
    track = found.interview.talk.draft.track if found is not None else None
    return json_tool(
        NOTE_PRODUCT,
        _DESCRIPTION_OPEN + skill_text(track) if is_open else _DESCRIPTION_CLOSED,
        _properties(), [], note, secrets,
    )


def _asking(talk: Talk, turn_id: str, about: tuple[str, ...]) -> Talk:
    return replace(talk, asked=(*talk.asked, Asked(turn_id, about))) if about else talk


def _reads_again(interview: Interview) -> bool:
    """After the second look answers came that only a reader can settle, and it read the talk once
    only. The press ends that: after it nobody reads again."""
    draft = interview.talk.draft
    return interview.state == "ready" and bool(draft.pending) and not draft.read_twice


async def _look_again(
    db: DbTarget, found: OpenTalk, interview: Interview, second_reader: SecondReader
) -> tuple[Interview, tuple[str, ...], dict[str, str | None]]:
    """The talk is over: the second reader reads it. Once, and once more when answers came after
    that (``Draft.pending``), which it then judges as the ones before it. With what it makes the
    agent ask, and their earlier words about that. The card is ready in any case."""
    seen, again = interview.talk, interview.second_look is not None
    read = replace(seen, draft=with_pending(seen.draft)) if again else seen
    doubts = await second_reader(read, summary(
        replace(read, draft=with_the_noes(read.draft)), interview.checklist))
    if doubts is not None:  # what they chose on the card can be newer than what they said
        doubts = replace(doubts, facts=frozenset(
            f for f in doubts.facts
            if f not in read.draft.answers or read.draft.answers[f].source != "card"))
    ask: list[tuple[str, ...]] = []

    def change(talk: Talk) -> Talk:
        if talk != seen:
            raise _Moved(_BUSY)
        if again and doubts is None:  # nobody read them: they stay not clear yet
            draft, about = without_pending(talk.draft, _now()), ()
        else:
            draft, about = with_second_look(
                replace(talk, draft=with_pending(talk.draft)) if again else talk, doubts,
                interview.checklist, at=_now())
        ask[:] = [about]
        return _asking(replace(talk, draft=replace(draft, read_twice=again)), found.turn_id, about)

    look = interview.second_look if again and doubts is None else (
        "not_run" if doubts is None else "done")
    try:
        after = await _change(db, found, change, second_look=look)
    except _Moved:
        # They changed or accepted the card while it was read. What they see is theirs
        return await store.read(db, found.validation_id, owner=found.owner), (), {}
    said = {f: read.draft.answers[f].quote if f in read.draft.answers else None for f in ask[0]}
    return after, ask[0], said


async def second_look(
    talk: Talk, drafted: Any, *, host: str, token: Callable[[], Awaitable[str]]
) -> Doubts | None:
    try:
        bearer = await token()
    except Exception:  # noqa: BLE001 - no sign-in: there is no second look
        return None
    return await read_again(talk, drafted, host=host, token=bearer)


def _properties() -> dict[str, Any]:
    fact = {"type": "string", "enum": list(LIST_WORDS)}

    def quoted(value: dict[str, Any], what: str) -> dict[str, Any]:
        return {
            "type": "object", "description": what, "required": ["value", "quote"],
            "properties": {"value": value, "quote": {
                "type": "string", "description": "Their words that say so, copied exactly."}},
        }

    return {
        "description": {
            "type": "string",
            "description": "What the product does and how it works with Databricks: two or three"
            " plain sentences, only from what they said. Send it again when you learned more. Leave"
            f" it out while you do not know what it does. At most {MAX_DESCRIPTION} characters.",
        },
        "partner_type": quoted(
            {"type": "string", "enum": list(TRACKS)},
            "The type, as soon as their words make it clear, with the words that you conclude it"
            " from. When they cannot say what tells the types apart, the type that fits their"
            " words best: it is your suggestion, and they check it on the page. connected_isv:"
            " their own product"
            " connects to a customer's Databricks. built_on: it runs on Databricks. delta_sharing:"
            " they share data. mcpm: an MCP server for the Marketplace."),
        "user_agent": quoted(
            {"type": "string"}, "The name that the product sends to Databricks, only as they gave"
            " it, such as Acme_Sync/1.2."),
        "answers": {
            "type": "array",
            "description": "Every question that their words answer, also what they said in passing."
            " yes: the product does it today, also when it plainly follows from their"
            " words. no: only when they said no to this very thing, never because they did not"
            " mention it. unsure: they do not know. The questions: "
            + "; ".join(f"{f}: {words}" for f, words in LIST_WORDS.items()) + ".",
            "items": {
                "type": "object", "required": ["fact_id", "value", "quote"],
                "properties": {
                    "fact_id": fact,
                    "value": {"type": "string", "enum": ["yes", "no", "unsure"]},
                    "quote": {
                        "type": "string",
                        "description": "The one sentence of theirs that says so, copied exactly:"
                        " they read it next to the answer on the page. After your question \"No\""
                        " alone is enough.",
                    },
                    "point_id": {
                        "type": "string",
                        "description": "Only for a yes from moments_of_the_demo: its id. The quote"
                        " is then from its text.",
                    },
                },
            },
        },
        "hints": {
            "type": "array", "items": fact,
            "description": "Questions that a word of theirs touches and does not answer. Seldom"
            " needed, and never for what you only suppose.",
        },
        "tip": {
            "type": "string",
            "description": "Send it as soon as you know the main job of the product, at the latest"
            " with their second message, and again when you know it better. One sentence for their"
            " video: what to show so that one sees the main"
            " job of this product being done, from start to result, in their words. Such as: Show a"
            " new order arriving in the table. Nothing about setup, sign-in or tables in general:"
            f" the recording plan has that. At most {store.MAX_TIP} characters.",
        },
    }


