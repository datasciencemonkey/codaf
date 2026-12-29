"""The one door out (#375): what a package holds, and what ``approve`` and ``send`` refuse."""

from __future__ import annotations

import ast
import asyncio
import contextlib
import hashlib
import html
import io
import json
import tempfile
import threading
import zipfile
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from pathlib import Path
from typing import Any, BinaryIO

import httpx
import psycopg
import pytest
from psycopg_pool import AsyncConnectionPool

import codaf
from codaf.api.validations import stage_and_next_step
from codaf.validation import compared, file_checks, package, readable, record
from codaf.validation.checklist import load_ref
from codaf.validation.demo import MAX_POINTS
from codaf.validation.gateway import AuthExpired, PermanentFailure, TemporaryFailure
from test_validation_file_checks_w7 import SECRETS

OWNER = "owner@example.com"
PRIVATE, OUTBOX = "/Volumes/main/pf/private", "/Volumes/main/pf/outbox"
AGENT = "AcmeSync"
COMMIT = "c" * 40
FILES = {"demo1": "demo", "diagram1": "diagram", "doc1": "other"}


def _bytes(file_id: str) -> bytes:
    return f"content of {file_id}".encode() * 100


async def _add_file(
    db: Any, vid: str, file_id: str, kind: str, *, name: str | None = None, state: str = "checked"
) -> None:
    content = _bytes(file_id)
    await record.receive_file(
        db, vid, file_id=file_id, kind=kind, name=name or f"LEAK/{file_id}.bin", media_type=None,
        size_bytes=len(content), sha256=hashlib.sha256(content).hexdigest(),
        volume_path=f"{PRIVATE}/{vid}/{file_id}", owner=OWNER,
    )
    if state in ("checked", "removed"):
        assert await record.mark_file_checked(db, file_id, media_type="application/pdf")
    if state == "removed":
        await record.remove_file(db, vid, file_id, owner=OWNER)
    if state == "rejected":
        assert await record.mark_file_rejected(db, file_id, "type_not_allowed")


async def _observe(
    db: Any, vid: str, item: str, source: str, subject: str, observation: str = "supports",
    **evidence: Any,
) -> None:
    """``repo``: by the review that naming the code asked for, which says what code it is about."""
    snap = await record.get_validation(db, vid, owner=OWNER)
    reviews = [w["work_id"] for w in snap.work if w["kind"] == "repo_review"]
    await record.add_observation(
        db, cycle_id=snap.cycle["cycle_id"], item_id=item,
        work_id=reviews[-1] if source == "repo" and reviews else f"w{len(snap.observations)}",
        source=source, subject=subject, observation=observation, evidence=evidence,
    )


async def _ready(db: Any) -> str:
    """A validation that can be sent: every must-pass item proven by its first possible source."""
    async with record.acquire_connection(db) as conn:
        await conn.execute(
            "UPDATE codaf.validation_settings SET private_volume = %s, outbox_volume = %s",
            (PRIVATE, OUTBOX),
        )
    vid = await record.create_validation(
        db, partner_name="Acme", product_name="Sync", launched_by=OWNER
    )
    await record.confirm_track(db, vid, "connected_isv", owner=OWNER)
    await record.confirm_expectations(db, vid, "It copies tables.", owner=OWNER)
    await record.set_user_agent(db, vid, AGENT, owner=OWNER)
    for file_id, kind in FILES.items():
        await _add_file(db, vid, file_id, kind)
    snap = await record.get_validation(db, vid, owner=OWNER)
    assert snap.checklist is not None
    for n, item in enumerate(snap.checklist.items):
        for group in item.proof if item.must_pass else ():
            source = next(s for s in ("demo", "diagram", "document", "log") if s in group)
            subject = {"demo": "demo1", "diagram": "diagram1", "document": "doc1"}.get(source, "d")
            await record.add_observation(
                db, cycle_id=snap.cycle["cycle_id"], work_id=f"r{n}", item_id=item.id,
                source=source, subject=subject, observation="supports",
                evidence={"user_agent": AGENT, "labels": ["LEAK label"], "moments": [
                    {"start_s": 1.5, "end_s": 4, "what": "LEAK what", "on_screen": "LEAK screen"}
                ]},
            )
    return vid


async def _manifest(db: Any, vid: str) -> tuple[dict[str, Any], str]:
    return package.build_manifest(await record.get_validation(db, vid, owner=OWNER))


def _items(manifest: dict[str, Any]) -> dict[str, Any]:
    return {i["id"]: i for i in manifest["items"]}


# --- What the manifest holds ------------------------------------------------------------------


async def test_the_manifest_holds_what_the_design_lists_and_nothing_private(
    db_conn: psycopg.AsyncConnection,
) -> None:
    vid = await _ready(db_conn)
    await record.set_source(
        db_conn, vid, repo="acme/leak-repo", commit_sha=COMMIT, owner=OWNER
    )
    await record.set_fact(db_conn, vid, "uses_genie", False, "No Genie", owner=OWNER)
    await record.set_fact(db_conn, vid, "uses_sql", True, "LEAK not asked for", owner=OWNER)
    await record.add_point(
        db_conn, vid, title="Writes a table", file_id="demo1", start_s=2.0, owner=OWNER
    )
    await record.propose_points(
        db_conn, "demo1", [{"start_s": 1, "what": "LEAK proposed", "evidence": "LEAK text"}]
    )
    for words in ("Older words", "We use OAuth"):
        await record.add_claim(db_conn, vid, "connected.docs", words, owner=OWNER)
    await _observe(
        db_conn, vid, "connected.public_apis", "repo", COMMIT, reasoning="LEAK reasoning",
        citations=[{"path": "src/leak.py", "line": 3, "text": "LEAK = 1"}],
        searched=["LEAK search"], not_read=["LEAK/path"],
    )
    await _observe(db_conn, vid, "connected.public_apis", "repo", "d" * 40, "contradicts")
    await _observe(
        db_conn, vid, "connected.public_apis", "log", "x", "contradicts", user_agent="OldAgent"
    )
    await _add_file(db_conn, vid, "bad1", "demo", name="LEAK\\src/old.mp4")
    await _observe(db_conn, vid, "connected.demo", "demo", "bad1", "contradicts")
    await record.remove_file(db_conn, vid, "bad1", owner=OWNER)
    await _add_file(db_conn, vid, "fine1", "demo", state="removed")  # contradicted nothing
    await _add_file(db_conn, vid, "code1", "repo_bundle", name="leak.bundle")
    await _observe(db_conn, vid, "connected.docs", "document", "code1", "contradicts")
    await record.remove_file(db_conn, vid, "code1", owner=OWNER)

    manifest, sha256 = await _manifest(db_conn, vid)
    text = package.canonical_json(manifest)
    assert hashlib.sha256(text).hexdigest() == sha256
    assert (await _manifest(db_conn, vid))[1] == sha256
    assert b"leak" not in text.lower() and OWNER.encode() not in text
    assert b"/Volumes" not in text
    # Nor on the pages (#450), which have the same rule: no code, no path of it, no reasoning
    pages = package.pages_of(manifest)
    assert pages is not None
    for page in pages.values():
        assert "leak" not in page.lower() and OWNER not in page and "/Volumes" not in page
        assert "src/" not in page
    assert "We use OAuth" in pages["read-first.html"] and "Older words" not in str(pages)
    for word in (b"passed", b"certified"):
        assert word not in text.lower()

    snap = await record.get_validation(db_conn, vid, owner=OWNER)
    assert (manifest["score"], manifest["expectations"], manifest["commit_sha"]) == (
        snap.score, "It copies tables.", COMMIT,
    )
    assert manifest["checklist"] == {
        "id": "connected_isv@1", "sha256": snap.cycle["checklist_sha256"],
    }
    assert manifest["app_version"]
    assert [
        (f["file_id"], f["name"], f["kind"], f["size_bytes"]) for f in manifest["files"]
    ] == [(f, f"{f}.bin", k, len(_bytes(f))) for f, k in FILES.items()]
    assert manifest["points"] == [{
        "title": "Writes a table", "detail": None, "source": "partner", "edited": False,
        "read_as": None, "file_id": "demo1", "clip_withdrawn": False, "start_s": 2.0,
    }]
    assert manifest["left_out_points"] == []
    assert manifest["facts"] == [
        {"id": "uses_genie", "value": False, "reason": "No Genie"},
        {"id": "uses_sql", "value": True, "reason": None},
    ]
    assert manifest["claims"] == [{"item_id": "connected.docs", "words": "We use OAuth"}]
    assert [
        (f["file_id"], f["name"], f["size_bytes"], f["contradicted"])
        for f in manifest["withdrawn_files"]
    ] == [("bad1", "old.mp4", len(_bytes("bad1")), ["connected.demo"])]
    items = _items(manifest)
    assert {i: r["status"] for i, r in items.items()} == {
        r.item.id: r.status for r in snap.results
    }
    assert items["connected.demo"]["evidence"] == [{
        "source": "demo", "observation": "supports", "file_id": "demo1",
        "moments": [{"start_s": 1.5, "end_s": 4.0}],
    }]
    # The old commit's answer and the other User-Agent's do not count, so they are not listed
    assert items["connected.public_apis"]["evidence"] == [
        {"source": "document", "observation": "supports", "file_id": "doc1"},
        {"source": "repo", "observation": "supports"},
    ]


@pytest.mark.parametrize("origin", ["resubmit", "renewal"])
async def test_a_package_says_only_that_a_check_was_repeated(
    pool: AsyncConnectionPool, monkeypatch: pytest.MonkeyPatch, origin: str
) -> None:
    """The partner can open the zip in their own outbox, and is not told of a yearly check. The
    record keeps what started it. A package approved while the manifest still said so is shown
    for approval once more, and then goes out."""
    vid, volumes = await _ready(pool), Volumes()
    assert (await _manifest(pool, vid))[0]["origin"] == "first"
    await _run(pool, "UPDATE codaf.validation_cycles SET origin = %s, number = 2", origin)
    await _looked_at(pool)
    build = package.build_manifest

    def older(now: record.Snapshot, **given: Any) -> tuple[dict[str, Any], str]:
        manifest = {**build(now, **given)[0], "origin": now.cycle["origin"]}
        return manifest, hashlib.sha256(package.canonical_json(manifest)).hexdigest()

    with monkeypatch.context() as before:
        before.setattr(package, "build_manifest", older)
        await _approve(pool, vid)
    assert not await _stands(pool, vid)
    await _refused("package_changed", volumes.send(pool, vid))
    assert volumes.writes == []

    await _approve(pool, vid)
    await volumes.send(pool, vid)
    with zipfile.ZipFile(io.BytesIO(volumes.writes[0][1])) as sent:
        text = sent.read("manifest.json")
    assert json.loads(text)["origin"] == "repeated"
    assert b"renewal" not in text and b"resubmit" not in text
    assert (await record.get_validation(pool, vid, owner=OWNER)).cycle["origin"] == origin


def test_only_real_times_are_taken_from_a_readers_moments() -> None:
    good = {"start_s": 1, "end_s": 2.5}
    bad = [
        None, "x", 3, [1, 2], {}, {"start_s": 1}, {"start_s": None, "end_s": 1},
        {"start_s": "LEAK", "end_s": 1}, {"start_s": 10**400, "end_s": 1},
        {"start_s": 1, "end_s": float("nan")}, {"start_s": 1, "end_s": [2]},
        {"start_s": "1", "end_s": 2}, {"start_s": 1, "end_s": "2"},
        {"start_s": True, "end_s": 2}, {"start_s": 0, "end_s": True}, {"start_s": 3, "end_s": 2},
    ]
    assert package._moments({"moments": [*bad, good, {"start_s": 3, "end_s": None}]}) == [
        {"start_s": 1.0, "end_s": 2.5}, {"start_s": 3.0, "end_s": None},
    ]
    for shape in (None, "text", 5, good):
        assert package._moments({"moments": shape}) == []


async def test_only_checked_shareable_files_are_listed(db_conn: psycopg.AsyncConnection) -> None:
    vid = await _ready(db_conn)
    before = (await _manifest(db_conn, vid))[0]["files"]
    for file_id, kind, name, state in INELIGIBLE:
        await _add_file(db_conn, vid, file_id, kind, name=name, state=state)
    assert (await _manifest(db_conn, vid))[0]["files"] == before


# What check_file (#375, the other half) leaves behind for each: none is `checked`, but the bundle
INELIGIBLE: Sequence[tuple[str, str, str, str]] = (
    ("waiting", "diagram", "d.png", "received"),
    ("refused", "diagram", "d.png", "rejected"),
    ("removed", "diagram", "d.png", "removed"),
    ("bundle", "repo_bundle", "repo.bundle", "checked"),
    ("gitbundle", "other", "notes.pdf", "rejected"),
    ("clientpy", "other", "client.py", "rejected"),
    ("query", "other", "report.sql", "rejected"),
    ("gitdiff", "other", "changes.txt", "rejected"),
    ("pngzip", "diagram", "diagram.png", "rejected"),
)


def test_a_file_name_cannot_choose_where_it_is_unpacked() -> None:
    for name, entry in {
        "demo.mp4": "demo.mp4",
        "../../etc/passwd": "passwd",
        "C:\\src\\client\\demo.mp4": "demo.mp4",
        "/etc/cron.d/x": "x",
        "..": "_",
        ".bashrc": "_bashrc",
        "a b\r\n\u202egpj.exe": "a_b_gpj.exe",
        "\u30c7\u30e2.mp4": "_.mp4",
        "x" * 200 + ".mp4": "x" * 76 + ".mp4",
        "x." + "y" * 200: "x." + "y" * 78,
        "trailing/": "_",
    }.items():
        assert package.entry_name("f1", name) == f"files/f1-{entry}", name


# --- What spoke against an item earlier (#439) ------------------------------------------------

DEMO_ITEM, CODE_ITEM = "connected.demo", "connected.public_apis"
SQL_ITEM, BULK_ITEM = "connected.telemetry.sql", "connected.ingest.bulk"
REMOVED = "The file was removed."
REWORDED = (
    "It was compared again after the description or a moment was changed, and the answer was"
    " another one."
)
ANOTHER = "It was compared again, and the answer was another one."


async def _snap(db: Any, vid: str) -> record.Snapshot:
    return await record.get_validation(db, vid, owner=OWNER)


async def _earlier(db: Any, vid: str) -> list[dict[str, Any]]:
    return list((await _manifest(db, vid))[0]["earlier_contradictions"])


async def _said_again(db: Any, vid: str, answer: str = "supports") -> None:
    """The demo is asked about its item again, with the partner's words as they are now."""
    asked = compared.asked_with(await _snap(db, vid), "demo", "demo1")
    await _observe(db, vid, DEMO_ITEM, "demo", "demo1", answer, asked_with=asked, moments=[
        {"start_s": 73, "end_s": None, "what": "LEAK what", "on_screen": "LEAK screen"}])


async def _type_changed(db: Any, vid: str) -> None:
    await _said_again(db, vid, "contradicts")
    await record.confirm_track(db, vid, "mcpm", owner=OWNER)


async def _code_changed(db: Any, vid: str) -> None:
    await record.set_source(db, vid, repo="acme/leak", commit_sha=COMMIT, owner=OWNER)
    await _observe(db, vid, CODE_ITEM, "repo", COMMIT, "contradicts", reasoning="LEAK",
                   citations=[{"path": "leak.py", "line": 1, "text": "LEAK"}])
    await record.set_source(db, vid, repo="acme/leak2", commit_sha="e" * 40, owner=OWNER)
    assert await _earlier(db, vid) == []  # it stands until the other code was read (#560)
    await _observe(db, vid, CODE_ITEM, "repo", "e" * 40)


async def _looked_at(db: Any) -> None:
    """The searches and reviews of a new check are done, and gave no answer."""
    async with record.acquire_connection(db) as conn:
        await conn.execute(
            "UPDATE codaf.validation_work SET state = 'done', waiting_for = NULL, due_at = NULL")


async def _latest_code(db: Any, vid: str) -> None:
    await record.set_source(db, vid, repo="acme/leak", commit_sha=COMMIT, owner=OWNER)
    await _observe(db, vid, CODE_ITEM, "repo", COMMIT, "contradicts")
    await record.open_resubmit(db, vid, owner=OWNER)
    assert await _earlier(db, vid) == []  # it stands until the newest commit is known (#451)
    async with record.acquire_connection(db) as conn:
        await conn.execute(
            "UPDATE codaf.validation_cycles SET commit_sha = %s WHERE number = 2", ("e" * 40,))
    assert await _earlier(db, vid) == []  # and until that one was read (#560)
    await _observe(db, vid, CODE_ITEM, "repo", "e" * 40)


async def _logs_of_a_new_check(db: Any, vid: str) -> None:
    await _observe(db, vid, BULK_ITEM, "log", "1/2", "contradicts", user_agent=AGENT)
    await record.open_resubmit(db, vid, owner=OWNER)
    assert await _earlier(db, vid) == []
    await _observe(db, vid, BULK_ITEM, "log", "3/4", "not_found", user_agent=AGENT)


async def _bundle_removed(db: Any, vid: str) -> None:
    await _add_file(db, vid, "code1", "repo_bundle", name="leak.bundle")
    await record.set_source(db, vid, file_id="code1", owner=OWNER)
    async with record.acquire_connection(db) as conn:
        await conn.execute("UPDATE codaf.validation_cycles SET commit_sha = %s", (COMMIT,))
    await _observe(db, vid, CODE_ITEM, "repo", COMMIT, "contradicts")
    await record.remove_file(db, vid, "code1", owner=OWNER)


async def _file_removed(db: Any, vid: str) -> None:
    await _said_again(db, vid, "contradicts")
    await record.remove_file(db, vid, "demo1", owner=OWNER)


async def _words_changed(db: Any, vid: str) -> None:
    await _said_again(db, vid, "contradicts")
    await record.confirm_expectations(db, vid, "The old box is gone.", owner=OWNER)
    await _said_again(db, vid)


async def _moment_changed(db: Any, vid: str) -> None:
    await _said_again(db, vid, "contradicts")
    await record.add_point(
        db, vid, title="It signs in", file_id="demo1", start_s=3, owner=OWNER)
    await _said_again(db, vid, "not_found")


async def _asked_again(db: Any, vid: str) -> None:
    await _said_again(db, vid, "contradicts")
    await _observe(db, vid, DEMO_ITEM, "demo", "demo1", "supports")


async def _later_logs(db: Any, vid: str) -> None:
    await _observe(db, vid, BULK_ITEM, "log", "1/2", "contradicts", user_agent=AGENT)
    await _observe(db, vid, BULK_ITEM, "log", "3/4", "not_found", user_agent=AGENT)


async def _other_agent(db: Any, vid: str) -> None:
    await _observe(db, vid, BULK_ITEM, "log", "1/2", "contradicts", user_agent=AGENT)
    await record.set_user_agent(db, vid, "Acme_Other", owner=OWNER)


async def _new_check_after_sending(db: Any, vid: str) -> None:
    await _said_again(db, vid, "contradicts")
    snap = await _snap(db, vid)
    assert await record.mark_sent(db, snap.cycle["cycle_id"], owner=OWNER)
    async with record.acquire_connection(db) as conn:
        await conn.execute("UPDATE codaf.validations SET next_check_at = NOW()")
    assert await record.open_renewal(db, vid)  # which starts from nothing


@pytest.mark.parametrize(("clear", "source", "why"), [
    (_file_removed, "demo", REMOVED),
    (_words_changed, "demo", REWORDED),
    (_moment_changed, "demo", REWORDED),
    (_asked_again, "demo", ANOTHER),
    (_later_logs, "log", "A later search of the logs gave another answer."),
    (_other_agent, "log", "The logs are now searched for another User-Agent."),
    (_code_changed, "repo", "That code is no longer the code under review."),
    (_bundle_removed, "repo", "That code is no longer the code under review."),
    (_latest_code, "repo", "That code is no longer the code under review."),
    (_logs_of_a_new_check, "log", "A later search of the logs gave another answer."),
    (_type_changed, "demo",
     "The partner type was changed after this, and a new check was started."),
    (_new_check_after_sending, "demo",
     "The package of that check was written, and a new check was started after this."),
], ids=lambda given: getattr(given, "__name__", None))
async def test_each_way_a_contradiction_goes_leaves_one_entry_with_its_reason(
    db_conn: psycopg.AsyncConnection, clear: Callable[..., Awaitable[None]], source: str, why: str,
) -> None:
    vid = await _ready(db_conn)
    assert await _earlier(db_conn, vid) == []
    await clear(db_conn, vid)

    manifest, _ = await _manifest(db_conn, vid)
    (left,) = manifest["earlier_contradictions"]
    assert (left["check"], left["source"], left["why"]) == (1, source, why)
    item = {"demo": DEMO_ITEM, "repo": CODE_ITEM, "log": BULK_ITEM}[source]
    now = await _snap(db_conn, vid)
    assert now.checklist is not None
    judged_by = load_ref("connected_isv@1")[0]  # also once the type is another one
    title = next(i.title for i in judged_by.items if i.id == item)
    assert [(i["id"], i["title"], i["must_pass"]) for i in left["items"]] == [(item, title, True)]
    if source == "demo":
        checked = {f["file_id"] for f in now.files}
        assert not checked or left["file_id"] in checked  # the copy, if copied
        assert left["name"] == "demo1.bin"
        assert left["sha256"] == hashlib.sha256(_bytes("demo1")).hexdigest()
        assert left["items"][0]["moments"] == [{"start_s": 73.0, "end_s": None}]
    else:
        assert (left["file_id"], left["name"], left["sha256"]) == (None, None, None)
        assert left["items"][0]["moments"] == []
    assert left["commit_sha"] == (COMMIT if source == "repo" else None)
    assert not any(e["observation"] == "contradicts"
                   for i in manifest["items"] for e in i["evidence"])
    assert "leak" not in json.dumps(manifest).lower()


async def test_what_still_speaks_against_an_item_is_not_called_earlier(
    db_conn: psycopg.AsyncConnection,
) -> None:
    """The same file, commit or logs saying it again now is under the item, once. Coming back from
    an answer that could not be used changes nothing either."""
    vid = await _ready(db_conn)
    await _words_changed(db_conn, vid)
    assert len(await _earlier(db_conn, vid)) == 1
    await _said_again(db_conn, vid, "contradicts")
    await _observe(db_conn, vid, DEMO_ITEM, "demo", "demo1", "unusable")
    assert await _earlier(db_conn, vid) == []
    await record.open_resubmit(db_conn, vid, owner=OWNER)
    assert await _earlier(db_conn, vid) == []  # the answer came along with the copy
    copy = next(f["file_id"] for f in (await _snap(db_conn, vid)).files if f["kind"] == "demo")
    await _observe(db_conn, vid, DEMO_ITEM, "demo", copy, "contradicts")
    assert await _earlier(db_conn, vid) == []
    items = _items((await _manifest(db_conn, vid))[0])
    assert [e["observation"] for e in items[DEMO_ITEM]["evidence"]] == ["contradicts"]
    # And once the copy says something else, there is one entry, of the check that found it last
    await _observe(db_conn, vid, DEMO_ITEM, "demo", copy, "supports")
    assert [(e["check"], e["file_id"], e["why"]) for e in await _earlier(db_conn, vid)] == [
        (2, copy, ANOTHER)]


async def test_an_earlier_contradiction_blocks_nothing_and_the_approval_covers_it(
    pool: AsyncConnectionPool,
) -> None:
    vid, volumes = await _ready(pool), Volumes()
    await _approve(pool, vid)
    await _said_again(pool, vid, "contradicts")
    assert not (await _snap(pool, vid)).can_send
    await _observe(pool, vid, DEMO_ITEM, "demo", "demo1", "supports")
    # Nothing else is different from what was approved
    assert (await _snap(pool, vid)).can_send and not await _stands(pool, vid)
    await _refused("package_changed", volumes.send(pool, vid))
    await _approve(pool, vid)
    await volumes.send(pool, vid)
    with zipfile.ZipFile(io.BytesIO(volumes.writes[0][1])) as sent:
        told = json.loads(sent.read("manifest.json"))["earlier_contradictions"]
    assert [e["why"] for e in told] == [ANOTHER]


async def test_a_no_takes_the_item_away_and_not_what_spoke_against_it(
    db_conn: psycopg.AsyncConnection,
) -> None:
    """#455: what counted is still under the item, and what was removed before is still listed."""
    vid, item = await _ready(db_conn), "connected.oauth.u2m"
    await _add_file(db_conn, vid, "demo2", "demo")
    for file_id in ("demo1", "demo2"):
        await _observe(db_conn, vid, item, "demo", file_id, "contradicts")
    await record.remove_file(db_conn, vid, "demo2", owner=OWNER)
    assert (await _snap(db_conn, vid)).stops == ["question_unanswered"]
    before = await _earlier(db_conn, vid)
    assert [(e["file_id"], e["items"][0]["id"]) for e in before] == [("demo2", item)]

    await record.set_fact(db_conn, vid, "has_users", False, "Nobody signs in", owner=OWNER)
    assert (await _snap(db_conn, vid)).can_send
    manifest, _ = await _manifest(db_conn, vid)
    assert manifest["earlier_contradictions"] == before
    held = _items(manifest)[item]
    assert held["status"] == "not_applicable"
    assert [(e["file_id"], e["observation"]) for e in held["evidence"]] == [
        ("demo1", "contradicts")]
    assert manifest["facts"] == [
        {"id": "has_users", "value": False, "reason": "Nobody signs in"}]


async def test_an_item_whose_question_was_never_answered_is_in_the_package_with_its_status(
    db_conn: psycopg.AsyncConnection,
) -> None:
    """It is not dropped, it counts in the score, and the question is not among the answers."""
    vid = await _ready(db_conn)
    whole = (await _manifest(db_conn, vid))[0]["score"]
    await db_conn.execute(
        "DELETE FROM codaf.validation_observations WHERE item_id = 'connected.jdbc.driver'")
    now = await _snap(db_conn, vid)
    manifest, _ = await _manifest(db_conn, vid)
    assert now.can_send and manifest["facts"] == [] and manifest["score"] < whole
    assert _items(manifest)["connected.jdbc.driver"]["status"] == "open"


async def test_earlier_contradictions_are_grouped_by_evidence_and_reason(
    db_conn: psycopg.AsyncConnection,
) -> None:
    """Also for a checklist that this app no longer has: the entry stays, without a title."""
    vid = await _ready(db_conn)
    for item in ("connected.oauth.u2m", DEMO_ITEM):
        await _observe(db_conn, vid, item, "demo", "demo1", "contradicts")
    await _observe(db_conn, vid, "connected.diagram", "diagram", "diagram1", "contradicts")
    for file_id in ("demo1", "diagram1"):
        await record.remove_file(db_conn, vid, file_id, owner=OWNER)
    assert [(e["source"], [i["id"] for i in e["items"]]) for e in await _earlier(db_conn, vid)] == [
        ("demo", [DEMO_ITEM, "connected.oauth.u2m"]), ("diagram", ["connected.diagram"]),
    ]
    await record.open_resubmit(db_conn, vid, owner=OWNER)
    await db_conn.execute(
        "UPDATE codaf.validation_cycles SET checklist = 'connected_isv@99' WHERE number = 1")
    demo, diagram = await _earlier(db_conn, vid)
    assert [(i["id"], i["title"], i["must_pass"]) for i in demo["items"]] == [
        (DEMO_ITEM, None, None), ("connected.oauth.u2m", None, None)]
    assert (demo["why"], demo["name"], diagram["name"]) == (REMOVED, "demo1.bin", "diagram1.bin")


async def test_an_earlier_contradiction_keeps_the_title_of_the_checklist_it_was_judged_by(
    db_conn: psycopg.AsyncConnection,
) -> None:
    vid = await _ready(db_conn)
    for item, window in ((BULK_ITEM, "1/2"), (SQL_ITEM, "3/4")):  # two searches, one entry
        await _observe(db_conn, vid, item, "log", window, "contradicts", user_agent=AGENT)
    await record.set_user_agent(db_conn, vid, "Acme_Two", owner=OWNER)
    await _observe(db_conn, vid, SQL_ITEM, "log", "5/6", "contradicts", user_agent="Acme_Two")
    await record.set_user_agent(db_conn, vid, "Acme_Three", owner=OWNER)
    now = await _snap(db_conn, vid)
    assert now.checklist is not None
    titles = {i.id: i.title for i in now.checklist.items}
    await record.confirm_track(db_conn, vid, "mcpm", owner=OWNER)
    (left,) = await _earlier(db_conn, vid)
    assert left["why"] == "The logs are now searched for another User-Agent."
    assert [(i["id"], i["title"]) for i in left["items"]] == [
        (i, titles[i]) for i in (BULK_ITEM, SQL_ITEM)]


async def test_an_item_that_applies_only_by_assumption_names_its_unanswered_questions(
    pool: AsyncConnectionPool,
) -> None:
    """#455. A yes ends the assumption and a no takes the item away: neither leaves one open."""
    vid = await _ready(pool)
    now = await _snap(pool, vid)
    assert now.checklist is not None
    asks = {i.id: list(i.applies_when) for i in now.checklist.items}
    before = _items((await _manifest(pool, vid))[0])
    assert {i: row["unanswered"] for i, row in before.items()} == asks
    assert asks["connected.jdbc.driver"] == ["uses_jdbc"] and [] in asks.values()
    await _approve(pool, vid)
    for value, reason, status in ((True, None, "verified"), (False, "No", "not_applicable")):
        await record.set_fact(pool, vid, "uses_jdbc", value, reason, owner=OWNER)
        item = _items((await _manifest(pool, vid))[0])["connected.jdbc.driver"]
        assert (item["status"], item["unanswered"]) == (status, [])
        assert not await _stands(pool, vid)


# --- Points the partner reworded or left out (#442) -------------------------------------------

LONG = "Reads a table. " * 20  # more than a title holds, so the reader's text is in the detail


async def _read_points(db: Any, vid: str, *said: str) -> list[str]:
    """What the demo's reader saw, a second apart, and nothing answered yet: the points' ids."""
    await record.propose_points(db, "demo1", [
        {"start_s": n, "what": what, "evidence": "LEAK screen"} for n, what in enumerate(said, 1)
    ])
    return [p["point_id"] for p in (await _snap(db, vid)).points]


async def _answer(db: Any, vid: str, point: str, state: str = "confirmed", **words: str) -> None:
    await record.update_point(db, vid, point, state=state, owner=OWNER, **words)  # type: ignore[arg-type]


async def _told(db: Any, vid: str) -> tuple[list[Any], list[Any]]:
    """The points as (title, detail, edited, read_as), and those left out as (title, read_as, at)"""
    manifest = (await _manifest(db, vid))[0]
    return (
        [(p["title"], p["detail"], p["edited"], p["read_as"]) for p in manifest["points"]],
        [(p["title"], p["read_as"], p["start_s"]) for p in manifest["left_out_points"]],
    )


async def test_a_package_says_which_points_were_reworded_or_left_out(
    pool: AsyncConnectionPool,
) -> None:
    """It stops nothing, and the approval covers it: leaving one out after it needs another one."""
    vid, volumes = await _ready(pool), Volumes()
    kept, edited, left_out = await _read_points(pool, vid, "Signs in", "Reads", "Shows a name")
    await _answer(pool, vid, kept)
    await _answer(pool, vid, edited, title="Reads with OAuth")
    await _answer(pool, vid, left_out)
    await _approve(pool, vid)
    await _answer(pool, vid, left_out, "dismissed")
    assert (await _snap(pool, vid)).can_send
    await _refused("package_changed", volumes.send(pool, vid))
    await _approve(pool, vid)
    await volumes.send(pool, vid)
    with zipfile.ZipFile(io.BytesIO(volumes.writes[0][1])) as archive:
        sent = json.loads(archive.read("manifest.json"))
    assert [(p["title"], p["source"], p["edited"], p["read_as"]) for p in sent["points"]] == [
        ("Signs in", "demo", False, None), ("Reads with OAuth", "demo", True, "Reads")]
    assert sent["left_out_points"] == [
        {"title": None, "read_as": "Shows a name", "answered": True, "file_id": "demo1",
         "clip_withdrawn": False, "start_s": 3.0}]


async def test_rewording_a_long_point_replaces_all_of_it_and_back_is_no_edit(
    db_conn: psycopg.AsyncConnection,
) -> None:
    vid = await _ready(db_conn)
    (point,) = await _read_points(db_conn, vid, LONG)
    title, text = LONG[:200], LONG.strip()
    await _answer(db_conn, vid, point, title=f" {title} ")  # saved as it was
    assert await _told(db_conn, vid) == ([(title, text, False, None)], [])
    await _answer(db_conn, vid, point, title="Writes")
    # Also what the demo is compared with: not still the words that the partner replaced
    assert compared.confirmed_moments(await _snap(db_conn, vid))[0]["what"] == "Writes"
    assert await _told(db_conn, vid) == ([("Writes", None, True, text)], [])
    await _answer(db_conn, vid, point, title="Writes twice")
    assert await _told(db_conn, vid) == ([("Writes twice", None, True, text)], [])
    await _answer(db_conn, vid, point, "dismissed")  # not the partner's words
    assert await _told(db_conn, vid) == ([], [(None, text, 1.0)])
    await _answer(db_conn, vid, point, title=title.replace(" ", "\n"))
    assert await _told(db_conn, vid) == ([(title, text, False, None)], [])
    await _answer(db_conn, vid, point, detail="And writes")
    assert await _told(db_conn, vid) == ([(title, "And writes", True, text)], [])
    await _answer(db_conn, vid, point, title="Also this")  # their own detail stays
    assert await _told(db_conn, vid) == ([("Also this", "And writes", True, text)], [])
    # Before the reader's text was kept: only what is plainly the longer form of the title goes
    for detail, kept in ((text, None), ("And writes", "And writes")):
        await db_conn.execute(
            "UPDATE codaf.validation_points SET title = %s, detail = %s, reader_title = NULL,"
            " reader_detail = NULL", (title, detail))
        await _answer(db_conn, vid, point, title="New")
        assert await _told(db_conn, vid) == ([("New", kept, None, None)], [])


async def test_what_was_answered_before_the_app_kept_the_readers_text_is_unknown(
    db_conn: psycopg.AsyncConnection,
) -> None:
    vid = await _ready(db_conn)
    old, gone, new = await _read_points(db_conn, vid, "a", "b", "c")
    for point, state in ((old, "confirmed"), (gone, "dismissed")):
        await db_conn.execute(
            "UPDATE codaf.validation_points SET state = %s, title = 'Old words'"
            " WHERE point_id = %s", (state, point))
    await _answer(db_conn, vid, new)  # still open when the app was updated, so it is known
    assert await _told(db_conn, vid) == (
        [("Old words", None, None, None), ("c", None, False, None)], [("Old words", None, 2.0)])


@pytest.mark.parametrize("name", SECRETS)
async def test_a_secret_the_reader_copied_never_leaves_and_never_locks_the_partner_out(
    pool: AsyncConnectionPool, name: str
) -> None:
    """#510: other words do not take it out of the clip, so the clip is named whatever the partner
    makes of the point. If they say it is not a real one, it goes, and the words hide it (#444)."""
    vid, volumes, secret = await _ready(pool), Volumes(), SECRETS[name]
    hidden = "Tr0ub4dor" if "Tr0ub4dor" in secret else secret[-12:]
    kept, first, second = await _read_points(
        pool, vid, f"Reads {secret} too", f"Shows {secret} here", f"Types {secret} there")
    await _answer(pool, vid, kept)
    await _answer(pool, vid, first)
    await _answer(pool, vid, second, title="Signs in")
    await _answer(pool, vid, first, "dismissed")
    for at in (1, 2, 3):
        error = await _refused("secret_found", _approve(pool, vid))
        assert isinstance(error, package.SecretFound)
        assert f"demo1.bin\u201d at 0:0{at} shows" in error.words and hidden not in error.words
        await package.answer_seen(
            pool, vid, file_id="demo1", start_s=at, page=None, kinds=[name], not_real=True,
            owner=OWNER)
    await _approve(pool, vid)
    await volumes.send(pool, vid)
    with zipfile.ZipFile(io.BytesIO(volumes.writes[0][1])) as archive:
        text = archive.read("manifest.json").decode()
    sent = json.loads(text)
    assert hidden not in text
    for told in (sent["points"][0]["title"], sent["points"][1]["read_as"],
                 sent["left_out_points"][0]["read_as"]):
        assert told.split()[0] in ("Reads", "Types", "Shows") and file_checks.TAKEN_OUT in told
    assert sent["partner_says_not_real"] == [
        {"file_id": "demo1", "start_s": at, "page": None, "kinds": [name]} for at in (1, 2, 3)]


async def test_the_partners_words_with_a_token_are_refused_also_when_they_reworded_a_point(
    pool: AsyncConnectionPool,
) -> None:
    vid = await _ready(pool)
    (point,) = await _read_points(pool, vid, "Signs in")
    await _answer(pool, vid, point, title=f"Uses {SECRETS['databricks_pat']}")
    error = await _refused("secret_found", _approve(pool, vid))
    assert isinstance(error, package.SecretFound)
    assert "Change your words" in error.words and "does not take it out" in error.words
    # Answered before the app kept the reader's text: these can be the reader's, so the clip is
    # named, and these words cannot be changed any more
    await _run(pool, "UPDATE codaf.validation_points SET state = 'dismissed', reader_title = NULL")
    assert (await _told(pool, vid))[1] == [(f"Uses {file_checks.TAKEN_OUT}", None, 1.0)]
    assert isinstance(await _refused("secret_found", _approve(pool, vid)), package.SecretSeen)


def test_all_of_a_secret_is_removed_and_the_words_around_it_stay() -> None:
    pat, gone = SECRETS["databricks_pat"], file_checks.TAKEN_OUT
    placeholder = "Set token=" + "da" + "pi" + "0" * 32
    key = "-----BEGIN " + "PRIVATE KEY-----\nMIIEabc\nxyz9\n-----END " + "PRIVATE KEY-----"
    for text, left in {
        f"a {pat}, {pat} b": f"a {gone}, {gone} b",
        f"a {key} b": f"a {gone} b",
        "a " + key.split("\n-----END")[0]: f"a {gone}",  # cut off: nothing after it is kept
        "to https://me:Tr0ub4dor@db.example.net now": f"to https://me:{gone}@db.example.net now",
        "password: " + "Ab3&" * 75 + " end": f"password: {gone} end",
        "password: 'Tr0ub4dor and \\' more', then": f"password: '{gone}', then",
        'password = "Tr0ub4dor and it is cut off': f'password = "{gone}',
        placeholder: placeholder,
        "Reads a table": "Reads a table",
    }.items():
        assert package.without_secrets(text) == left
    assert package.without_secrets(None) is None


async def test_left_out_points_follow_their_demo(db_conn: psycopg.AsyncConnection) -> None:
    """A new check has them too, because the demo is not read again."""
    vid = await _ready(db_conn)
    left_out, reworded, waiting = await _read_points(db_conn, vid, "a", "b", "c")
    by_hand = await record.add_point(
        db_conn, vid, title="Mine", file_id="demo1", start_s=9, owner=OWNER)
    await _answer(db_conn, vid, by_hand, "dismissed")  # the reader never said this
    await _answer(db_conn, vid, left_out, "dismissed")
    await _answer(db_conn, vid, reworded, title="B")
    await _answer(db_conn, vid, waiting)
    before = [("B", None, True, "b"), ("c", None, False, None)], [(None, "a", 1.0)]
    assert await _told(db_conn, vid) == before
    await record.open_resubmit(db_conn, vid, owner=OWNER)
    assert await _told(db_conn, vid) == before
    now = await _snap(db_conn, vid)
    demo = next(f["file_id"] for f in now.files if f["kind"] == "demo")
    assert (await _manifest(db_conn, vid))[0]["left_out_points"][0]["file_id"] == demo
    assert len(now.points) == 3


async def _clips(db: Any, vid: str) -> tuple[list[Any], list[Any]]:
    """The points as (title, clip is here, was withdrawn), and those left out as (read_as, clip is
    here, was withdrawn, answered)."""
    manifest = (await _manifest(db, vid))[0]
    return (
        [(p["title"], p["file_id"] is not None, p["clip_withdrawn"]) for p in manifest["points"]],
        [(p["read_as"], p["file_id"] is not None, p["clip_withdrawn"], p["answered"])
         for p in manifest["left_out_points"]],
    )


async def test_a_withdrawn_clip_keeps_its_left_out_points_while_a_confirmed_one_is_sent(
    pool: AsyncConnectionPool,
) -> None:
    """Both say that the clip was withdrawn, in the next check too. Another clip carries the
    evidence, so the package can go out."""
    vid, volumes = await _ready(pool), Volumes()
    await _add_file(pool, vid, "demo2", "demo")
    await record.propose_points(pool, "demo2", [
        {"start_s": n, "what": what, "evidence": ""} for n, what in enumerate("abc", 1)])
    await record.add_point(pool, vid, title="By hand", owner=OWNER)
    await record.add_point(pool, vid, title="At a time", start_s=9, owner=OWNER)
    a, b, c = [p["point_id"] for p in (await _snap(pool, vid)).points if p["source"] == "demo"]
    await _answer(pool, vid, a)
    await _answer(pool, vid, b, "dismissed")
    await record.remove_file(pool, vid, "demo2", owner=OWNER)  # before "c" was answered
    own = [("At a time", False, None), ("By hand", False, False)]
    kept = [("a", False, True), *own], [("b", False, True, True), ("c", False, True, False)]
    assert await _clips(pool, vid) == kept
    await _approve(pool, vid)
    await volumes.send(pool, vid)
    with zipfile.ZipFile(io.BytesIO(volumes.writes[0][1])) as archive:
        sent = json.loads(archive.read("manifest.json"))
    assert [f["file_id"] for f in sent["files"]] == list(FILES)
    assert [p["clip_withdrawn"] for p in sent["points"] + sent["left_out_points"]] == [
        True, None, False, True, True]

    await record.open_resubmit(pool, vid, owner=OWNER)
    await record.open_resubmit(pool, vid, owner=OWNER)
    assert await _clips(pool, vid) == kept
    points = {p["title"]: p["point_id"] for p in (await _snap(pool, vid)).points}
    await _answer(pool, vid, points["c"], "dismissed")  # now they did answer it
    assert (await _clips(pool, vid))[1][1] == ("c", False, True, True)
    await _answer(pool, vid, points["a"], "dismissed")  # nothing of the clip is sent any more
    assert await _clips(pool, vid) == (own, [])
    await record.open_resubmit(pool, vid, owner=OWNER)
    assert len((await _snap(pool, vid)).points) == 2


async def test_it_is_not_known_who_took_a_point_of_a_withdrawn_clip_out_before_that_was_kept(
    db_conn: psycopg.AsyncConnection,
) -> None:
    vid = await _ready(db_conn)
    kept, old = await _read_points(db_conn, vid, "a", "b")
    await _answer(db_conn, vid, kept)
    await db_conn.execute(
        "UPDATE codaf.validation_points SET state = 'dismissed' WHERE point_id = %s", (old,))
    await record.remove_file(db_conn, vid, "demo1", owner=OWNER)
    assert await _clips(db_conn, vid) == ([("a", False, True)], [(None, False, True, None)])


async def test_an_unanswered_point_is_asked_again_in_a_new_check_and_stops_the_approval(
    pool: AsyncConnectionPool,
) -> None:
    """Every way on works: answering all that a clip can have, or withdrawing the clip."""
    vid = await _ready(pool)
    await _add_file(pool, vid, "demo2", "demo")
    await record.propose_points(pool, "demo2", [
        {"start_s": n, "what": f"{n}", "evidence": "seen"} for n in range(MAX_POINTS)])
    assert (await _snap(pool, vid)).stops == ["points_not_confirmed"]
    error = await _refused("cannot_send", _approve(pool, vid))
    assert isinstance(error, package.CannotSend) and error.stops == ["points_not_confirmed"]

    await record.open_resubmit(pool, vid, owner=OWNER)
    now = await _snap(pool, vid)
    waiting = [p for p in now.points if p["state"] == "proposed"]
    assert len(waiting) == MAX_POINTS and waiting[0]["evidence_text"] == "seen"
    (clip,) = {p["file_id"] for p in waiting}
    assert clip in {f["file_id"] for f in now.files}
    assert "points_not_confirmed" in now.stops
    assert stage_and_next_step(now)[1].code == "confirm_points"
    # The clip is compared once, after its points are answered; the others at once
    assert clip not in {w["input"].get("file_id") for w in now.work}
    assert "match_evidence" in {w["kind"] for w in now.work}
    for point in waiting:
        await _answer(pool, vid, point["point_id"])
    now = await _snap(pool, vid)
    assert "points_not_confirmed" not in now.stops
    assert clip in {w["input"].get("file_id") for w in now.work}

    await record.propose_points(pool, clip, [{"start_s": 1, "what": "late", "evidence": ""}])
    assert "points_not_confirmed" in (await _snap(pool, vid)).stops
    await record.remove_file(pool, vid, clip, owner=OWNER)
    assert "points_not_confirmed" not in (await _snap(pool, vid)).stops


# --- approve and send -------------------------------------------------------------------------


class Volumes:
    """The private volume and the outbox. ``writes`` is everything that ever reached the outbox."""

    def __init__(self) -> None:
        self.changed: dict[str, bytes] = {}
        self.writes: list[tuple[str, bytes]] = []
        self.on_read: Callable[[], Awaitable[Any]] | None = None
        self.on_write: Callable[[], Awaitable[Any]] | None = None

    async def read(self, path: str, *, cap: int) -> AsyncIterator[bytes]:
        file_id = path.rpartition("/")[2]
        content = self.changed.get(file_id, _bytes(file_id))
        if self.on_read is not None:
            await self.on_read()
        for at in range(0, len(content), 700):
            yield content[at : at + 700]

    async def write(self, path: str, content: BinaryIO, *, size: int) -> None:
        body = content.read()
        assert len(body) == size
        self.writes.append((path, body))
        if self.on_write is not None:
            await self.on_write()

    async def send(self, db: AsyncConnectionPool, vid: str, **given: Any) -> str:
        """Names the package that was approved last, unless told to name another."""
        rows = await _run(db, "SELECT manifest_sha256 FROM codaf.validation_packages"
                              " ORDER BY created_at DESC LIMIT 1")
        return await package.send(
            db, vid, read_private=self.read, write_outbox=self.write,
            **{"owner": OWNER, "manifest_sha256": rows[0][0] if rows else "0" * 64, **given},
        )


@pytest.fixture
async def pool(
    db_conn: psycopg.AsyncConnection, pg_dsn: str
) -> AsyncIterator[AsyncConnectionPool]:
    async with AsyncConnectionPool(
        pg_dsn, min_size=1, max_size=4, open=False, kwargs={"autocommit": True}
    ) as opened:
        yield opened


async def _run(db: AsyncConnectionPool, query: str, *args: Any) -> list[Any]:
    async with db.connection() as conn:
        cur = await conn.execute(query, args)  # type: ignore[arg-type]
        return await cur.fetchall() if cur.description else []


async def _approve(db: AsyncConnectionPool, vid: str, **given: Any) -> str:
    """Approve exactly what the record holds now."""
    sha256 = (await _manifest(db, vid))[1]
    return await package.approve(db, vid, sha256, **{"owner": OWNER, **given})


async def _refused(code: str, change: Awaitable[Any]) -> record.RecordError:
    with pytest.raises(record.RecordError) as caught:
        await change
    assert caught.value.code == code
    return caught.value


async def _stands(db: AsyncConnectionPool, vid: str) -> bool:
    """The approval still counts."""
    now = await _snap(db, vid)
    return package.is_approved(now, OUTBOX, await package.approved_manifest(db, now))


async def _package(db: AsyncConnectionPool, vid: str) -> dict[str, Any]:
    row = (await record.get_validation(db, vid, owner=OWNER)).package
    assert row is not None
    return row


async def test_an_approved_package_is_sent_once(pool: AsyncConnectionPool) -> None:
    vid, volumes = await _ready(pool), Volumes()
    await _refused("not_approved", volumes.send(pool, vid))
    manifest, sha256 = await _manifest(pool, vid)
    package_id = await _approve(pool, vid)
    assert await _approve(pool, vid) == package_id
    assert ((await _package(pool, vid))["state"], volumes.writes) == ("approved", [])

    # Two clicks at once: one package, one write
    assert set(await asyncio.gather(*(volumes.send(pool, vid) for _ in range(2)))) == {package_id}
    assert await volumes.send(pool, vid) == package_id
    ((path, body),) = volumes.writes
    snap = await record.get_validation(pool, vid, owner=OWNER)
    row = await _package(pool, vid)
    assert (row["state"], row["outbox_path"], row["zip_sha256"], row["manifest_sha256"]) == (
        "written", path, hashlib.sha256(body).hexdigest(), sha256,
    )
    assert path == f"{OUTBOX}/{snap.cycle['cycle_id']}-{package_id}.zip"
    assert snap.cycle["sent_at"] is not None and snap.validation["next_check_at"] is not None
    with zipfile.ZipFile(io.BytesIO(body)) as sent:
        assert sent.testzip() is None
        pages = {p["entry"]: p["sha256"] for p in manifest["pages"]["files"]}
        assert sent.namelist() == [
            "manifest.json", "read-first.html", "app-results.html",
            *(f["entry"] for f in manifest["files"])]
        assert {n: hashlib.sha256(sent.read(n)).hexdigest() for n in pages} == pages
        assert hashlib.sha256(sent.read("manifest.json")).hexdigest() == sha256
        for file in manifest["files"]:
            assert sent.read(file["entry"]) == _bytes(file["file_id"])
    await _refused("no_open_cycle", _approve(pool, vid))


# What makes a validation that could be sent one that cannot. Each runs before approval, and
# again between approval and sending.
async def _set_file(db: AsyncConnectionPool, file_id: str, change: str) -> None:
    await _run(
        db, f"UPDATE codaf.validation_files SET {change} WHERE file_id = %s",  # noqa: S608
        file_id,
    )


async def _against(db: AsyncConnectionPool, vid: str, item: str, fact: str | None) -> None:
    """The document speaks against ``item``, which applies if the answer to ``fact`` is yes."""
    if fact:
        await record.set_fact(db, vid, fact, True, owner=OWNER)
    await _observe(db, vid, item, "document", "doc1", "contradicts")


async def _score_59(db: AsyncConnectionPool, vid: str) -> None:
    """Withdraw answers one at a time until the score is exactly 59."""
    await record.set_fact(db, vid, "is_orchestrator", False, "It is not", owner=OWNER)  # 24 of 40
    for (item,) in await _run(
        db, "SELECT DISTINCT item_id FROM codaf.validation_observations ORDER BY 1"
    ):
        if (await record.get_validation(db, vid, owner=OWNER)).score <= 59:
            break
        await _run(db, "DELETE FROM codaf.validation_observations WHERE item_id = %s", item)
    snap = await record.get_validation(db, vid, owner=OWNER)
    assert (snap.score, snap.stops) == (59, ["score_too_low"])


BLOCKERS: dict[str, tuple[Callable[[AsyncConnectionPool, str], Awaitable[Any]], str]] = {
    "diagram only received": (
        lambda db, vid: _set_file(db, "diagram1", "state = 'received'"), "no_diagram"),
    "diagram rejected": (
        lambda db, vid: _set_file(db, "diagram1", "state = 'rejected', reject_code = 'x'"),
        "no_diagram"),
    "demo removed": (
        lambda db, vid: record.remove_file(db, vid, "demo1", owner=OWNER), "no_demo"),
    "diagram is a bundle": (
        lambda db, vid: _set_file(db, "diagram1", "kind = 'repo_bundle'"), "no_diagram"),
    "score of 59": (_score_59, "score_too_low"),
    "failed must-pass item": (
        lambda db, vid: _against(db, vid, "connected.jdbc.driver", "uses_jdbc"),
        "must_pass_failed"),
    "must-pass item in conflict": (
        lambda db, vid: _against(db, vid, "connected.telemetry.sql", "uses_sql"),
        "must_pass_conflict"),
    "nobody said whether the failed item applies": (
        lambda db, vid: _against(db, vid, "connected.jdbc.driver", None), "question_unanswered"),
}


@pytest.mark.parametrize("why", BLOCKERS)
async def test_what_cannot_be_sent_is_refused_at_approval_and_at_sending(
    pool: AsyncConnectionPool, why: str
) -> None:
    block, stop = BLOCKERS[why]
    vid, volumes = await _ready(pool), Volumes()
    await _approve(pool, vid)
    await block(pool, vid)
    # Even with the hash of exactly what is there now
    for change in (volumes.send(pool, vid), _approve(pool, vid)):
        error = await _refused("cannot_send", change)
        assert isinstance(error, package.CannotSend) and stop in error.stops
    assert volumes.writes == []
    assert (await _package(pool, vid))["state"] == "approved"


async def test_a_file_that_may_not_leave_cannot_be_approved_or_sent(
    pool: AsyncConnectionPool,
) -> None:
    """A manifest that names one, approved by its own hash or already stored as approved."""
    vid, volumes = await _ready(pool), Volumes()
    for file_id, kind, name, state in INELIGIBLE:
        await _add_file(pool, vid, file_id, kind, name=name, state=state)
    good, _ = await _manifest(pool, vid)
    package_id = await _approve(pool, vid)
    for file_id, kind, name, _state in INELIGIBLE:
        content = _bytes(file_id)
        forged = {**good, "files": [*good["files"], {
            "file_id": file_id, "name": name, "kind": kind, "size_bytes": len(content),
            "sha256": hashlib.sha256(content).hexdigest(),
            "entry": package.entry_name(file_id, name),
        }]}
        sha256 = hashlib.sha256(package.canonical_json(forged)).hexdigest()
        await _refused("package_changed", package.approve(pool, vid, sha256, owner=OWNER))
        await _run(
            pool, "UPDATE codaf.validation_packages SET manifest = %s, manifest_sha256 = %s"
            " WHERE package_id = %s", json.dumps(forged), sha256, package_id,
        )
        await _refused("package_changed", volumes.send(pool, vid))
    assert volumes.writes == []


# --- Passwords and tokens in what the partner typed (#444) -------------------------------------

DOCS_ITEM = "connected.docs"


async def _names(db: Any, vid: str, column: str, text: str) -> None:
    await _run(db, f"UPDATE codaf.validations SET {column} = %s", text)  # noqa: S608


async def _removed(db: Any, vid: str, name: str) -> None:
    await _add_file(db, vid, "gone1", "other", name=name)
    await _observe(db, vid, DOCS_ITEM, "document", "gone1", "contradicts")
    await record.remove_file(db, vid, "gone1", owner=OWNER)


async def _asked(db: Any, vid: str, words: str, answer: str | None = None) -> None:
    now = await _snap(db, vid)
    assert await record.mark_sent(db, now.cycle["cycle_id"], owner=OWNER)
    await record.add_questions(db, vid, [{"words": words}], owner=OWNER)
    await _looked_at(db)
    if answer:
        (question,) = (await _snap(db, vid)).questions
        await record.answer_question(db, vid, question["question_id"], answer, owner=OWNER)


# Every field of a package that holds words of the partner's, how a text gets there, and how the
# refusal names it
TYPED: dict[str, tuple[Callable[[Any, str, str], Awaitable[Any]], str]] = {
    "partner_name": (lambda db, vid, t: _names(db, vid, "partner_name", t), "The partner name"),
    "product_name": (lambda db, vid, t: _names(db, vid, "product_name", t), "The product name"),
    "expectations": (
        lambda db, vid, t: record.confirm_expectations(db, vid, t, owner=OWNER),
        "Your description"),
    "points.title": (
        lambda db, vid, t: record.add_point(
            db, vid, title=t, file_id="demo1", start_s=72.4, owner=OWNER),
        "What you wrote for the point at 1:12 in your demo"),
    "points.detail": (
        lambda db, vid, t: record.add_point(db, vid, title="Writes", detail=t, owner=OWNER),
        "A point that is not in a demo"),
    "facts.reason": (
        lambda db, vid, t: record.set_fact(db, vid, "uses_genie", False, t, owner=OWNER),
        "Your answer to \u201cDoes the product show answers from Genie?\u201d"),
    "claims.words": (
        lambda db, vid, t: record.add_claim(db, vid, DOCS_ITEM, t, owner=OWNER),
        "What you told us about \u201c"),
    "questions.words": (
        lambda db, vid, t: _asked(db, vid, t), "A question you copied in from Databricks"),
    "questions.answer": (
        lambda db, vid, t: _asked(db, vid, "Why?", t),
        "Your answer to a question from Databricks"),
    "files.name": (
        lambda db, vid, t: _add_file(db, vid, "extra1", "other", name=t),
        "The name of one of your files"),
    "withdrawn_files.name": (_removed, "The name of a file you removed"),
}


@pytest.mark.parametrize("field", TYPED)
async def test_a_secret_in_what_was_typed_stops_the_approval_and_names_the_field(
    pool: AsyncConnectionPool, field: str
) -> None:
    put, where = TYPED[field]
    vid = await _ready(pool)
    secret = SECRETS["databricks_pat"]
    await put(pool, vid, f"Try {secret} here")
    assert secret in json.dumps((await _manifest(pool, vid))[0])
    error = await _refused("secret_found", _approve(pool, vid))
    assert isinstance(error, package.SecretFound)
    assert error.words.startswith(where) and "a Databricks token" in error.words
    assert secret not in error.words + repr(error) + str(error)
    assert (await record.get_validation(pool, vid, owner=OWNER)).package is None


async def test_every_text_of_the_manifest_is_looked_at_and_ordinary_words_pass(
    pool: AsyncConnectionPool,
) -> None:
    """A field that is added later is looked at too, whatever it is called."""
    vid = await _ready(pool)
    await record.add_claim(pool, vid, DOCS_ITEM, "Set token=dapiXXXX or ${TOKEN}", owner=OWNER)
    manifest, _ = await _manifest(pool, vid)
    now = await record.get_validation(pool, vid, owner=OWNER)
    package.refuse_secrets(manifest, now)
    for name, secret in SECRETS.items():
        with pytest.raises(package.SecretFound) as caught:
            package.refuse_secrets({**manifest, "new": [{"deep": {"text": secret}}]}, now)
        assert caught.value.kind == name


async def test_an_approval_from_before_the_check_is_stopped_at_sending(
    pool: AsyncConnectionPool, monkeypatch: pytest.MonkeyPatch
) -> None:
    vid, volumes = await _ready(pool), Volumes()
    await record.add_claim(pool, vid, DOCS_ITEM, SECRETS["github_token"], owner=OWNER)
    with monkeypatch.context() as before:
        before.setattr(package, "refuse_secrets", lambda *_: None)
        await _approve(pool, vid)
    await _refused("secret_found", volumes.send(pool, vid))
    assert volumes.writes == []
    # The way out: say it again without the token
    await record.add_claim(pool, vid, DOCS_ITEM, "We use OAuth", owner=OWNER)
    await _approve(pool, vid)
    await volumes.send(pool, vid)
    assert len(volumes.writes) == 1


@pytest.mark.parametrize("name", ["notes.md", "NOTES.TXT"])
async def test_a_text_file_from_before_the_check_is_stopped_at_sending(
    pool: AsyncConnectionPool, name: str
) -> None:
    vid, volumes = await _ready(pool), Volumes()

    async def add(file_id: str, text: str) -> None:
        content = volumes.changed[file_id] = text.encode()
        await record.receive_file(
            pool, vid, file_id=file_id, kind="other", name=name, media_type=None,
            size_bytes=len(content), sha256=hashlib.sha256(content).hexdigest(),
            volume_path=f"{PRIVATE}/{vid}/{file_id}", owner=OWNER,
        )
        assert await record.mark_file_checked(pool, file_id, media_type="text/plain")

    secret = SECRETS["databricks_pat"]
    await add("old1", "x" * 690 + f" {secret}\n")  # across two of the chunks that are read
    await _approve(pool, vid)
    error = await _refused("secret_found", volumes.send(pool, vid))
    assert isinstance(error, package.SecretFound)
    assert name in error.words and secret not in error.words
    assert volumes.writes == []
    assert (await _package(pool, vid))["outbox_path"] is None  # nothing was about to go there
    await record.remove_file(pool, vid, "old1", owner=OWNER)
    await add("new1", "Ask your admin for a token\n")
    await _approve(pool, vid)
    await volumes.send(pool, vid)
    assert len(volumes.writes) == 1


async def test_a_stale_approval_is_refused(pool: AsyncConnectionPool) -> None:
    vid, volumes = await _ready(pool), Volumes()
    old = (await _manifest(pool, vid))[1]
    first = await _approve(pool, vid)
    await record.add_claim(pool, vid, "connected.docs", "One more thing", owner=OWNER)
    await _refused("package_changed", volumes.send(pool, vid))
    await _refused("package_changed", package.approve(pool, vid, old, owner=OWNER))
    assert await _approve(pool, vid) != first
    assert volumes.writes == []


async def test_an_update_of_the_app_takes_back_no_approval(
    pool: AsyncConnectionPool, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#485. A send that failed before the update and the one after it write the same bytes."""
    vid, volumes = await _ready(pool), Volumes()
    manifest, sha256 = await _manifest(pool, vid)
    package_id = await _approve(pool, vid)
    volumes.on_write = _raise
    with pytest.raises(ConnectionError):
        await volumes.send(pool, vid)

    monkeypatch.setattr(package, "__version__", "99.0.0")
    monkeypatch.setitem(
        readable.LAYOUTS, 99, lambda manifest, terms: {"read-first.html": "Other words"})
    monkeypatch.setattr(readable, "LAYOUT", 99)
    now = (await _manifest(pool, vid))[0]
    assert (now["app_version"], now["pages"]["layout"]) == ("99.0.0", 99)  # what is new says so
    assert await _stands(pool, vid)
    assert await package.approve(pool, vid, sha256, owner=OWNER) == package_id
    volumes.on_write = None
    assert await volumes.send(pool, vid) == package_id
    before, after = volumes.writes
    assert before == after
    with zipfile.ZipFile(io.BytesIO(after[1])) as sent:
        assert sent.read("manifest.json") == package.canonical_json(manifest)


async def test_a_change_after_an_update_still_ends_the_approval(
    pool: AsyncConnectionPool, monkeypatch: pytest.MonkeyPatch
) -> None:
    vid, volumes = await _ready(pool), Volumes()
    await _approve(pool, vid)
    monkeypatch.setattr(package, "__version__", "99.0.0")
    await record.add_claim(pool, vid, "connected.docs", "One more thing", owner=OWNER)
    assert not await _stands(pool, vid)
    await _refused("package_changed", volumes.send(pool, vid))
    assert volumes.writes == []


@pytest.mark.parametrize("approved_before", ["there were pages", "the layout was dropped"])
async def test_an_approval_of_other_pages_is_asked_for_again(
    pool: AsyncConnectionPool, monkeypatch: pytest.MonkeyPatch, approved_before: str
) -> None:
    """#450: the partner approves the very pages, so ones they never saw end the approval."""
    vid, build = await _ready(pool), package.build_manifest

    def without_pages(now: record.Snapshot, **given: Any) -> tuple[dict[str, Any], str]:
        manifest = {k: v for k, v in build(now, **given)[0].items() if k != "pages"}
        return manifest, hashlib.sha256(package.canonical_json(manifest)).hexdigest()

    with monkeypatch.context() as before:
        if approved_before == "there were pages":
            before.setattr(package, "build_manifest", without_pages)
        await _approve(pool, vid)
    if approved_before == "the layout was dropped":
        monkeypatch.setattr(readable, "LAYOUTS", {99: lambda manifest, terms: {"a.html": "Other"}})
        monkeypatch.setattr(readable, "LAYOUT", 99)
    now = await _snap(pool, vid)
    approved = await package.approved_manifest(pool, now)
    assert approved is not None and not await _stands(pool, vid)
    assert package.changes(approved, package.build_manifest(now)[0]) == [
        {"field": "pages", "by_update": True}]


async def test_pages_that_are_not_the_approved_ones_are_never_written(
    pool: AsyncConnectionPool, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Their hashes are compared once more when the zip is built."""
    vid, volumes = await _ready(pool), Volumes()
    await _approve(pool, vid)
    build = package._build_zip

    async def later(*args: Any) -> None:
        monkeypatch.setitem(
            readable.LAYOUTS, readable.LAYOUT, lambda manifest, terms: {"read-first.html": "Other"})
        await build(*args)

    monkeypatch.setattr(package, "_build_zip", later)
    await _refused("package_changed", volumes.send(pool, vid))
    assert volumes.writes == []


async def test_the_questions_named_by_id_are_on_the_page_in_words(
    pool: AsyncConnectionPool,
) -> None:
    vid = await _ready(pool)
    await record.set_fact(pool, vid, "uses_genie", False, "No Genie", owner=OWNER)
    manifest, _ = await _manifest(pool, vid)
    checklist = (await _snap(pool, vid)).checklist
    pages = package.pages_of(manifest)
    assert checklist is not None and pages is not None
    named = {"uses_genie"} | {fact for item in manifest["items"] for fact in item["unanswered"]}
    words = {f.id: f.question for f in checklist.facts}
    for fact in named:
        assert f"{html.escape(words[fact])}</bdi> (<bdi>{fact}" in pages["read-first.html"] + pages[
            "app-results.html"]


def test_a_change_is_the_updates_only_if_no_value_is_different() -> None:
    approved = {"app_version": "1", "pages": 1, "score": 60, "gone": 1,
                "items": [{"id": "a", "old": 1}]}
    assert package.changes(approved, {**approved, "app_version": "2"}) == []
    now = {"app_version": "2", "pages": 2, "score": 61, "new": [], "items": [{"id": "a", "new": 1}]}
    assert package.changes(approved, now) == [
        {"field": "gone", "by_update": True}, {"field": "items", "by_update": True},
        {"field": "new", "by_update": True}, {"field": "score", "by_update": False},
    ]
    for items in ([{"id": "b", "new": 1}], [{"id": "a", "old": 1}] * 2, []):
        assert package.changes(approved, {**approved, "items": items}) == [
            {"field": "items", "by_update": False}]


def _before_check(
    monkeypatch: pytest.MonkeyPatch, number: int, change: Callable[[], Awaitable[Any]]
) -> None:
    """Run ``change`` just before the given one of the three checks that ``send`` makes."""
    hold, checks = record.hold_for_package, 0

    @contextlib.asynccontextmanager
    async def counted(*args: Any, **given: Any) -> AsyncIterator[record.HeldForPackage]:
        nonlocal checks
        checks += 1
        if checks == number:
            await change()
        async with hold(*args, **given) as held:
            yield held

    monkeypatch.setattr(record, "hold_for_package", counted)


@pytest.mark.parametrize("number", [2, 3], ids=["zip being built", "about to write"])
@pytest.mark.parametrize("change", ["file withdrawn", "another package approved"])
async def test_a_change_while_sending_stops_it(
    pool: AsyncConnectionPool, monkeypatch: pytest.MonkeyPatch, number: int, change: str
) -> None:
    vid, volumes = await _ready(pool), Volumes()
    await _prove_twice(pool, vid)
    await _approve(pool, vid)

    async def withdraw() -> None:
        await record.remove_file(pool, vid, "doc1", owner=OWNER)

    async def approve_another() -> None:
        monkeypatch.undo()  # approving holds the validation too
        await record.add_claim(pool, vid, "connected.docs", "One more thing", owner=OWNER)
        await _approve(pool, vid)

    _before_check(monkeypatch, number, withdraw if change == "file withdrawn" else approve_another)
    await _refused("package_changed", volumes.send(pool, vid))
    assert volumes.writes == []
    # The second check stops it before the outbox is even recorded; only the third comes after
    paths = await _run(pool, "SELECT outbox_path FROM codaf.validation_packages")
    assert any(path for (path,) in paths) == (number == 3)


async def test_only_the_package_that_was_named_is_sent(pool: AsyncConnectionPool) -> None:
    """A page that still shows the first package must not send the second."""
    vid, volumes = await _ready(pool), Volumes()
    first = (await _manifest(pool, vid))[1]
    await _approve(pool, vid)
    await record.add_claim(pool, vid, "connected.docs", "One more thing", owner=OWNER)
    second = (await _manifest(pool, vid))[1]
    package_id = await _approve(pool, vid)
    await _refused("package_changed", volumes.send(pool, vid, manifest_sha256=first))
    assert volumes.writes == [] and (await _package(pool, vid))["outbox_path"] is None
    assert await volumes.send(pool, vid, manifest_sha256=second) == package_id
    # Sent now: the same answer again for that one. For the other there is nothing left to approve
    assert await volumes.send(pool, vid, manifest_sha256=second) == package_id
    await _refused("no_open_cycle", volumes.send(pool, vid, manifest_sha256=first))
    assert len(volumes.writes) == 1


@pytest.mark.parametrize("number", [2, 3], ids=["zip being built", "about to write"])
async def test_the_named_package_is_checked_again_under_the_lock(
    pool: AsyncConnectionPool, monkeypatch: pytest.MonkeyPatch, number: int
) -> None:
    """Even if the approved row itself came to stand for something else that may be sent."""
    vid, volumes = await _ready(pool), Volumes()
    await _approve(pool, vid)

    async def replace() -> None:
        await record.add_claim(pool, vid, "connected.docs", "One more thing", owner=OWNER)
        await _run(pool, "UPDATE codaf.validation_packages SET manifest_sha256 = %s",
                   (await _manifest(pool, vid))[1])

    _before_check(monkeypatch, number, replace)
    await _refused("package_changed", volumes.send(pool, vid))
    assert volumes.writes == []
    assert ((await _package(pool, vid))["outbox_path"] is not None) == (number == 3)


async def _prove_twice(db: AsyncConnectionPool, vid: str) -> None:
    """Prove everything a second way, so that losing the document leaves it sendable."""
    snap = await record.get_validation(db, vid, owner=OWNER)
    assert snap.checklist is not None
    for item in snap.checklist.items:
        if item.must_pass:
            await _observe(db, vid, item.id, "demo", "demo1")
            for source in {s for group in item.proof for s in group} & {"log"}:
                await _observe(db, vid, item.id, source, "d", user_agent=AGENT)


@pytest.mark.parametrize(
    "change", [_bytes("demo1")[::-1], b"", _bytes("demo1") + b"x"], ids=["edited", "cut", "longer"]
)
async def test_a_file_changed_in_the_private_volume_is_not_sent(
    pool: AsyncConnectionPool, change: bytes
) -> None:
    vid, volumes = await _ready(pool), Volumes()
    await _approve(pool, vid)
    volumes.changed["demo1"] = change
    await _refused("file_changed", volumes.send(pool, vid))
    assert volumes.writes == []
    assert (await record.get_validation(pool, vid, owner=OWNER)).is_open


async def test_volumes_that_swapped_or_match_are_refused(pool: AsyncConnectionPool) -> None:
    vid, volumes = await _ready(pool), Volumes()
    await _approve(pool, vid)
    for private, outbox, code in (
        (OUTBOX, PRIVATE, "volume_role_conflict"),
        (OUTBOX, "/Volumes/MAIN/pf/Private", "volume_role_conflict"),
        (PRIVATE, "/Volumes/Main/PF/Private", "same_volume"),
        (PRIVATE, "/Volumes/main/pf/outbox/..", "bad_volume_path"),
    ):
        given = {"private_override": private, "outbox_override": outbox}
        await _refused(code, _approve(pool, vid, **given))
        await _refused(code, volumes.send(pool, vid, **given))
    await _run(pool, "UPDATE codaf.validation_settings SET outbox_volume = NULL")
    await _refused("volumes_not_set", _approve(pool, vid))
    await _refused("volumes_not_set", volumes.send(pool, vid))
    assert volumes.writes == []


async def test_a_deploys_own_outbox_wins_in_any_spelling(pool: AsyncConnectionPool) -> None:
    vid, volumes = await _ready(pool), Volumes()
    await _approve(pool, vid)
    await volumes.send(pool, vid, outbox_override="/Volumes/Main/pf/Deploy")
    assert volumes.writes[0][0].startswith("/Volumes/main/pf/deploy/")


def test_a_path_outside_the_outbox_is_refused() -> None:
    package.check_outbox_path(f"{OUTBOX}/a.zip", OUTBOX)
    for path in (
        f"{PRIVATE}/a.zip", f"{OUTBOX}2/a.zip", f"{OUTBOX}/../private/a.zip", OUTBOX,
        f"{OUTBOX}/", f"{OUTBOX}/a.zip\n", "/tmp/a.zip", "",
    ):
        with pytest.raises(record.RecordError, match="outside_outbox"):
            package.check_outbox_path(path, OUTBOX)


async def test_send_looks_at_the_path_just_before_the_write(
    pool: AsyncConnectionPool, monkeypatch: pytest.MonkeyPatch
) -> None:
    vid, volumes = await _ready(pool), Volumes()
    await _approve(pool, vid)
    monkeypatch.setattr(package, "_outbox_path", lambda held: "/Volumes/main/pf/third/a.zip")
    await _refused("outside_outbox", volumes.send(pool, vid))
    assert volumes.writes == []


@pytest.mark.parametrize(("files", "code"), [
    ({"a.b": "x.pdf"}, "bad_file_id"),
    ({"a": "b-c.pdf", "a-b": "c.pdf"}, "duplicate_entry"),
    ({"a": "x.pdf", "A": "X.pdf"}, "duplicate_entry"),
])
async def test_files_that_could_collide_in_the_zip_are_refused(
    pool: AsyncConnectionPool, files: dict[str, str], code: str
) -> None:
    vid, volumes = await _ready(pool), Volumes()
    package_id = await _approve(pool, vid)
    for file_id, name in files.items():
        await _add_file(pool, vid, file_id, "other", name=name)
    await _refused(code, _approve(pool, vid))
    await _run(
        pool, "UPDATE codaf.validation_packages SET manifest_sha256 = %s WHERE package_id = %s",
        (await _manifest(pool, vid))[1], package_id,
    )
    await _refused(code, volumes.send(pool, vid))
    assert volumes.writes == []


async def test_a_crash_after_the_write_neither_loses_nor_doubles_the_package(
    pool: AsyncConnectionPool, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One path per approval and the same bytes every time, so sending again replaces the zip."""
    vid, volumes = await _ready(pool), Volumes()
    package_id = await _approve(pool, vid)

    async def crash() -> None:
        # The path was committed before the write, so the outbox keeps its role whatever happens
        rows = await _run(pool, "SELECT outbox_path, zip_sha256 FROM codaf.validation_packages")
        assert rows == [(volumes.writes[-1][0],
                         hashlib.sha256(volumes.writes[-1][1]).hexdigest())]
        raise ConnectionError("killed")

    volumes.on_write = crash
    with pytest.raises(ConnectionError):
        await volumes.send(pool, vid)
    row = await _package(pool, vid)
    assert (row["state"], row["outbox_path"]) == ("approved", volumes.writes[0][0])
    assert (await record.get_validation(pool, vid, owner=OWNER)).is_open
    await _refused("volume_role_conflict", record.check_volume_roles(pool, OUTBOX, None))
    # A zip may be in this outbox, so the approval does not carry over to another one
    elsewhere = {"outbox_override": "/Volumes/main/pf/elsewhere"}
    await _refused("outbox_changed", volumes.send(pool, vid, **elsewhere))

    # Killed between the write and the commit: neither half is recorded
    volumes.on_write = None
    with monkeypatch.context() as patched:
        async def no_mark(*_: Any, **__: Any) -> bool:
            raise ConnectionError("killed")

        patched.setattr(record, "mark_sent", no_mark)
        with pytest.raises(ConnectionError):
            await volumes.send(pool, vid)
    assert (await _package(pool, vid))["state"] == "approved"

    assert await volumes.send(pool, vid) == package_id
    assert len(volumes.writes) == 3 and len(set(volumes.writes)) == 1
    assert (await _package(pool, vid))["state"] == "written"

    # Approved again for another outbox after a crash: a new row, and the old one still remembers
    other = await _ready_again(pool, vid)
    volumes.on_write = _raise
    await _looked_at(pool)
    await _approve(pool, other)
    with pytest.raises(ConnectionError):
        await volumes.send(pool, other)
    volumes.on_write = None
    await _approve(pool, other, **elsewhere)
    await volumes.send(pool, other, **elsewhere)
    assert volumes.writes[-1][0].startswith("/Volumes/main/pf/elsewhere/")
    await _refused("volume_role_conflict", record.check_volume_roles(pool, OUTBOX, None))


@pytest.mark.parametrize(("error", "over"), [
    (PermanentFailure("http_403"), True), (AuthExpired("http_401"), True),
    (TemporaryFailure("connection"), False), (TemporaryFailure("http_504"), False),
    (TimeoutError(), False),
], ids=str)
async def test_a_write_stays_noted_unless_the_volume_refused_it(
    pool: AsyncConnectionPool, error: Exception, over: bool
) -> None:
    """Without an answer, or with one from a proxy, the zip may still land."""
    vid, volumes = await _ready(pool), Volumes()
    await _approve(pool, vid)

    async def fail() -> None:
        assert (await _package(pool, vid))["written_at"] is not None  # committed before the write
        raise error

    volumes.on_write = fail
    with contextlib.suppress(Exception):
        await volumes.send(pool, vid)
    assert ((await _package(pool, vid))["written_at"] is None) == over
    # A refusal says how that try ended, not how the one before it did
    error = PermanentFailure("http_403")
    with pytest.raises(PermanentFailure):
        await volumes.send(pool, vid)
    assert ((await _package(pool, vid))["written_at"] is None) == over


async def test_a_write_that_ended_does_not_end_the_note_of_a_later_one(
    pool: AsyncConnectionPool,
) -> None:
    """Two sends of one package lose their lock. The volume answers the first while the second is
    still on its way."""
    vid, first, second = await _ready(pool), Volumes(), Volumes()
    await _approve(pool, vid)
    on_its_way, lost = asyncio.Event(), asyncio.Event()
    sending: list[asyncio.Task[str]] = []

    async def write_second() -> None:
        on_its_way.set()
        await lost.wait()
        raise TemporaryFailure("connection")

    async def write_first() -> None:
        await _run(pool, "SELECT pg_terminate_backend(pid) FROM pg_stat_activity"
                         " WHERE state = 'idle in transaction'")
        sending.append(asyncio.create_task(second.send(pool, vid)))
        async with asyncio.timeout(10):
            await on_its_way.wait()

    first.on_write, second.on_write = write_first, write_second
    with pytest.raises(psycopg.OperationalError):
        await first.send(pool, vid)
    began = (await _package(pool, vid))["written_at"]
    lost.set()
    with pytest.raises(TemporaryFailure):
        await sending[0]
    assert began is not None and (await _package(pool, vid))["written_at"] == began


async def test_the_sent_time_is_when_the_package_was_there(pool: AsyncConnectionPool) -> None:
    """Not when the write began, which can be minutes before."""
    vid, volumes = await _ready(pool), Volumes()
    await _approve(pool, vid)
    landed: list[Any] = []

    async def land() -> None:
        landed.extend(await _run(
            pool, "SELECT clock_timestamp(), clock_timestamp() + INTERVAL '1 year'"
        ))

    volumes.on_write = land
    await volumes.send(pool, vid)
    ((at, a_year_later),) = landed
    now = await record.get_validation(pool, vid, owner=OWNER)
    assert (await _package(pool, vid))["written_at"] > at and now.cycle["sent_at"] > at
    assert now.validation["valid_until"] > a_year_later


async def _raise() -> None:
    raise ConnectionError("killed")


async def _ready_again(db: AsyncConnectionPool, vid: str) -> str:
    """The next cycle of the same validation, proven again."""
    old = await record.get_validation(db, vid, owner=OWNER)
    await record.open_resubmit(db, vid, owner=OWNER)
    files = {f["name"]: f["file_id"] for f in
             (await record.get_validation(db, vid, owner=OWNER)).files}
    was = {f["file_id"]: files[f["name"]] for f in old.files}
    for o in old.observations:
        await _observe(
            db, vid, o["item_id"], o["source"], was.get(o["subject"], o["subject"]),
            o["observation"], **o["evidence"],
        )
    return vid


async def test_the_zip_never_stays_on_disk_and_has_a_size_limit(
    pool: AsyncConnectionPool, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    vid, volumes = await _ready(pool), Volumes()
    await _approve(pool, vid)

    async def nothing_named() -> None:
        assert list(tmp_path.iterdir()) == []

    volumes.on_read = volumes.on_write = nothing_named
    with monkeypatch.context() as patched:
        patched.setattr(package, "MAX_PACKAGE_BYTES", 100)
        await _refused("package_too_large", _approve(pool, vid))
        await _refused("package_too_large", volumes.send(pool, vid))
    assert volumes.writes == []
    await volumes.send(pool, vid)
    assert list(tmp_path.iterdir()) == []


async def test_a_slow_outbox_is_given_up_on(
    pool: AsyncConnectionPool, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The write holds the validation's row, so it may not take forever."""
    vid, volumes = await _ready(pool), Volumes()
    await _approve(pool, vid)
    monkeypatch.setattr(package, "WRITE_SECONDS", 0.05)
    volumes.on_write = lambda: asyncio.sleep(30)
    await _refused("outbox_timeout", volumes.send(pool, vid))
    assert (await record.get_validation(pool, vid, owner=OWNER)).is_open


async def test_a_long_write_holds_up_only_its_own_validation(
    db_conn: psycopg.AsyncConnection, pg_dsn: str
) -> None:
    """The app has few pooled connections, and the settings belong to every validation."""
    async with AsyncConnectionPool(
        pg_dsn, min_size=1, max_size=1, open=False, timeout=5, kwargs={"autocommit": True}
    ) as pool:
        vid, volumes = await _ready(pool), Volumes()
        await _approve(pool, vid)
        withdrawn: list[asyncio.Task[Any]] = []

        async def meanwhile() -> None:
            await record.put_settings(
                pool, private_volume=PRIVATE, outbox_volume=OUTBOX, warehouse_id="w",
                updated_by=OWNER,
            )
            withdrawn.append(asyncio.create_task(
                record.remove_file(db_conn, vid, "doc1", owner=OWNER)
            ))
            await asyncio.sleep(0.2)
            assert not withdrawn[0].done()  # this validation is still held

        volumes.on_write = meanwhile
        await asyncio.wait_for(volumes.send(pool, vid), 20)
        await _refused("no_open_cycle", withdrawn[0])
        assert len(volumes.writes) == 1


async def test_a_thread_never_outlives_the_file_it_works_on() -> None:
    """A stopped send closes its temporary file, so it waits for a write that has begun."""
    started, finish, ended = threading.Event(), threading.Event(), []

    def work() -> None:
        started.set()
        finish.wait(5)
        ended.append(True)

    task = asyncio.create_task(package._in_thread(work))
    await asyncio.to_thread(started.wait, 5)
    for _ in range(3):  # asked again and again, as a cancelled scope does
        task.cancel()
        await asyncio.sleep(0.01)
    assert not task.done()
    finish.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert ended == [True]


async def test_the_zip_is_built_and_hashed_off_the_event_loop(
    pool: AsyncConnectionPool, monkeypatch: pytest.MonkeyPatch
) -> None:
    vid, volumes = await _ready(pool), Volumes()
    await _approve(pool, vid)
    loop, threads = threading.get_ident(), []
    write, digest = zipfile._ZipWriteFile.write, hashlib.file_digest

    def seen(real: Callable[..., Any]) -> Callable[..., Any]:
        def call(*args: Any) -> Any:
            threads.append(threading.get_ident())
            return real(*args)
        return call

    monkeypatch.setattr(zipfile._ZipWriteFile, "write", seen(write))
    monkeypatch.setattr(hashlib, "file_digest", seen(digest))
    # The manifest is small and is written with the archive's header, on the loop
    monkeypatch.setattr(zipfile.ZipFile, "writestr", lambda self, entry, data: None)
    await volumes.send(pool, vid)
    assert len(threads) > len(FILES) and loop not in threads


# --- The writer -------------------------------------------------------------------------------

ACCESS = {"host": "https://workspace.example.com", "token": "owner-token-value"}


class Outbox(httpx.AsyncBaseTransport):
    def __init__(self, status: int = 204) -> None:
        self.status, self.requests, self.bodies = status, [], []

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        self.bodies.append(b"".join([part async for part in request.stream]))
        return httpx.Response(self.status)


async def test_the_writer_replaces_the_package_and_sends_all_of_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(package, "WRITE_CHUNK_BYTES", 7)
    outbox, body = Outbox(), b"zip bytes " * 5
    await package.write_outbox(
        f"{OUTBOX}/c1.zip", io.BytesIO(body), size=len(body), outbox="/Volumes/Main/pf/OUTBOX",
        transport=outbox, **ACCESS,
    )
    (request,) = outbox.requests
    assert (request.method, request.url.path, dict(request.url.params)) == (
        "PUT", f"/api/2.0/fs/files{OUTBOX}/c1.zip", {"overwrite": "true"},
    )
    assert outbox.bodies == [body]
    assert request.headers["content-length"] == str(len(body))
    assert "transfer-encoding" not in request.headers


async def test_the_writer_can_reach_nothing_but_a_package_in_the_outbox() -> None:
    outbox = Outbox()
    for path in (f"{PRIVATE}/c1.zip", f"{PRIVATE}/validations/v1/f1", f"{OUTBOX}/a/b.zip",
                 f"{OUTBOX}/../private/a.zip", f"{OUTBOX}/a.zip?x=1", f"{OUTBOX}/client.py"):
        await _refused("outside_outbox", package.write_outbox(
            path, io.BytesIO(b"x"), size=1, outbox=OUTBOX, transport=outbox, **ACCESS,
        ))
    assert outbox.requests == []


@pytest.mark.parametrize(("status", "kind"), [
    (401, AuthExpired), (403, PermanentFailure), (503, TemporaryFailure),
])
async def test_a_refused_write_is_an_error(status: int, kind: type[Exception]) -> None:
    with pytest.raises(kind):
        await package.write_outbox(
            f"{OUTBOX}/c1.zip", io.BytesIO(b"x"), size=1, outbox=OUTBOX, transport=Outbox(status),
            **ACCESS,
        )


async def test_only_the_owner_approves_and_sends(pool: AsyncConnectionPool) -> None:
    vid, volumes = await _ready(pool), Volumes()
    for stranger in ("other@example.com", None):
        await _refused("not_found", _approve(pool, vid, owner=stranger))
    await _approve(pool, vid)
    for stranger in ("other@example.com", None):
        await _refused("not_found", volumes.send(pool, vid, owner=stranger))
    assert volumes.writes == []


def test_no_agent_tool_or_background_handler_can_reach_the_door() -> None:
    """Only the owner's request handler may import the module, by any spelling."""
    root = Path(codaf.__file__).parent
    allowed = {root / "validation/package.py", root / "api/validations.py"}
    for path in set(root.rglob("*.py")) - allowed:
        module = ("codaf", *path.relative_to(root).with_suffix("").parts)
        for node in ast.walk(ast.parse(path.read_text())):
            names: list[str] = []
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                base = ".".join(module[: -node.level]) if node.level else ""
                source = ".".join(filter(None, (base, node.module)))
                names = [source, *(f"{source}.{alias.name}" for alias in node.names)]
            elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                names = [node.value]  # importlib.import_module("...")
            assert "codaf.validation.package" not in names, path
