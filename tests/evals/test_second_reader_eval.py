"""#568: how well the second reader of the interview reads, live and opt-in (``CODAF_LIVE_EVAL=1``).

The interview may only ship if at most 1 of 40 corrections still stands as a no on the list that
the partner confirms. The talks are made up. In each the agent notes the no and then nothing more,
which is the hard case: only the second reader can still find the correction. The fixed words
decide only when it gave no answer.

It prints for each set what the fixed code alone and both together leave on the list (misses, each
with its words), which plain noes were taken off without need, and how long a call took.

A set with a ``least`` fails with more than 1 of 40 misses, with more than 3 of 40 plain noes taken
off, or with fewer than ``least`` noes on the list before the reader. A call without an answer is a
mistake. The other sets are only measured. One talk is one call. A talk whose no never got on the
list needs none here.

Credentials: ``DATABRICKS_HOST`` and ``DATABRICKS_TOKEN`` in the environment. No token is printed or
stored. ``CODAF_READER_SETS`` names the sets to run (default: the last unseen ones) and
``CODAF_READER_RUNS`` how often. At most 4 calls run at a time.
"""

from __future__ import annotations

import asyncio
import json
import os
import statistics
import sys
import time
from collections import Counter
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from codaf.validation.checklist import Checklist, current_version, load_checklist
from codaf.validation.interview import (
    Asked,
    Draft,
    Given,
    Heard,
    Summary,
    Talk,
    summary,
    take,
    with_the_noes,
)
from codaf.validation.interview_reader import Doubts, read_again, with_second_look

LIVE = (os.environ.get("CODAF_LIVE_EVAL") or "").strip().lower() in {"1", "true", "yes"}

SETS = json.loads(
    (Path(__file__).parents[1] / "fixtures" / "interview_second_reader.json").read_text())
UNSEEN = "unseen_1_corrections,unseen_1_noes,reviewer_corrections,reviewer_noes,corrections_2"
# It names no product: many messages describe one of another name, and the reader doubts such a talk
START = "Hello."


def _checklist(row: dict[str, Any]) -> Checklist:
    track = row.get("track", "connected_isv")
    return load_checklist(track, current_version(track))[0]


def talk_of(row: dict[str, Any]) -> Talk:
    """As the app keeps it: ``take`` runs in every turn, and the agent notes only the no."""
    messages = (START, row["no"], *row.get("then", ()))
    heard = tuple(Heard(f"t{i}", text) for i, text in enumerate(messages))
    about = [(row["fact"],) if row.get("asked") else (), (row.get("next"),)]
    asked = tuple(Asked(f"t{i}", facts) for i, facts in enumerate(about) if any(facts))
    talk = Talk(Draft(track=row.get("track", "connected_isv"), description=START), heard, asked)
    for i in range(1, len(heard)):
        notes = [Given(row["fact"], "no", row.get("quote", row["no"]))] if i == 1 else []
        draft, _ = take(talk, notes, points=(), turn_id=f"t{i}", at="now")
        talk = replace(talk, draft=draft)
    return talk


def _listed(drafted: Summary) -> set[str]:
    return {f for line in drafted.does_not for f in line.fact_ids}


async def _once(row: dict[str, Any], calls: asyncio.Semaphore) -> dict[str, Any]:
    talk = talk_of(row)
    checklist = _checklist(row)
    drafted = summary(replace(talk, draft=with_the_noes(talk.draft)), checklist)
    if row["fact"] not in _listed(drafted):
        return {"row": row, "code": False, "both": False}
    async with calls:
        began = time.monotonic()
        doubts = await read_again(talk, drafted, host=os.environ["DATABRICKS_HOST"],
                                  token=os.environ["DATABRICKS_TOKEN"])
        took = time.monotonic() - began
    draft, _ = with_second_look(talk, doubts, checklist, at="now")
    after = _listed(summary(replace(talk, draft=draft), checklist))
    return {"row": row, "code": True, "both": row["fact"] in after, "seconds": took,
            "failed": doubts is None,
            "others": sorted(_listed(drafted) - after - {row["fact"]})}


def problems(done: list[dict[str, Any]], *, corrected: bool, least: int) -> list[str]:
    """Why these talks do not prove that the reader reads well. A call without an answer is a
    mistake in both kinds: it leaves a wrong no, and shows nothing about an honest one."""
    listed = [d for d in done if d["code"]]
    wrong = [d for d in listed if d["failed"] or d["both"] is corrected]
    most = len(done) / 40 if corrected else 3 * len(done) / 40
    return [why for why, true in (
        ("no call was made", not listed),
        (f"{len(listed)} noes on the list before it, at least {least}", len(listed) < least),
        (f"{len(wrong)} mistakes in {len(done)} talks, at most {most:.1f}", len(wrong) > most),
    ) if true]


def _problems_of(name: str, done: list[dict[str, Any]]) -> list[str]:
    return problems(
        done, corrected=SETS[name]["kind"] == "corrected", least=SETS[name]["least"])


async def _measure(name: str) -> list[dict[str, Any]]:
    calls = asyncio.Semaphore(4)
    done = await asyncio.gather(*(_once(row, calls) for row in SETS[name]["talks"]))
    called = sorted(d["seconds"] for d in done if "seconds" in d)
    corrected = SETS[name]["kind"] == "corrected"
    wrong = [d for d in done if (d["both"] if corrected else d["code"] and not d["both"])]
    print(f"\n{name}: {len(done)} talks, on the list after the fixed code"
          f" {sum(d['code'] for d in done)}, after both {sum(d['both'] for d in done)};"
          f" {len(called)} calls, {sum(d.get('failed', False) for d in done)} without an answer")
    if called:
        print(f"  median {statistics.median(called):.1f} s, p95"
              f" {called[int(len(called) * .95)]:.1f} s, longest {called[-1]:.1f} s")
    print("  other lines doubted:", dict(Counter(f for d in done for f in d.get("others", ()))))
    for d in done:
        if d.get("others"):
            print("  other:", d["others"], [d["row"]["no"], *d["row"].get("then", ())])
    for d in wrong:
        print("  MISSED:" if corrected else "  TAKEN OFF:",
              d["row"]["fact"], [d["row"]["no"], *d["row"].get("then", ())],
              "(no answer)" if d["failed"] else "")
    return done


# Known failures. Not a new mistake when they are red, and not loosened to pass
KNOWN = {
    "practice_noes": "the reader takes a second bare 'No.', which answers the next question, for a"
                     " doubt about the first: 1 to 3 of 15 in each run, and the eval allows 1",
}


@pytest.mark.skipif(not LIVE, reason="live eval: set CODAF_LIVE_EVAL=1")
@pytest.mark.parametrize("name", [
    pytest.param(name, marks=pytest.mark.xfail(reason=KNOWN[name], strict=False))
    if name in KNOWN else name
    for name in (os.environ.get("CODAF_READER_SETS") or UNSEEN).split(",")])
async def test_what_still_stands_on_the_list(name: str) -> None:
    for _ in range(int(os.environ.get("CODAF_READER_RUNS") or 1)):
        done = await _measure(name)
        if SETS[name]["least"]:
            assert not _problems_of(name, done)
    if not SETS[name]["least"]:
        pytest.skip("only measured: the fixed code lists few of these, or they are very vague")


# --- The grading itself, without a model ---------------------------------------------------------

@pytest.mark.parametrize(("name", "listed", "left"), [
    ("corrections_2", 30, 0), ("unseen_1_corrections", 39, 0), ("reviewer_corrections", 53, 0),
    ("practice_noes", 15, 0), ("unseen_1_noes", 39, 0), ("reviewer_noes", 53, 0),
    ("plain_1", 59, 59), ("descriptions", 34, 34),
])
def test_without_a_second_look_the_fixed_words_decide(name: str, listed: int, left: int) -> None:
    """``left``: what stands without a reader. A later message can take a no back, so only a no in
    the last message does. A correction in the same message is for the reader alone."""
    before = after = 0
    for row in SETS[name]["talks"]:
        talk, checklist = talk_of(row), _checklist(row)
        draft, _ = with_second_look(talk, None, checklist, at="now")
        before += row["fact"] in _listed(summary(talk, checklist))
        after += row["fact"] in _listed(summary(replace(talk, draft=draft), checklist))
    assert (before, after) == (listed, left)


GOOD, SEES_NOTHING, DOUBTS_ALL, NO_ANSWER = "good", "sees nothing", "doubts all", "no answer"


@pytest.mark.parametrize(("name", "reader", "change", "passes"), [
    ("unseen_1_corrections", GOOD, None, True),
    ("unseen_1_noes", SEES_NOTHING, None, True),
    ("unseen_1_corrections", SEES_NOTHING, None, False),
    ("unseen_1_noes", DOUBTS_ALL, None, False),
    ("unseen_1_corrections", NO_ANSWER, None, False),
    ("unseen_1_noes", NO_ANSWER, None, False),
    ("unseen_1_corrections", GOOD, "empty", False),
    ("unseen_1_noes", SEES_NOTHING, "empty", False),
    ("unseen_1_corrections", GOOD, "nothing listed", False),
    ("unseen_1_noes", SEES_NOTHING, "nothing listed", False),
])
async def test_only_a_reader_that_reads_passes(
    name: str, reader: str, change: str | None, passes: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def read(talk: Talk, drafted: Summary, **_: Any) -> Doubts | None:
        listed = frozenset(f for line in drafted.does_not for f in line.fact_ids)
        return None if reader == NO_ANSWER else Doubts(
            frozenset() if reader == SEES_NOTHING else listed, tip=False)

    here = sys.modules[__name__]
    monkeypatch.setattr(here, "read_again", read)
    monkeypatch.setenv("DATABRICKS_HOST", "")
    monkeypatch.setenv("DATABRICKS_TOKEN", "")
    if change == "empty":
        monkeypatch.setitem(SETS, name, {**SETS[name], "talks": []})
    if change == "nothing listed":
        monkeypatch.setattr(here, "_listed", lambda drafted: set())
    done = await _measure(name)
    assert (not _problems_of(name, done)) is passes
