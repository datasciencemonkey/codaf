"""#568: how well the second reader of the interview reads, live and opt-in (``CODAF_LIVE_EVAL=1``).

The interview may only ship if at most 1 of 40 corrections still stands as a no on the list that
the partner confirms. The talks are made up. In each the agent notes the no and then nothing more,
which is the hard case: only the fixed code and the second reader can still find the correction.

It prints for each set what the fixed code alone and both together leave on the list (misses, each
with its words), which plain noes were taken off without need, and how long a call took. One talk
is one call. A talk whose no the fixed code already opened needs none here: a no that is open
cannot get back on the list.

Credentials: ``DATABRICKS_HOST`` and ``DATABRICKS_TOKEN`` in the environment. No token is printed or
stored. ``CODAF_READER_SETS`` names the sets to run (default: the last unseen ones) and
``CODAF_READER_RUNS`` how often. At most 4 calls run at a time.
"""

from __future__ import annotations

import asyncio
import json
import os
import statistics
import time
from collections import Counter
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from codaf.validation.checklist import current_version, load_checklist
from codaf.validation.interview import Asked, Draft, Given, Heard, Summary, Talk, summary, take
from codaf.validation.interview_reader import read_again, with_second_look

LIVE = (os.environ.get("CODAF_LIVE_EVAL") or "").strip().lower() in {"1", "true", "yes"}
pytestmark = pytest.mark.skipif(not LIVE, reason="live eval: set CODAF_LIVE_EVAL=1")

SETS = json.loads(
    (Path(__file__).parents[1] / "fixtures" / "interview_second_reader.json").read_text())
CONNECTED = load_checklist("connected_isv", current_version("connected_isv"))[0]
UNSEEN = "unseen_1_corrections,unseen_1_noes"
START = "Acme Sync is a product for finance teams that works with their Databricks workspace."


def talk_of(row: dict[str, Any]) -> Talk:
    """As the app keeps it: ``take`` runs in every turn, and the agent notes only the no."""
    messages = (START, row["no"], *row.get("then", ()))
    heard = tuple(Heard(f"t{i}", text) for i, text in enumerate(messages))
    about = [(row["fact"],) if row.get("asked") else (), (row.get("next"),)]
    asked = tuple(Asked(f"t{i}", facts) for i, facts in enumerate(about) if any(facts))
    talk = Talk(Draft(track="connected_isv", description=START), heard, asked)
    for i in range(1, len(heard)):
        notes = [Given(row["fact"], "no", row.get("quote", row["no"]))] if i == 1 else []
        draft, _ = take(talk, notes, points=(), turn_id=f"t{i}", at="now")
        talk = replace(talk, draft=draft)
    return talk


def _listed(drafted: Summary) -> set[str]:
    return {f for line in drafted.does_not for f in line.fact_ids}


async def _once(row: dict[str, Any], calls: asyncio.Semaphore) -> dict[str, Any]:
    talk = talk_of(row)
    drafted = summary(talk, CONNECTED)
    if row["fact"] not in _listed(drafted):
        return {"row": row, "code": False, "both": False}
    async with calls:
        began = time.monotonic()
        doubts = await read_again(talk, drafted, host=os.environ["DATABRICKS_HOST"],
                                  token=os.environ["DATABRICKS_TOKEN"])
        took = time.monotonic() - began
    draft, _ = with_second_look(talk, doubts, CONNECTED, at="now")
    after = _listed(summary(replace(talk, draft=draft), CONNECTED))
    return {"row": row, "code": True, "both": row["fact"] in after, "seconds": took,
            "failed": doubts is None,
            "others": sorted(_listed(drafted) - after - {row["fact"]})}


async def _measure(name: str) -> dict[str, Any]:
    calls = asyncio.Semaphore(4)
    done = await asyncio.gather(*(_once(row, calls) for row in SETS[name]["talks"]))
    called = sorted(d["seconds"] for d in done if "seconds" in d)
    wrong = [d for d in done if d["both" if SETS[name]["kind"] == "corrected" else "code"]
             and (SETS[name]["kind"] == "corrected" or not d["both"])]
    print(f"\n{name}: {len(done)} talks, on the list after the fixed code"
          f" {sum(d['code'] for d in done)}, after both {sum(d['both'] for d in done)};"
          f" {len(called)} calls, {sum(d.get('failed', False) for d in done)} without an answer,"
          f" median {statistics.median(called):.1f} s, p95 {called[int(len(called) * .95)]:.1f} s,"
          f" longest {called[-1]:.1f} s")
    print("  other lines doubted:", dict(Counter(f for d in done for f in d.get("others", ()))))
    for d in done:
        if d.get("others"):
            print("  other:", d["others"], [d["row"]["no"], *d["row"].get("then", ())])
    for d in wrong:
        print("  MISSED:" if SETS[name]["kind"] == "corrected" else "  TAKEN OFF:",
              d["row"]["fact"], [d["row"]["no"], *d["row"].get("then", ())],
              "(no answer)" if d["failed"] else "")
    return {"talks": len(done), "wrong": len(wrong)}


@pytest.mark.parametrize("name", (os.environ.get("CODAF_READER_SETS") or UNSEEN).split(","))
async def test_what_still_stands_on_the_list(name: str) -> None:
    for _ in range(int(os.environ.get("CODAF_READER_RUNS") or 1)):
        got = await _measure(name)
        if name.endswith("corrections"):
            assert got["wrong"] <= got["talks"] / 40
