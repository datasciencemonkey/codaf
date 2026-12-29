"""The same bytes, removed and uploaded again, are the same file for a package's reader (#509).

Since #533 such a file keeps its first answer and is not asked about again. The records here are
from before that, and their packages must go on saying what they said.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock

import psycopg
import pytest

import test_validation_package_w7 as w7
from codaf.validation import compared, record
from codaf.validation.package import build_manifest
from test_validation_handlers_w9 import Case, case, rig  # noqa: F401 - fixtures
from test_validation_order_w9 import World
from test_validation_package_w7 import OWNER, _add_file, _items, _manifest, _observe, _ready
from test_validation_summary_508 import BEFORE, TOGETHER, _said

ITEM = "connected.oauth.u2m"
AGAIN = "The file was removed, and the same file was uploaded again."
SPOKE = ("It no longer counts: Document: <sign-in.pdf> spoke against People sign in"
         f" with OAuth Must have, in check 1. {AGAIN} The same file is in this package")


@pytest.fixture(autouse=True)
def same_bytes(monkeypatch: pytest.MonkeyPatch) -> None:
    """Files whose id starts with "same" have the same contents."""
    monkeypatch.setattr(record, "_take_over", AsyncMock(return_value=False))
    plain = w7._bytes
    monkeypatch.setattr(
        w7, "_bytes", lambda file_id: plain("same" if file_id.startswith("same") else file_id))


async def _against(db: Any, vid: str, file_id: str, name: str = "sign-in.pdf") -> None:
    """It speaks against the item, and is removed."""
    await _add_file(db, vid, file_id, "other", name=name)
    await _observe(db, vid, ITEM, "document", file_id, "contradicts")
    await record.remove_file(db, vid, file_id, owner=OWNER)


@pytest.mark.parametrize("next_check", [False, True])
async def test_the_page_links_both_names_and_both_answers(
    db_conn: psycopg.AsyncConnection, next_check: bool
) -> None:
    vid = await _ready(db_conn)
    if next_check:  # removed as the copy that the new check has, or in the check before
        await _against(db_conn, vid, "same1")
        await record.open_resubmit(db_conn, vid, owner=OWNER)
    else:
        await _against(db_conn, vid, "same1")
    await _add_file(db_conn, vid, "same2", "other", name="oauth-guide.pdf")
    # Not compared yet: nothing is said for it
    manifest, _ = await _manifest(db_conn, vid)
    assert _said(manifest)[BEFORE] == (
        f"{SPOKE} as <oauth-guide.pdf>. Now it has no answer about People sign in with OAuth.")
    await _observe(db_conn, vid, ITEM, "document", "same2", "supports")

    manifest, _ = await _manifest(db_conn, vid)
    assert _said(manifest)[BEFORE] == (
        f"{SPOKE} as <oauth-guide.pdf>. Now it shows People sign in with OAuth.")
    assert manifest["withdrawn_files"] == []
    (earlier,) = manifest["earlier_contradictions"]
    assert (earlier["file_id"], earlier["name"]) == ("same2", "sign-in.pdf")
    assert {"source": "document", "observation": "supports", "file_id": "same2"} in _items(
        manifest)[ITEM]["evidence"]


async def test_a_copy_that_was_removed_in_the_next_check_is_linked_too(
    db_conn: psycopg.AsyncConnection,
) -> None:
    vid = await _ready(db_conn)
    await _add_file(db_conn, vid, "same1", "other", name="sign-in.pdf")
    await _observe(db_conn, vid, ITEM, "document", "same1", "contradicts")
    await record.open_resubmit(db_conn, vid, owner=OWNER)
    now = await record.get_validation(db_conn, vid, owner=OWNER)
    (copy,) = [f["file_id"] for f in now.files if f["name"] == "sign-in.pdf"]
    await record.remove_file(db_conn, vid, copy, owner=OWNER)
    await _add_file(db_conn, vid, "same2", "other", name="oauth-guide.pdf")
    await _observe(db_conn, vid, ITEM, "document", "same2", "not_found")
    assert _said((await _manifest(db_conn, vid))[0])[BEFORE] == (
        f"{SPOKE} as <oauth-guide.pdf>. Now it does not show People sign in with OAuth.")


async def test_other_bytes_keep_the_words_of_a_removed_file(
    db_conn: psycopg.AsyncConnection,
) -> None:
    vid = await _ready(db_conn)
    await _against(db_conn, vid, "same1")
    await _add_file(db_conn, vid, "other2", "other", name="sign-in.pdf")
    await _observe(db_conn, vid, ITEM, "document", "other2", "supports")
    manifest, _ = await _manifest(db_conn, vid)
    assert _said(manifest)[BEFORE] == (
        "It no longer counts: Document: <sign-in.pdf> (not in this package) spoke"
        " against People sign in with OAuth Must have, in check 1. The file was removed.")
    assert [f["file_id"] for f in manifest["withdrawn_files"]] == ["same1"]


async def test_a_file_removed_by_mistake_is_told_of_calmly(
    db_conn: psycopg.AsyncConnection,
) -> None:
    """Same name, same answer: it speaks against the item now, and nothing is said of the past."""
    vid = await _ready(db_conn)
    await _against(db_conn, vid, "same1")
    await _add_file(db_conn, vid, "same2", "other", name="sign-in.pdf")
    await _observe(db_conn, vid, ITEM, "document", "same2", "contradicts")
    manifest, _ = await _manifest(db_conn, vid)
    assert manifest["earlier_contradictions"] == manifest["withdrawn_files"] == []
    said = _said(manifest)
    assert BEFORE not in said and said[TOGETHER].startswith(
        "Something speaks against: People sign in with OAuth Must have. The partner has not said"
        " yes to it. The app saw: Demo: <demo1.bin>")
    assert "Document: <sign-in.pdf>, which speaks against it" in said[TOGETHER]


async def test_it_says_how_often_the_same_file_was_tried(db_conn: psycopg.AsyncConnection) -> None:
    vid = await _ready(db_conn)
    await _against(db_conn, vid, "same1", "a.pdf")
    await _against(db_conn, vid, "same2", "b.pdf")
    await _add_file(db_conn, vid, "same3", "other", name="c.pdf")
    await _observe(db_conn, vid, ITEM, "document", "same3", "supports")
    (earlier,) = (await _manifest(db_conn, vid))[0]["earlier_contradictions"]
    assert (earlier["name"], earlier["why"]) == (
        "b.pdf", f"{AGAIN} It spoke against an item and was removed 2 times.")
    # Removed once more, it is a withdrawn file like any other
    await record.remove_file(db_conn, vid, "same3", owner=OWNER)
    manifest, _ = await _manifest(db_conn, vid)
    assert [f["name"] for f in manifest["withdrawn_files"]] == ["a.pdf", "b.pdf"]
    assert manifest["earlier_contradictions"][0]["why"] == "The file was removed."


async def test_each_removal_counts_once_across_checks(db_conn: psycopg.AsyncConnection) -> None:
    """In the check before, in this one as the copy of it, and never one that was only copied."""
    vid = await _ready(db_conn)
    await _against(db_conn, vid, "same1")
    await _add_file(db_conn, vid, "same2", "other", name="b.pdf")
    await _observe(db_conn, vid, ITEM, "document", "same2", "contradicts")
    await record.open_resubmit(db_conn, vid, owner=OWNER)
    now = await record.get_validation(db_conn, vid, owner=OWNER)
    (copy,) = [f["file_id"] for f in now.files if f["name"] == "b.pdf"]
    await record.remove_file(db_conn, vid, copy, owner=OWNER)
    await _add_file(db_conn, vid, "same3", "other", name="c.pdf")
    await _observe(db_conn, vid, ITEM, "document", "same3", "supports")
    (earlier,) = (await _manifest(db_conn, vid))[0]["earlier_contradictions"]
    assert earlier["why"] == f"{AGAIN} It spoke against an item and was removed 2 times."


@pytest.mark.parametrize(("between", "name", "why"), [
    ("a changed description", "second.png", compared._REWORDED), ("a year", "first.png", AGAIN)])
async def test_a_real_upload_that_is_asked_again_still_names_the_first_answer(
    case: Case, monkeypatch: pytest.MonkeyPatch, between: str, name: str, why: str  # noqa: F811
) -> None:
    """An upload takes over what is known since #533. After these two it is asked again all the
    same, and the page has to say once what the first answer was."""
    monkeypatch.undo()
    world = World(case, monkeypatch, lambda item, _: "contradicts" if item == ITEM else "supports")
    await case.open()
    await record.confirm_expectations(case.db, case.vid, "It syncs", owner=OWNER)
    fid = await world.upload("other", "sign-in", "first")
    await world.settle()
    await record.remove_file(case.db, case.vid, fid, owner=OWNER)
    if between == "a year":
        await record.mark_sent(case.db, (await case.now()).cycle["cycle_id"], owner=OWNER)
        await case.sql("UPDATE codaf.validations SET next_check_at = NOW()")
        await record.open_renewal(case.db, case.vid)
    else:
        await record.confirm_expectations(case.db, case.vid, "It copies tables", owner=OWNER)
    world.says = lambda *_: "supports"
    await world.upload("other", "sign-in", "second")
    await world.settle()
    now = await case.now()
    assert {o["observation"] for o in compared.counting(now)} == {"supports"}
    (left,) = build_manifest(now)[0]["earlier_contradictions"]
    assert (left["name"], left["why"], [i["id"] for i in left["items"]]) == (name, why, [ITEM])
