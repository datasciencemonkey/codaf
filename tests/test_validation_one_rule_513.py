"""One place decides what still counts (#513).

A table of rows and of what changed after them. The step, the agent, the runner, the package and the
runner's SQL guard each say whether the row still counts, and must say the same.
"""

from __future__ import annotations

import dataclasses
import inspect
import json
import re
from pathlib import Path
from typing import Any

import psycopg
import pytest

from codaf.api.validations import _question_title, stage_and_next_step, validation_view
from codaf.validation import compared, log_checks, next_step, record, runner
from codaf.validation.next_step import (
    _also_paused,
    _asked_otherwise,
    _check_again,
    _given_up,
    _never_compared,
    _readers,
    _review,
)
from codaf.validation.package import build_manifest
from codaf.validation.status import Observation, _answers
from test_validation_agent_w12 import _state
from test_validation_file_checks_w7 import SECRETS
from test_validation_file_routes_w7 import OWNER as SIGNED_IN
from test_validation_file_routes_w7 import (  # noqa: F401 - fixtures
    Owner,
    files_api,
    owner,
    pool,
)
from test_validation_package_w7 import AGENT, OUTBOX, OWNER, PRIVATE, _add_file, _observe, _ready

REF = "connected_isv@1"
OLD, NEW = "a" * 40, "b" * 40
CODE = {"repo": "acme/sync", "file_id": None, "commit_sha": OLD, "checklist": REF}
BUNDLE = {"repo": None, "file_id": "bundle", "commit_sha": None, "checklist": REF}
FORMAT, SET_BY = "connected.telemetry.format", "connected.telemetry.set_by_product"
# What a row is, and what it reads. Each failed once, for an item that nothing else shows
ROWS: dict[str, tuple[str, dict[str, Any]]] = {
    "file check": ("check_file", {"file_id": "demo"}),
    "demo reader": ("read_demo", {"file_id": "demo"}),
    "demo": ("match_evidence", {
        "file_id": "demo", "checklist": REF, "item_ids": ["connected.demo"]}),
    "diagram": ("read_diagram", {
        "file_id": "diagram", "checklist": REF, "item_ids": ["connected.diagram"]}),
    "document": ("read_diagram", {
        "file_id": "document", "checklist": REF, "item_ids": ["connected.docs"]}),
    "code": ("repo_review", {**CODE, "item_ids": [SET_BY]}),
    "newest code": ("repo_review", {**CODE, "commit_sha": None, "item_ids": [SET_BY]}),
    "bundle": ("repo_review", {**BUNDLE, "item_ids": [SET_BY]}),
    "logs": ("log_check", {"user_agent": "Acme", "checklist": REF, "item_ids": [FORMAT]}),
    "logs without a name": (
        "log_check", {"user_agent": None, "checklist": REF, "item_ids": [FORMAT]}),
}
SOURCES = {"demo": "demo", "diagram": "diagram", "document": "document", "code": "repo",
           "newest code": "repo", "bundle": "repo", "logs": "log", "logs without a name": "log"}
WITH_ITEMS = [*SOURCES]
FILES = {"file check", "demo reader", "demo", "diagram", "document", "bundle"}
_CYCLE, _FILES = "UPDATE codaf.validation_cycles SET ", "UPDATE codaf.validation_files SET "
# What changed, and the rows that count for nothing after it
CHANGES: dict[str, tuple[str, set[str]]] = {
    "nothing": ("SELECT 1", set()),
    # As ``record.remove_file`` does it
    "files removed": (_FILES + "state = 'removed'; " + _CYCLE + "source_file_id = NULL", FILES),
    "files rejected": (_FILES + "state = 'rejected', reject_code = 'no'", FILES),
    "User-Agent": ("UPDATE codaf.validations SET user_agent_product = 'Other'", {"logs"}),
    "repository": (_CYCLE + "repo = 'acme/other', source_file_id = NULL",
                   {"code", "newest code", "bundle"}),
    "bundle": (_CYCLE + "repo = NULL, source_file_id = 'document'",
               {"code", "newest code", "bundle"}),
    "commit": (_CYCLE + f"commit_sha = '{NEW}'", {"code", "newest code", "bundle"}),
    "checklist": (_CYCLE + "checklist = 'built_on@1'", set(WITH_ITEMS)),
}
# The runner lets these end: what they still find is stored, and counts for nothing
MAY_END = {("User-Agent", "logs"), ("repository", "code"), ("repository", "newest code"),
           ("repository", "bundle"), ("bundle", "code"), ("bundle", "newest code"),
           ("bundle", "bundle"), ("commit", "code"), ("commit", "newest code"),
           ("commit", "bundle")}


async def _live(conn: Any) -> bool:
    cur = await conn.execute(
        "SELECT 1 FROM codaf.validation_work w"  # noqa: S608 - a constant
        f" JOIN codaf.validation_cycles c USING (cycle_id) WHERE {runner._LIVE}")
    return await cur.fetchone() is not None


async def _who_says_it_counts(conn: Any, vid: str, name: str) -> dict[str, bool]:
    now = await record.get_validation(conn, vid, owner=OWNER)
    told = await _state(conn, validation_id=vid)
    (row,) = now.work
    said = {
        "the rule": compared.still_counts(now, row["kind"], row["input"]),
        "agent": bool(told["did_not_finish"]),
        "agent's news": bool(told["finished_since_last_message"]),
    }
    if name != "file check":  # the page asks for its file, not for its row
        said["step"] = bool(_readers(now, "failed"))
    if name in SOURCES:
        said["runner"] = bool(runner._unsettled_items(now))
        said["package"] = any(
            m["why"] == compared._FAILED and m["source"] == SOURCES[name]
            for m in build_manifest(now)[0]["not_compared"])
    return said


@pytest.mark.parametrize("change", CHANGES)
async def test_everybody_says_the_same_about_a_row_after_a_change(
    db_conn: psycopg.AsyncConnection, change: str
) -> None:
    await db_conn.execute(
        "UPDATE codaf.validation_settings SET private_volume = %s, outbox_volume = %s",
        (PRIVATE, OUTBOX))
    vid = await record.create_validation(
        db_conn, partner_name="Acme", product_name="Sync", launched_by=OWNER)
    await record.confirm_track(db_conn, vid, "connected_isv", owner=OWNER)
    await record.set_user_agent(db_conn, vid, "Acme", owner=OWNER)
    for file_id, kind in (("demo", "demo"), ("diagram", "diagram"), ("document", "other"),
                          ("bundle", "repo_bundle")):
        await _add_file(db_conn, vid, file_id, kind)
    await db_conn.execute(_FILES + "media_type = 'video/mp4' WHERE file_id = 'demo'")
    cycle = (await record.get_validation(db_conn, vid, owner=OWNER)).cycle["cycle_id"]
    said: dict[tuple[str, str, str], bool] = {}
    right: dict[tuple[str, str, str], bool] = {}
    for name, (kind, given) in ROWS.items():
        await db_conn.execute("DELETE FROM codaf.validation_work")
        await db_conn.execute(_FILES + "state = 'checked', reject_code = NULL")
        await db_conn.execute("UPDATE codaf.validations SET user_agent_product = 'Acme'")
        await db_conn.execute(
            _CYCLE + "checklist = %s, repo = %s, source_file_id = %s, commit_sha = %s",
            (REF, *((None, "bundle", None) if name == "bundle" else
                    ("acme/sync", None, None if name == "newest code" else OLD))))
        await db_conn.execute(
            "INSERT INTO codaf.validation_work (work_id, cycle_id, team_id, launched_by,"
            " kind, state, error_code, input) VALUES ('w', %s, 'default', %s, %s, 'failed',"
            " 'http_400', %s)", (cycle, OWNER, kind, json.dumps({"target": "t", **given})))
        await db_conn.execute(CHANGES[change][0])
        counts = name not in CHANGES[change][1]
        for who, says in (await _who_says_it_counts(db_conn, vid, name)).items():
            said[who, change, name] = says
            right[who, change, name] = counts
        now = await record.get_validation(db_conn, vid, owner=OWNER)
        if name in SOURCES:  # a search for an older name may end; a review of other code may not
            said["reader", change, name] = bool(compared.owed(now, kind, given, "w"))
            right["reader", change, name] = counts or (change, name) == ("User-Agent", "logs")
        said["guard", change, name] = await _live(db_conn)
        said["its twin", change, name] = compared.goes_on(now, now.work[0]["input"])
        right["guard", change, name] = right["its twin", change, name] = (
            counts or (change, name) in MAY_END)
        for over in ("sent_at", "closed_at"):
            await db_conn.execute(_CYCLE + f"{over} = NOW()")  # noqa: S608 - a constant
            assert not await _live(db_conn)
            await db_conn.execute(_CYCLE + f"{over} = NULL")  # noqa: S608 - a constant
    wrong = {key: says for key, says in said.items() if says != right[key]}
    assert not wrong


# --- The answers that count -------------------------------------------------------------------


async def test_everybody_takes_the_same_newest_answers(db_conn: psycopg.AsyncConnection) -> None:
    """The status, the rows on the page and in the agent, and the package's evidence."""
    vid = await _ready(db_conn)
    await record.set_source(db_conn, vid, repo="acme/sync", commit_sha=OLD, owner=OWNER)
    item = "connected.uc.namespace"  # the code, the logs, a demo and a document can show it
    for source, subject, said, evidence in (
        ("demo", "demo1", "contradicts", {}), ("demo", "demo1", "supports", {}),
        ("demo", "demo1", "unusable", {}),
        ("document", "doc1", "supports", {}), ("document", "doc1", "not_found", {}),
        ("repo", OLD, "supports", {}), ("repo", NEW, "contradicts", {}),
        # Another window is another subject, but the same logs
        ("log", "2026-01", "contradicts", {"user_agent": AGENT}),
        ("log", "2026-02", "not_found", {"user_agent": AGENT}),
        ("log", "2026-03", "contradicts", {"user_agent": "Other"}),
    ):
        await _observe(db_conn, vid, item, source, subject, said, **evidence)
    now = await record.get_validation(db_conn, vid, owner=OWNER)
    right = {("demo", "supports"), ("document", "not_found"), ("repo", "supports"),
             ("log", "not_found")}
    counting = [o for o in compared.counting(now) if o["item_id"] == item]
    assert len(counting) == 4 and {(o["source"], o["observation"]) for o in counting} == right
    packaged = next(i for i in build_manifest(now)[0]["items"] if i["id"] == item)["evidence"]
    assert len(packaged) == 4 and {(e["source"], e["observation"]) for e in packaged} == right
    shown = next(i for i in validation_view(now).items if i.item_id == item).evidence
    assert len(shown) == 4
    seen = [Observation(o["observation_id"], o["item_id"], o["source"], o["subject"],
                        o["observation"], o["evidence"]) for o in now.observations]
    assert _answers(seen, now.basis)[item] == {source: {said} for source, said in right}
    assert next(r.status for r in now.results if r.item.id == item) == "verified"


# --- No warehouse -----------------------------------------------------------------------------

CODES = ("no_running_warehouse", "warehouse_not_running")
ROOT = Path(__file__).parents[1]


@pytest.mark.parametrize("code", CODES)
@pytest.mark.parametrize("state", ["waiting", "failed"])
async def test_every_place_knows_both_codes_for_no_warehouse(
    db_conn: psycopg.AsyncConnection, code: str, state: str
) -> None:
    vid = await _ready(db_conn)
    await db_conn.execute("UPDATE codaf.validation_cycles SET number = 2")
    await db_conn.execute("DELETE FROM codaf.validation_work WHERE kind <> 'log_check'")
    await db_conn.execute(
        "UPDATE codaf.validation_work SET state = %s, error_code = %s, waiting_for = %s,"
        " due_at = CASE WHEN %s THEN NOW() + INTERVAL '5 minutes' END",
        (state, code, *((("time", True)) if state == "waiting" else (None, False))))
    now = await record.get_validation(db_conn, vid, owner=OWNER)
    assert compared.unfinished(now) == []  # it holds nobody up
    assert {source for _, source, _ in compared.tried_in_vain(now)} == {"log"}
    assert {m["why"] for m in compared.not_compared(now) if m["source"] == "log"} == {
        "No SQL warehouse was running."}
    row = next(w for w in now.work if w["kind"] == "log_check")
    assert _given_up(now, row, FORMAT)
    assert "no SQL warehouse is running" in _review(now).text
    assert _never_compared(dataclasses.replace(now, results=[
        r for r in now.results if any("log" in group for group in r.item.proof)
        and not {"demo", "diagram", "document"} & {s for group in r.item.proof for s in group}
    ])) is None
    assert "No SQL warehouse is running" in _check_again([row]).text
    told = await _state(db_conn, validation_id=vid)
    (said,) = told["waiting" if state == "waiting" else "did_not_finish"]
    assert "No SQL warehouse" in said["why"]


def test_the_page_and_the_search_know_the_same_two_codes() -> None:
    words = (ROOT / "frontend/src/validation/waits.ts").read_text()
    listed = re.search(r"const WAREHOUSE: [^=]+= \[(.+)\];", words)
    assert listed is not None and set(re.findall(r'"(\w+)"', listed[1])) == set(CODES)
    assert set(re.findall(r"^  (\w+): NO_WAREHOUSE,$", words, re.MULTILINE)) == set(CODES)
    source = inspect.getsource(log_checks)
    assert set(re.findall(r'TemporaryFailure\("(\w*warehouse\w*)"', source)) == set(CODES)
    assert set(compared.NO_WAREHOUSE) == set(CODES)


# --- What each place got wrong ----------------------------------------------------------------


async def _row(conn: Any, vid: str, name: str, kind: str, state: str, **given: Any) -> None:
    now = await record.get_validation(conn, vid, owner=OWNER)
    await conn.execute(
        "INSERT INTO codaf.validation_work (work_id, cycle_id, team_id, launched_by, kind, state,"
        " error_code, input, leader_epoch, waiting_for)"
        " VALUES (%s, %s, 'default', %s, %s, %s, %s, %s, %s, %s)",
        (name, now.cycle["cycle_id"], OWNER, kind, state,
         "http_400" if state == "failed" else None, json.dumps({"target": name, **given}),
         1 if state == "running" else None, "owner" if state == "waiting" else None))


async def test_failures_of_an_older_commit_are_no_tries_of_the_new_one(
    db_conn: psycopg.AsyncConnection,
) -> None:
    """Two of them let the package go out before anybody was asked to try the new commit."""
    vid = await _ready(db_conn)
    await record.set_source(db_conn, vid, repo="acme/sync", commit_sha=OLD, owner=OWNER)
    await db_conn.execute("DELETE FROM codaf.validation_work")
    old = {**CODE, "item_ids": [SET_BY]}
    await _row(db_conn, vid, "w1", "repo_review", "failed", **old)
    await _row(db_conn, vid, "w2", "repo_review", "failed", **old)

    async def tries() -> int:
        now = await record.get_validation(db_conn, vid, owner=OWNER)
        return next(m["tries"] for m in compared.not_compared(now)
                    if (m["item_id"], m["source"]) == (SET_BY, "repo"))

    assert await tries() == 2
    await db_conn.execute(_CYCLE + "commit_sha = %s", (NEW,))
    assert await tries() == 0
    await _row(db_conn, vid, "w3", "repo_review", "failed", **{**old, "commit_sha": NEW})
    assert await tries() == 1


async def test_a_failed_review_of_an_older_commit_does_not_settle_changed_words(
    db_conn: psycopg.AsyncConnection,
) -> None:
    vid = await _ready(db_conn)
    await record.set_source(db_conn, vid, repo="acme/sync", commit_sha=NEW, owner=OWNER)
    await db_conn.execute("DELETE FROM codaf.validation_work")
    now = await record.get_validation(db_conn, vid, owner=OWNER)
    await _observe(db_conn, vid, SET_BY, "repo", NEW, "supports",
                   asked_with=compared.asked_with(now, "repo", NEW))
    await record.confirm_expectations(db_conn, vid, "Other words", owner=OWNER)
    now = await record.get_validation(db_conn, vid, owner=OWNER)
    assert compared.could_differ(now) == {SET_BY}
    asked = {"item_ids": [SET_BY], "asked_with": compared.asked_with(now, "repo", NEW)}
    await _row(db_conn, vid, "w1", "repo_review", "failed", **CODE, **asked)
    now = await record.get_validation(db_conn, vid, owner=OWNER)
    assert compared.could_differ(now) == {SET_BY}  # it was the older commit
    # And while such a review still runs, the owner is asked all the same
    await _row(db_conn, vid, "w0", "repo_review", "running", **CODE)
    assert _asked_otherwise(await record.get_validation(db_conn, vid, owner=OWNER))
    await _row(db_conn, vid, "w2", "repo_review", "failed", **{**CODE, "commit_sha": NEW}, **asked)
    now = await record.get_validation(db_conn, vid, owner=OWNER)
    assert compared.could_differ(now) == set()


async def test_the_progress_leaves_out_what_no_longer_counts(
    db_conn: psycopg.AsyncConnection,
) -> None:
    vid = await _ready(db_conn)
    await db_conn.execute("DELETE FROM codaf.validation_work")
    await record.set_source(db_conn, vid, repo="acme/sync", commit_sha=NEW, owner=OWNER)
    await db_conn.execute("DELETE FROM codaf.validation_work")
    await _row(db_conn, vid, "w1", "repo_review", "running", **{**CODE, "item_ids": [SET_BY]})
    await _row(db_conn, vid, "w2", "log_check", "ready", user_agent="Older", item_ids=[FORMAT])

    async def progress() -> tuple[int, int] | None:
        return (await record.get_validation(db_conn, vid, owner=OWNER)).comparison

    assert await progress() is None
    await _row(db_conn, vid, "w3", "log_check", "ready", user_agent=AGENT, item_ids=[FORMAT])
    assert await progress() == (0, 1)


@pytest.mark.parametrize("looked_up", [False, True])
async def test_a_commit_that_could_not_be_looked_up_was_a_look(
    db_conn: psycopg.AsyncConnection, looked_up: bool
) -> None:
    """In a later check: the next try, which finds the commit, must not hold the owner again."""
    vid = await _ready(db_conn)
    await db_conn.execute(_CYCLE + "number = 2, repo = 'acme/sync', commit_sha = %s",
                          (NEW if looked_up else None,))
    await db_conn.execute("DELETE FROM codaf.validation_work")
    running = {**CODE, "commit_sha": NEW if looked_up else None, "item_ids": [SET_BY]}
    await _row(db_conn, vid, "w2", "repo_review", "running", **running)
    now = await record.get_validation(db_conn, vid, owner=OWNER)
    assert [w["work_id"] for w in compared.unfinished(now)] == ["w2"]
    # A look at another commit, or for another name, is none
    await _row(db_conn, vid, "w0", "repo_review", "failed", **CODE)
    await _row(db_conn, vid, "w3", "log_check", "ready", user_agent=AGENT)
    await _row(db_conn, vid, "w4", "log_check", "failed", user_agent="Older")
    now = await record.get_validation(db_conn, vid, owner=OWNER)
    assert {w["work_id"] for w in compared.unfinished(now)} == {"w2", "w3"}
    await _row(db_conn, vid, "w1", "repo_review", "failed", **{**CODE, "commit_sha": None})
    now = await record.get_validation(db_conn, vid, owner=OWNER)
    assert [w["work_id"] for w in compared.unfinished(now)] == ["w3"]


async def test_a_search_without_a_name_is_replaced_by_the_one_for_the_name(
    db_conn: psycopg.AsyncConnection,
) -> None:
    """Both count, and the later one has all items of the first. The alert of a renewal waited for
    the first one for good."""
    vid = await _ready(db_conn)
    await db_conn.execute("DELETE FROM codaf.validation_work")
    await _row(db_conn, vid, "w1", "log_check", "failed", user_agent=None, item_ids=[FORMAT])
    now = await record.get_validation(db_conn, vid, owner=OWNER)
    assert runner._unsettled_items(now) == {FORMAT}
    await _row(db_conn, vid, "w2", "log_check", "done", user_agent=AGENT, item_ids=[FORMAT])
    now = await record.get_validation(db_conn, vid, owner=OWNER)
    assert runner._unsettled_items(now) == set()


async def test_the_step_counts_the_tries_as_the_package_does(
    db_conn: psycopg.AsyncConnection,
) -> None:
    """A search without a name read the same as the one after it, so together they are two tries."""
    vid = await _ready(db_conn)
    await db_conn.execute("DELETE FROM codaf.validation_work")
    await _row(db_conn, vid, "w0", "log_check", "failed", user_agent="Older", item_ids=[FORMAT])
    await _row(db_conn, vid, "w1", "log_check", "failed", user_agent=None, item_ids=[FORMAT])
    await _row(db_conn, vid, "w2", "log_check", "failed", user_agent=AGENT, item_ids=[FORMAT])
    await db_conn.execute("DELETE FROM codaf.validation_observations WHERE item_id = %s", (FORMAT,))
    now = await record.get_validation(db_conn, vid, owner=OWNER)
    (row,) = _readers(now, "failed")
    assert row["work_id"] == "w2" and _given_up(now, row, FORMAT)
    assert [m["tries"] for m in compared.not_compared(now) if m["item_id"] == FORMAT
            and m["source"] == "log"] == [2]


@pytest.mark.parametrize("state", ["running", "waiting"])
async def test_what_no_longer_counts_holds_nobody_up(
    db_conn: psycopg.AsyncConnection, state: str
) -> None:
    """It was started before the change and ends by itself. The step said "being compared", or
    asked for a sign-in, for something that nobody needs any more."""
    vid = await _ready(db_conn)
    await db_conn.execute("DELETE FROM codaf.validation_work")
    if state == "waiting":  # a sign-in is asked for while something is still to be shown
        await db_conn.execute("DELETE FROM codaf.validation_observations")

    async def step() -> str:
        now = await record.get_validation(db_conn, vid, owner=OWNER)
        return stage_and_next_step(now)[1].text

    free = await step()
    outdated: list[tuple[str, dict[str, Any]]] = [
        ("log_check", {"user_agent": "Older", "item_ids": [FORMAT]}),
        ("repo_review", {**CODE, "item_ids": [SET_BY]}), ("propose_track", {}),
    ]
    for kind, given in outdated:
        await _row(db_conn, vid, kind, kind, "running", **given)
        if state == "waiting":
            await db_conn.execute("UPDATE codaf.validation_work SET state = 'waiting',"
                                  " waiting_for = 'owner', leader_epoch = NULL")
        assert await step() == free, kind
    await _row(db_conn, vid, "w", "log_check", state, user_agent=AGENT, item_ids=[FORMAT])
    assert await step() != free


@pytest.mark.parametrize("running", [True, False])
async def test_the_agent_leaves_out_work_that_no_longer_counts(
    db_conn: psycopg.AsyncConnection, running: bool
) -> None:
    """Running, waiting, not started and failed, in the open validation and in the others."""
    vid = await _ready(db_conn)
    await db_conn.execute("DELETE FROM codaf.validation_work")

    async def told() -> dict[str, Any]:
        now = await _state(db_conn, validation_id=vid, running=running)
        return {name: now[name] for name in (
            "running", "not_started", "waiting", "did_not_finish", "finished_since_last_message")}

    nothing = await told()
    assert not any(nothing.values())
    await _row(db_conn, vid, "w1", "propose_track", "failed")  # the partner chose the type since
    await _row(db_conn, vid, "w2", "log_check", "running", user_agent="Older")
    await _row(db_conn, vid, "w3", "repo_review", "waiting", **CODE)
    await _row(db_conn, vid, "w4", "log_check", "failed", user_agent="Older")
    assert await told() == nothing
    other = await record.create_validation(
        db_conn, partner_name="Acme", product_name="Other", launched_by=OWNER)
    (line,) = (await _state(db_conn, validation_id=other))["other_validations"]
    assert line["finished_not_told_yet"] == 0
    await _row(db_conn, vid, "w5", "log_check", "failed", user_agent=AGENT)
    await _row(db_conn, vid, "w6", "log_check", "running", user_agent=AGENT)
    now = await told()  # a later search took over, but that the first one ended is news
    assert len(now["running" if running else "not_started"]) == 1 and not now["did_not_finish"]
    assert len(now["finished_since_last_message"]) == 1


async def test_a_paused_comparison_is_told_while_only_an_outdated_one_runs(
    db_conn: psycopg.AsyncConnection,
) -> None:
    vid = await _ready(db_conn)
    await db_conn.execute("DELETE FROM codaf.validation_work")
    await _row(db_conn, vid, "w1", "log_check", "waiting", user_agent=AGENT, item_ids=[FORMAT])
    await db_conn.execute("UPDATE codaf.validation_work SET error_code = 'http_401'")
    await _row(db_conn, vid, "w2", "repo_review", "running", **CODE)
    now = await record.get_validation(db_conn, vid, owner=OWNER)
    step = stage_and_next_step(now)[1]
    assert "sign-in" in _also_paused(now, step.model_copy(update={"text": "Wait."})).text


async def test_a_cancelled_row_takes_nothing_over(db_conn: psycopg.AsyncConnection) -> None:
    vid = await _ready(db_conn)
    await db_conn.execute("DELETE FROM codaf.validation_work")
    await _row(db_conn, vid, "w1", "log_check", "failed", user_agent=AGENT)
    await _row(db_conn, vid, "w2", "log_check", "cancelled", user_agent=AGENT)
    now = await record.get_validation(db_conn, vid, owner=OWNER)
    assert [w["work_id"] for w in compared.newest_rows(now)] == ["w1"]


async def test_nothing_found_in_a_removed_file_asks_for_no_new_evidence(
    db_conn: psycopg.AsyncConnection,
) -> None:
    vid = await _ready(db_conn)
    await db_conn.execute("DELETE FROM codaf.validation_observations")
    await _observe(db_conn, vid, "connected.docs", "document", "doc1", "not_found")

    async def in_vain() -> bool:
        now = await record.get_validation(db_conn, vid, owner=OWNER)
        return runner._looked_for_in_vain(
            now, next(r for r in now.results if r.item.id == "connected.docs"))

    assert await in_vain()
    await record.remove_file(db_conn, vid, "doc1", owner=OWNER)
    assert not await in_vain()


async def test_a_search_for_an_older_version_of_the_checklist_owes_nothing(
    db_conn: psycopg.AsyncConnection,
) -> None:
    """The next version can have the same items."""
    now = await record.get_validation(db_conn, await _ready(db_conn), owner=OWNER)
    given = ROWS["logs"][1]
    assert compared.owed(now, "log_check", given, "w") == [FORMAT]
    assert compared.owed(now, "log_check", {**given, "checklist": "connected_isv@0"}, "w") == []


# --- The next step, wherever it is read ---------------------------------------------------------


async def test_the_step_the_list_and_the_agent_say_the_same(owner: Owner) -> None:  # noqa: F811
    """From the first word to a question after the send, over the real routes."""
    said: list[tuple[str, str]] = []

    async def agree(code: str) -> None:
        page = await owner.ok("GET", "")
        (card,) = (await owner.client.get("/api/validations")).json()["validations"]
        async with owner.pool.connection() as conn:
            told = await _state(conn, owner=SIGNED_IN, validation_id=owner.vid)
            now = await record.get_validation(conn, owner.vid, owner=SIGNED_IN)
        stage, step = next_step.stage_and_next_step(
            now, package_approved=code == "send_package",
            has_open_place=lambda _: code == "look", title_of=_question_title)
        assert step.code == {"look": "review_package"}.get(code, code), step.text
        assert page["next_step"] == card["next_step"] == step.model_dump()
        assert page["stage"] == card["stage"] == stage
        assert told["next_step"]["what"] == step.text
        assert told["next_step"]["item_id"] == step.item_id
        assert told["stage"] == (stage if now.is_open else "in the owner's outbox")
        said.append((stage, step.text))

    async def demo_says(answer: str, **evidence: Any) -> None:
        demo = next(f["file_id"] for f in await owner.rows()
                    if (f["kind"], f["state"]) == ("demo", "checked"))
        now = await record.get_validation(owner.pool, owner.vid, owner=SIGNED_IN)
        await record.add_observation(
            owner.pool, cycle_id=now.cycle["cycle_id"], work_id=f"w{len(said)}",
            item_id="connected.demo", source="demo", subject=demo, observation=answer,
            evidence=evidence)

    await agree("describe_expectations")
    await owner.ok("PUT", "/expectations", {"text": "It copies tables."})
    await owner.upload("demo", "bad.mp4", b"no clip")
    await owner.pool_run(_FILES + "state = 'rejected', reject_code = 'broken_file'")
    await agree("upload_demo")
    await owner.ready()
    await agree("review_package")
    await demo_says("contradicts")
    await agree("fix_item")
    await demo_says("supports")
    logs = "UPDATE codaf.validation_work SET state = %s, leader_epoch = 1 WHERE kind = 'log_check'"
    await owner.pool_run(logs, "running")
    await agree("wait_for_checks")
    await owner.pool_run(logs, "done")
    await demo_says("supports", reasoning="It shows " + SECRETS["databricks_pat"])
    await agree("look")
    seen = (await owner.ok("GET", "/package"))["seen_secrets"][0]
    await owner.ok("PUT", "/package/seen-secret", {
        **{k: seen[k] for k in ("file_id", "start_s", "page", "kinds")}, "not_real": True})
    approve = {"manifest_sha256": (await owner.ok("GET", "/package"))["manifest_sha256"]}
    await owner.ok("POST", "/package/approve", approve)
    await agree("send_package")
    await owner.ok("POST", "/package/send", approve)
    await agree("wait_for_databricks")
    await owner.ok("POST", "/questions", {
        "questions": [{"words": "Which tables?", "item_id": "connected.demo"}]})
    await agree("answer_databricks")
    assert len(set(said)) == len(said) == 9
