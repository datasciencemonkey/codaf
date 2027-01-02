"""The demo script of one validation, from what is stored (#568). It is made on every read.

Only answers that the partner gave count: those of the newest check. A draft of the interview is not
read here. With a partner type there is a script, also for a validation that is older than the
interview: its answers were the partner's own press too. Such a one has no number yet.

A script that cannot be made or trusted is no error for the partner. They get the full checklist,
and the log has the codes.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC
from typing import Any, Final

from codaf.db.pool import DbTarget
from codaf.validation import record
from codaf.validation.checklist import load_ref
from codaf.validation.file_checks import without_secrets
from codaf.validation.interview_words import LIST_WORDS
from codaf.validation.readable import _TRACKS
from codaf.validation.record import RecordError, Row
from codaf.validation.recording_plan import Plan, build, faults

logger = logging.getLogger(__name__)
_MOST_NAMED: Final = 2  # changed answers in one sentence. More are counted
_CLIP: Final = re.compile(r" \(\d+ of \d+\)$")

# One statement, so that the number and the answers are of the same moment
_STORED: Final = """
SELECT c.checklist, COALESCE(f.facts, '{}') AS facts, i.plan_number, i.tip,
  COALESCE(i.plan_changes, '[]') AS plan_changes,
  COALESCE(i.plan_made_at, GREATEST(v.track_confirmed_at, f.answered_at), c.started_at) AS made_at
FROM codaf.live_validations v
JOIN LATERAL (SELECT * FROM codaf.validation_cycles WHERE validation_id = v.validation_id
  ORDER BY number DESC LIMIT 1) c ON TRUE
LEFT JOIN LATERAL (SELECT jsonb_object_agg(fact_id, value) AS facts, MAX(answered_at) AS answered_at
  FROM codaf.validation_facts WHERE cycle_id = c.cycle_id) f ON TRUE
LEFT JOIN codaf.validation_interviews i ON i.validation_id = v.validation_id
WHERE v.validation_id = %s AND v.launched_by = %s
"""


@dataclass(frozen=True, slots=True)
class Script:
    """No ``plan`` and no ``full_checklist``: there is no partner type yet, so nothing to film."""

    plan: Plan | None = None
    full_checklist: bool = False
    changed: str | None = None


async def read(db: DbTarget, validation_id: str, *, owner: str) -> Script:
    async with record._tx(db) as conn:
        row = await record._one(conn, _STORED, validation_id, owner)
    if row is None:
        raise RecordError("not_found")
    if row["checklist"] is None:
        return Script()
    try:
        return _script(row)
    except (LookupError, ValueError):  # no such checklist or script file, or one that is not whole
        return _not_trusted(validation_id, ("no_script",))
    except _Faulty as exc:
        return _not_trusted(validation_id, exc.args)


class _Faulty(Exception):
    """With the codes of ``faults``."""


def _not_trusted(validation_id: str, codes: Sequence[str]) -> Script:
    logger.error("No demo script for validation %s: %s", validation_id, ", ".join(codes))
    return Script(full_checklist=True)


def _script(row: Row) -> Script:
    checklist, facts = load_ref(row["checklist"])[0], row["facts"]
    given: dict[str, Any] = {
        "number": row["plan_number"], "made_on": row["made_at"].astimezone(UTC).date(),
        "tip": without_secrets(row["tip"]),
    }
    plan = build(checklist, facts, **given)
    if codes := faults(plan, checklist, facts):
        raise _Faulty(*codes)
    changes = row["plan_changes"]
    before = build(checklist, _turned_back(facts, changes), **given)
    return Script(plan, changed=what_changed(before, plan, changes))


def _turned_back(facts: Mapping[str, bool], changes: Sequence[Row]) -> dict[str, bool]:
    """The answers as they were before these changes."""
    was = {**facts, **{c["what"]: c["before"] for c in reversed(changes)}}
    return {fact: value for fact, value in was.items() if value is not None}


# --- What changed -------------------------------------------------------------------------------


def what_changed(before: Plan, after: Plan, changes: Sequence[Row]) -> str | None:
    """One sentence for the partner, from fixed words only. None: nothing changed, or this is the
    first plan. ``changes``: as ``plan_number`` stores them, oldest first."""
    first = {c["what"]: c["before"] for c in reversed(changes)}
    last = {c["what"]: c["after"] for c in changes}
    changed = {what: (first[what], last[what]) for what in last
               if first[what] != last[what] and (what == "type" or what in LIST_WORDS)}
    if "type" in changed:
        was, now = changed["type"]
        # The answers of another type are not kept, so its plan cannot be made again. All is new
        return None if was is None else (
            f"New plan: you changed the partner type to {_TRACKS[now]}.")
    if not changed:
        return None
    if len(changed) <= _MOST_NAMED:
        said = ", and ".join(_said(fact, value) for fact, (_, value) in changed.items())
    elif all(was is None for was, _ in changed.values()):
        said = f"you answered {len(changed)} questions"
    else:
        said = f"you changed {len(changed)} answers"
    unsure = any(value is None for _, value in changed.values())
    return f"New plan: {said}. {_parts(before, after, unsure=unsure)}"


def _said(fact: str, value: bool | None) -> str:
    """With the words of the card, which all begin with what the product does: "Use Lakebase"."""
    words = LIST_WORDS[fact][0].lower() + LIST_WORDS[fact][1:]
    if value is None:
        return f"you are not sure any more whether it does {words}"
    return f"you said that it does {'' if value else 'not '}{words}"


def _parts(before: Plan, after: Plan, *, unsure: bool) -> str:
    """Parts of the new plan by number. One that is gone by its title: its number can be another
    part's now."""
    was, now = ([_CLIP.sub("", p.title) for p in plan.parts] for plan in (before, after))
    same = {p.lines for p in before.parts}
    new = [n for n, title in enumerate(now, 1) if title not in was]
    other = [n for n, (title, p) in enumerate(zip(now, after.parts, strict=True), 1)
             if title in was and p.lines not in same]
    gone = [f"“{title}”" for title in dict.fromkeys(was) if title not in now]
    # Not "not needed": it is, if the open answer turns out to be a yes
    end = "left out for now" if unsure else "not needed any more"
    said = [
        f"{what} {'are' if len(which) > 1 else 'is'} {how}" for what, which, how in (
            (_numbers(new), new, "new"), (_numbers(other), other, "different now"),
            (_and(gone), gone, end)) if which
    ]
    text = ", ".join(said) or "what to film stays the same"
    return f"{text[0].upper()}{text[1:]}."


def _numbers(parts: Sequence[int]) -> str:
    return f"part{'s' if len(parts) > 1 else ''} {_and(parts)}"


def _and(names: Sequence[object]) -> str:
    *most, last = map(str, names or [""])
    return f"{', '.join(most)} and {last}" if most else last
