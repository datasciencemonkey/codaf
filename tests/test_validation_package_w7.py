"""The one door out (#375): what a package holds, and what ``approve`` and ``send`` refuse."""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from typing import Any

import psycopg

from codaf.validation import package, record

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
        db, vid, file_id=file_id, kind=kind, name=name or f"{file_id}.bin", media_type=None,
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
    snap = await record.get_validation(db, vid, owner=OWNER)
    await record.add_observation(
        db, cycle_id=snap.cycle["cycle_id"], work_id=f"w{len(snap.observations)}", item_id=item,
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
    await _add_file(db_conn, vid, "bad1", "demo", name="old.mp4")
    await _observe(db_conn, vid, "connected.demo", "demo", "bad1", "contradicts")
    await record.remove_file(db_conn, vid, "bad1", owner=OWNER)
    await _add_file(db_conn, vid, "fine1", "demo", state="removed")  # contradicted nothing

    manifest, sha256 = await _manifest(db_conn, vid)
    text = package.canonical_json(manifest)
    assert hashlib.sha256(text).hexdigest() == sha256
    assert (await _manifest(db_conn, vid))[1] == sha256
    assert b"leak" not in text.lower() and OWNER.encode() not in text
    assert b"/Volumes" not in text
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
    assert [(f["file_id"], f["kind"], f["size_bytes"]) for f in manifest["files"]] == [
        (f, k, len(_bytes(f))) for f, k in FILES.items()
    ]
    assert manifest["points"] == [{
        "title": "Writes a table", "detail": None, "source": "partner", "file_id": "demo1",
        "start_s": 2.0,
    }]
    assert manifest["facts"] == [
        {"id": "uses_genie", "value": False, "reason": "No Genie"},
        {"id": "uses_sql", "value": True, "reason": None},
    ]
    assert manifest["claims"] == [{"item_id": "connected.docs", "words": "We use OAuth"}]
    assert [(f["name"], f["contradicted"]) for f in manifest["withdrawn_files"]] == [
        ("old.mp4", ["connected.demo"])
    ]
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
