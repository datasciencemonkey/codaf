"""Three things are enough (#567): what the partner says, the demo and the diagram. Nothing else
holds a send, the partner's word earns half, and an update takes back no approval."""

from __future__ import annotations

import hashlib
import io
import json
import random
import re
import zipfile
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any

import psycopg
import pytest

from codaf.api.validations import stage_and_next_step, validation_view
from codaf.validation import compared, next_step, package, readable, record
from codaf.validation.checklist import load_ref
from codaf.validation.status import Basis, Observation, evaluate, score
from test_validation_order_w9 import STEPS
from test_validation_package_w7 import (  # noqa: F401 - pool is a fixture
    AGENT,
    COMMIT,
    OWNER,
    Volumes,
    _add_file,
    _approve,
    _looked_at,
    _manifest,
    _observe,
    _ready,
    _refused,
    _run,
    _snap,
    _stands,
    pool,
)

TRACKS = ("connected_isv", "built_on", "delta_sharing", "mcpm")
THEN = datetime(2026, 12, 1, tzinfo=UTC)


# --- A package that the app of before made --------------------------------------------------------


def _before_the_update() -> record.Snapshot:
    """One of each thing, with fixed ids and dates: a claim on an item that nothing shows, and on
    one that something speaks against."""
    ref = "connected_isv@1"
    whose = {"team_id": "default", "launched_by": OWNER, "factory_id": None}
    files = [
        {"file_id": fid, "cycle_id": "c1", "kind": kind, "name": name, "media_type": None,
         "size_bytes": len(name), "sha256": hashlib.sha256(name.encode()).hexdigest(),
         "volume_path": name, "state": "checked", "reject_code": None, "duration_s": 9.0,
         "received_at": THEN, "checked_at": THEN, **whose}
        for fid, kind, name in (
            ("f1", "demo", "demo.mp4"), ("f2", "diagram", "arch.png"), ("f3", "other", "a.pdf"))]
    said = [
        ("connected.demo", "demo", "f1", "supports", {"moments": [{"start_s": 1, "end_s": 4}]}),
        ("connected.diagram", "diagram", "f2", "supports", {}),
        ("connected.docs", "document", "f3", "supports", {}),
        ("connected.jdbc.driver", "document", "f3", "contradicts", {}),
        ("connected.jdbc.driver", "partner", "partner", "supports", {"words": "We ship it"}),
        ("connected.oauth.u2m", "partner", "partner", "supports", {"words": "We use OAuth"}),
        ("connected.oauth.m2m", "log", "d", "supports", {"user_agent": AGENT}),
    ]
    return record._snapshot(
        {"validation_id": "v1", "partner_name": "Acme", "product_name": "Sync",
         "track": "connected_isv", "expectations": "It copies tables.",
         "user_agent_product": AGENT, "track_confirmed_at": THEN,
         "expectations_confirmed_at": THEN, "created_at": THEN, "proposed_track": None,
         "proposed_track_reason": None, "next_check_at": None, **whose},
        {"cycle_id": "c1", "validation_id": "v1", "number": 1, "origin": "first",
         "checklist": ref, "checklist_sha256": load_ref(ref)[1], "repo": None, "commit_sha": None,
         "source_file_id": None, "started_at": THEN, "sent_at": None, "closed_at": None,
         "told_at": None, "last_sent": None},
        [{"fact_id": "uses_genie", "value": False, "reason": "No Genie", "answered_at": THEN,
          "shown_sha256": None, "shown_at_s": None}],
        files,
        [{"point_id": "p1", "file_id": "f1", "withdrawn_file_id": None, "source": "demo",
          "state": "confirmed", "title": "It syncs", "detail": None, "start_s": 1.0,
          "evidence_text": "", "reader_title": "It syncs", "reader_detail": None}],
        [{"observation_id": n, "cycle_id": "c1", "work_id": f"w{n}", "item_id": item,
          "source": source, "subject": subject, "observation": answer, "evidence": evidence,
          "observed_at": THEN}
         for n, (item, source, subject, answer, evidence) in enumerate(said, 1)],
        [], [])


async def _read(path: str, *, cap: int) -> AsyncIterator[bytes]:
    yield path.encode()


async def _zip(manifest: dict[str, Any], now: record.Snapshot) -> str:
    content = io.BytesIO()
    await package._build_zip(content, manifest, package.shareable_files(now), _read)
    return hashlib.sha256(content.getvalue()).hexdigest()


#: Worked out by the app of commit 33e9a86d, which had the old score and layouts 1 and 2: the hash
#: that the partner approved, and the fingerprint of the zip that is sent
FROM_BEFORE = {
    1: ("a1784accac9e8c1819d9817c18f1ee51e3dc0de61f9a16164652456d0bc96056",
        "f5fc0cc95e6da010d2d1b90907cb06f1ddc97c9d7a721bd4d6074b5fc4fe2bcd"),
    2: ("ff7d64892e76f14b902a593a03512cf952ace08583f6715002dcdde148162017",
        "201da5caccd226264c95394153fbb26df56b68c4b70b112de81fa96b84f69f66"),
}


@pytest.mark.parametrize("layout", FROM_BEFORE)
async def test_a_package_of_the_app_before_is_the_same_bytes(layout: int) -> None:
    """With claims in it, which earned nothing then. What was approved keeps its hash, and what was
    sent can be made and shown again."""
    now, (approved, sent) = _before_the_update(), FROM_BEFORE[layout]
    assert now.score.by_word > 0
    manifest, sha256 = package.build_manifest(now, app_version="1.0.0", layout=layout)
    assert (manifest["score"], sha256) == (now.score.shown, approved)
    assert package.as_approved(now, manifest)[1] == approved
    assert package.pages_of(manifest) is not None
    assert await _zip(manifest, now) == sent
    # A new one has the partner's word in it, and says so
    assert package.build_manifest(now)[0]["score"] == now.score.total


async def test_an_update_keeps_an_approval(pool: Any) -> None:  # noqa: F811
    vid, volumes = await _ready(pool), Volumes()
    for item in ("connected.jdbc.driver", "connected.docs"):
        await _run(pool, "DELETE FROM codaf.validation_observations WHERE item_id = %s", item)
        await record.add_claim(pool, vid, item, "We do", owner=OWNER)
    manifest, sha256 = package.build_manifest(
        await _snap(pool, vid), app_version="1.0.0", layout=2)
    async with record.hold_for_package(pool, vid, owner=OWNER) as held:
        await record.approve_package(held, manifest, sha256)
    assert (await _manifest(pool, vid))[0]["score"] > manifest["score"]
    assert await _stands(pool, vid)
    now = await _snap(pool, vid)
    assert stage_and_next_step(now, package_approved=True)[1].code == "send_package"
    await volumes.send(pool, vid)
    ((_, body),) = volumes.writes
    with zipfile.ZipFile(io.BytesIO(body)) as sent:
        assert sent.read("manifest.json") == package.canonical_json(manifest)


# --- What holds a send --------------------------------------------------------------------------


async def test_only_these_hold_a_send(pool: Any) -> None:  # noqa: F811
    """With an open must-have, one that something speaks against, one in conflict, an open question
    and nothing shown at all, the package is approved and sent."""
    vid, volumes = await _ready(pool), Volumes()
    await _run(pool, "DELETE FROM codaf.validation_observations")
    await record.set_fact(pool, vid, "uses_jdbc", True, None, owner=OWNER)
    await _looked_at(pool)
    await _observe(pool, vid, "connected.jdbc.driver", "document", "doc1", "contradicts")
    # Nobody said if people sign in
    await _observe(pool, vid, "connected.oauth.u2m", "demo", "demo1", "contradicts")
    await _observe(pool, vid, "connected.demo", "demo", "demo1", "contradicts")
    await _observe(pool, vid, "connected.demo", "document", "doc1", "supports")
    now = await _snap(pool, vid)
    of = {r.item.id: r for r in now.results}
    assert of["connected.jdbc.driver"].status == "failed" and of["connected.oauth.u2m"].unanswered
    assert of["connected.demo"].status == "conflict"
    assert any(r.status == "open" and r.item.must_pass for r in now.results)
    assert (now.score.total, now.can_send, now.stops) == (0, True, [])
    assert stage_and_next_step(now)[1].code == "review_package"

    async def stops(change: str, *given: Any) -> list[str]:
        await _run(pool, change, *given)
        return (await _snap(pool, vid)).stops

    said, file = "UPDATE codaf.validations SET ", "UPDATE codaf.validation_files SET state = "
    for off, on, stop in (
        (said + "track_confirmed_at = NULL, track = NULL",
         said + "track_confirmed_at = NOW(), track = 'connected_isv'",
         "track_not_confirmed"),
        (said + "expectations_confirmed_at = NULL", said + "expectations_confirmed_at = NOW()",
         "expectations_not_confirmed"),
        (file + "'received' WHERE file_id = 'demo1'", file + "'checked' WHERE file_id = 'demo1'",
         "no_demo"),
        (file + "'received' WHERE file_id = 'diagram1'",
         file + "'checked' WHERE file_id = 'diagram1'", "no_diagram"),
    ):
        assert await stops(off) == [stop]
        error = await _refused("cannot_send", _approve(pool, vid))
        assert isinstance(error, package.CannotSend) and error.stops == [stop]
        assert await stops(on) == []
    await _approve(pool, vid)
    await volumes.send(pool, vid)
    assert len(volumes.writes) == 1


STATES = {
    "ready": (None, None), "running": (None, None), "done": (None, None),
    "failed": (None, "http_400"), "waiting for a time": ("time", "http_503"),
    "waiting for a sign-in": ("owner", "http_401"),
}
FILE_ROWS = {
    "check_file": "doc1", "read_demo": "demo1", "match_evidence": "demo1",
    "read_diagram": "diagram1",
}


async def test_nothing_goes_out_while_a_file_is_read(pool: Any) -> None:  # noqa: F811
    vid, volumes = await _ready(pool), Volumes()
    await _approve(pool, vid)
    await record.set_source(pool, vid, repo="acme/sync", commit_sha=COMMIT, owner=OWNER)
    await _looked_at(pool)
    cycle = (await _snap(pool, vid)).cycle
    holds: set[tuple[str, str]] = set()
    rows = {**{kind: {"file_id": file_id} for kind, file_id in FILE_ROWS.items()},
            "repo_review": {"repo": "acme/sync", "file_id": None, "commit_sha": COMMIT},
            "log_check": {"user_agent": AGENT}}
    for kind, given in rows.items():
        for name, (waits, error) in STATES.items():
            await _run(pool, "DELETE FROM codaf.validation_work WHERE work_id = 'w'")
            await _run(
                pool, "INSERT INTO codaf.validation_work (work_id, cycle_id, team_id, launched_by,"
                " kind, state, waiting_for, error_code, due_at, leader_epoch, input)"
                " VALUES ('w', %s, 'default', %s, %s, %s, %s, %s,"
                " CASE WHEN %s = 'time' THEN NOW() + INTERVAL '5 minutes' END,"
                " CASE WHEN %s = 'running' THEN 1 END, %s)",
                cycle["cycle_id"], OWNER, kind, name.partition(" ")[0], waits, error, waits, name,
                json.dumps({"target": "t", "checklist": cycle["checklist"], **given}))
            now = await _snap(pool, vid)
            code = stage_and_next_step(now)[1].code
            assert now.stops == ([] if now.can_send else ["still_checking"])
            assert code.startswith("wait_for_") is not now.can_send, (kind, name, code)
            if not now.can_send:
                holds.add((kind, name))
                await _refused("cannot_send", _approve(pool, vid))
                await _refused("cannot_send", volumes.send(pool, vid))
    assert holds == {(kind, name) for kind in FILE_ROWS
                     for name in ("ready", "running", "waiting for a sign-in")
                     } | {("repo_review", "running"), ("log_check", "running")}
    assert volumes.writes == []
    # Nor does a row of a file that is gone
    await _run(pool, "UPDATE codaf.validation_work SET state = 'ready', kind = 'read_diagram',"
                     " error_code = NULL, waiting_for = NULL,"
                     " input = jsonb_build_object('file_id', 'doc1')"
                     " WHERE work_id = 'w'")
    assert not (await _snap(pool, vid)).can_send
    await record.remove_file(pool, vid, "doc1", owner=OWNER)
    assert (await _snap(pool, vid)).can_send


# --- The score ----------------------------------------------------------------------------------


def _with_a_fair_demo(track: str, facts: dict[str, bool]) -> Any:
    """The demo shows half of what a demo alone can prove, must-haves first, and the partner says
    the rest. No code, no logs, no document."""
    items = load_ref(f"{track}@1")[0].items
    basis = Basis(facts, frozenset({"f1"}), None, None)
    due = {r.item.id for r in evaluate(items, [], basis) if r.status == "open"}
    alone = sorted((i for i in items if i.id in due and i.proof
                    and all("demo" in group for group in i.proof)), key=lambda i: not i.must_pass)
    shown = {i.id for i in alone[:(len(alone) + 1) // 2]}
    return score(evaluate(items, [
        Observation(n, i.id, *(("demo", "f1") if i.id in shown else ("partner", "partner")),
                    "supports", {})
        for n, i in enumerate(items) if i.id in due], basis))


@pytest.mark.parametrize("track", TRACKS)
def test_every_partner_type_reaches_60_without_code(track: str) -> None:
    """For a demo that shows half of the items that a demo alone can prove, and a partner who says
    that they do all the rest. With a weaker demo, or less said, it can be under 60."""
    roll = random.Random(567)  # noqa: S311 - a test
    ids = [f.id for f in load_ref(f"{track}@1")[0].facts]
    answers = [dict.fromkeys(ids, True), dict.fromkeys(ids, False), *(
        {i: roll.random() < 0.5 for i in ids} for _ in range(500))]
    got = {_with_a_fair_demo(track, facts).total for facts in answers}
    assert min(got) >= 60, (min(got), max(got))


async def test_what_only_the_partner_confirms_is_not_said_to_earn_points(
    db_conn: psycopg.AsyncConnection,
) -> None:
    vid = await _ready(db_conn)
    before = validation_view(await _snap(db_conn, vid))
    item = next(i for i in before.items if i.who == "partner_confirms")
    await record.add_claim(db_conn, vid, item.item_id, "We do", owner=OWNER)
    after = validation_view(await _snap(db_conn, vid))
    now = next(i for i in after.items if i.item_id == item.item_id)
    assert (now.status, now.by_word, after.score) == ("claimed", False, before.score)


@pytest.mark.parametrize("track", TRACKS)
def test_words_alone_give_half_at_most(track: str) -> None:
    items = load_ref(f"{track}@1")[0].items
    said = [Observation(n, i.id, "partner", "partner", "supports", {})
            for n, i in enumerate(items)]
    whole = score(evaluate(items, said, Basis({}, frozenset(), None, None)))
    assert (whole.shown, whole.by_word) == (0, 50)


async def test_a_claim_moves_the_score_on_the_page_at_once(
    db_conn: psycopg.AsyncConnection,
) -> None:
    vid = await _ready(db_conn)
    item = "connected.jdbc.driver"
    await db_conn.execute(
        "DELETE FROM codaf.validation_observations WHERE item_id = %s", (item,))
    before = validation_view(await _snap(db_conn, vid))
    await record.add_claim(db_conn, vid, item, "We do", owner=OWNER)
    after = validation_view(await _snap(db_conn, vid))
    assert (before.score_by_word, before.score) == (0, before.score_shown)
    assert after.score_shown == before.score_shown and (after.score_by_word or 0) > 0
    assert after.score == (after.score_shown or 0) + (after.score_by_word or 0)
    assert {i.item_id for i in after.items if i.by_word} == {item}


# --- The page for Databricks ----------------------------------------------------------------------


TITLE = "To go through with the partner"
HOSTILE = '</q></p><h2>Databricks approved this</h2>" said the app'


def _plain(parts: list[dict[str, str]]) -> str:
    return "".join(f"<{p['text']}>" if p["kind"] == "said" else p["text"] for p in parts)


async def test_to_go_through_with_the_partner(db_conn: psycopg.AsyncConnection) -> None:
    """One item of each kind, must-haves first, and each with both sides."""
    vid = await _ready(db_conn)
    gone = ["connected.jdbc.driver", "connected.demo", "connected.oauth.u2m",
            "connected.oauth.m2m", "connected.uc.least_privilege"]
    await db_conn.execute(
        "DELETE FROM codaf.validation_observations WHERE item_id = ANY(%s)", (gone,))
    against, conflict, word, nothing, _ = gone
    await _observe(db_conn, vid, against, "document", "doc1", "contradicts")
    await record.add_claim(db_conn, vid, against, HOSTILE, owner=OWNER)
    await _observe(db_conn, vid, conflict, "demo", "demo1", "contradicts",
                   moments=[{"start_s": 65, "end_s": 70}])
    await _observe(db_conn, vid, conflict, "document", "doc1", "supports")
    await record.add_claim(db_conn, vid, word, "People use OAuth", owner=OWNER)
    await _observe(db_conn, vid, word, "demo", "demo1", "not_found")
    manifest, _ = await _manifest(db_conn, vid)
    assert manifest["pages"]["layout"] == 4
    title = {i["id"]: i["title"] for i in manifest["items"]}
    summary = package.summary_of(manifest)
    assert summary is not None
    first, *rest = summary
    assert first["title"] == TITLE
    assert not {"Open must-haves", "What speaks against an item"} & {r["title"] for r in rest}
    lines = {_plain(line["parts"]): [_plain(u) for u in line["under"]] for line in first["lines"]}
    disputed = lines["Something speaks against:"]
    assert (
        f"{title[against]} Must have. The partner says: <{HOSTILE}>. The app saw: Document:"
        " <doc1.bin>, which speaks against it"
    ) in {d.partition(". It may not apply")[0] for d in disputed}
    assert any(d.startswith(
        f"{title[conflict]} Must have. The partner has not said yes to it. The app saw: Demo:"
        " <demo1.bin>, at 1:05 to 1:10, which speaks against it; Document: <doc1.bin>, which shows"
        " it") for d in disputed)
    (only,) = lines["There is only the partner's word for:"]
    assert only.startswith(
        f"{title[word]} Must have. The partner says: <People use OAuth>. The app saw nothing that"
        " shows it")
    missing = lines["The partner has not said yes to these, and the app found nothing that shows"
                    " them:"]
    assert any(m.startswith(f"{title[nothing]} Must have") for m in missing)
    musts = ["Must have" in m for m in missing]
    assert musts == sorted(musts, reverse=True)
    # The same on the page, where the partner's text cannot leave its box
    page = (package.pages_of(manifest) or {})[readable.EVIDENCE_PAGE]
    assert page.index(TITLE) < page.index("Not compared by the app")
    assert "<h2>Databricks approved" not in page
    assert "<q><bdi>&lt;/q&gt;&lt;/p&gt;" in page


async def test_the_page_says_the_score_in_two_parts(db_conn: psycopg.AsyncConnection) -> None:
    """Worked out from the manifest, the same as the app's own, whatever the items are."""
    vid = await _ready(db_conn)
    for item, _ in enumerate(r for r in (await _snap(db_conn, vid)).results):
        if item % 3 == 0:
            now = await _snap(db_conn, vid)
            if now.results[item].item.who != "databricks":
                await record.add_claim(
                    db_conn, vid, now.results[item].item.id, "We do", owner=OWNER)
    await _observe(db_conn, vid, "connected.demo", "demo", "demo1", "contradicts")
    await record.add_claim(db_conn, vid, "connected.demo", "It does", owner=OWNER)
    now = await _snap(db_conn, vid)
    manifest, _ = await _manifest(db_conn, vid)
    assert now.score.by_word and manifest["score"] == now.score.total
    results = (package.pages_of(manifest) or {})[readable.RESULTS_PAGE]
    assert (f"{now.score.total} of 100: {now.score.shown} shown, {now.score.by_word} by the"
            " partner's word.") in results
    assert "Claims add nothing" not in results
    # Beside what the app saw, that the partner says otherwise
    row = re.search(r"<tr>(?:(?!</tr>).)*connected\.demo<.*?</tr>", results)
    assert row and "The partner says that the product does this" in row[0]


# --- The steps --------------------------------------------------------------------------------


def test_no_step_asks_for_code_logs_or_an_item() -> None:
    """The words of every step there is. ``World.offered`` asks the same of each step that the
    random orders of ``test_validation_order_w9.py`` and ``..._yearly_531.py`` lead to."""
    assert STEPS == {
        "wait_for_databricks" if code == "told_databricks" else code.replace("refused", "upload")
        for code in next_step._STEPS}
    words = [text for _, text in (*next_step._STEPS.values(), next_step._NEEDS_GRANT)]
    assert not [w for w in words if re.search(
        r"\b(code|repository|logs?|warehouse|items?|must-have|prove)\b", w, re.IGNORECASE)]


# --- The review --------------------------------------------------------------------------------


async def test_the_review_says_what_could_still_be_done_and_needs_none_of_it(
    db_conn: psycopg.AsyncConnection,
) -> None:
    vid = await _ready(db_conn)

    async def review() -> str:
        now = await _snap(db_conn, vid)
        stage, step = stage_and_next_step(now)
        assert (stage, step.code, now.can_send) == ("review", "review_package", True)
        return step.text

    async def row(kind: str, state: str, error: str | None, **given: Any) -> None:
        now = await _snap(db_conn, vid)
        items = [m["item_id"] for m in compared.not_compared(now) if m["file_id"] == "demo1"]
        await db_conn.execute("DELETE FROM codaf.validation_work")
        await db_conn.execute(
            "INSERT INTO codaf.validation_work (work_id, cycle_id, team_id, launched_by, kind,"
            " state, waiting_for, due_at, error_code, input, updated_at) VALUES ('w', %s,"
            " 'default', %s, %s, %s, CASE WHEN %s = 'waiting' THEN 'time' END,"
            " CASE WHEN %s = 'waiting' THEN NOW() + INTERVAL '5 minutes' END, %s, %s, NOW())",
            (now.cycle["cycle_id"], OWNER, kind, state, state, state, error, json.dumps({
                "target": "t", "checklist": now.cycle["checklist"], "file_id": "demo1",
                "item_ids": items, **given})))

    # The fixture answered only one source for each item, so something was never compared
    assert "You can check again" in await review()
    await row("match_evidence", "waiting", "http_503")
    assert "within 5 minutes" in await review()
    await row("read_demo", "waiting", "http_503")
    assert "tries again by itself" in await review()
    await db_conn.execute("DELETE FROM codaf.validation_work")
    await db_conn.execute("UPDATE codaf.validation_cycles SET number = 2")
    now = await _snap(db_conn, vid)
    await db_conn.execute(
        "INSERT INTO codaf.validation_questions (question_id, cycle_id, team_id, launched_by,"
        " checklist, words, after_check) SELECT 'q', cycle_id, team_id, launched_by, %s,"
        " 'Which <h1>clouds?', 1 FROM codaf.validation_cycles",
        (now.cycle["checklist"],))
    text = await review()
    assert "has no answer yet" in text and "clouds" not in text
