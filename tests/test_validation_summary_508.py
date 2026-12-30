"""The summary on top of the page for Databricks (#508): what it says of the four sample packages of
the expert panel, and that it is fair to the honest ones."""

from __future__ import annotations

import io
import json
import re
import zipfile
from collections.abc import Callable, Collection
from typing import Any

import psycopg
import pytest
from psycopg_pool import AsyncConnectionPool

import test_validation_package_w7 as w7
from codaf.validation import package, readable, record
from codaf.validation.checklist import CHECKLIST_DIR, load_ref
from test_validation_package_w7 import (
    COMMIT,
    OWNER,
    Volumes,
    _add_file,
    _answer,
    _approve,
    _looked_at,
    _manifest,
    _observe,
    _ready,
    _snap,
    _stands,
    pool,  # noqa: F401
)

OFF, OTHERS = "Must-haves taken off by a No", "Other must-haves taken off by a No"
TOGETHER, BEFORE = "To go through with the partner", "What spoke against an item before"
NOT_COMPARED, PAPER = "Not compared by the app", "Only a document or a diagram from the partner"
APPLIES = {"uses_sql", "uses_api", "touches_data", "writes_data", "has_users", "runs_unattended",
           "stages_files"}
Sample = Callable[[Any], Any]


def _said(manifest: dict[str, Any]) -> dict[str, str]:
    """Each row of the summary by its title, as somebody reads it. A fold is in brackets."""
    def text(parts: list[dict[str, str]]) -> str:
        # The box that the page puts around the partner's words
        return "".join(
            f"<{part['text']}>" if part["kind"] == "said" else part["text"] for part in parts)

    rows = package.summary_of(manifest)
    assert rows is not None
    said = {}
    for row in rows:
        lines = []
        for line in row["lines"]:
            under = " / ".join(text(entry) for entry in line["under"])
            lines.append(f"[{line['fold']}: {under}]" if line["fold"]
                         else " ".join(filter(None, [text(line["parts"]), under])))
        said[row["title"]] = "\n".join(lines)
    return said


def _unfolded(said: str) -> str:
    return re.sub(r"^\[.*\]$", "", said, flags=re.MULTILINE)


async def _start(db: Any, product: str, words: str, files: dict[str, tuple[str, str]]) -> str:
    async with record.acquire_connection(db) as conn:
        await conn.execute(
            "UPDATE codaf.validation_settings SET private_volume = %s, outbox_volume = %s",
            (w7.PRIVATE, w7.OUTBOX))
    vid = await record.create_validation(
        db, partner_name="Acme", product_name=product, launched_by=OWNER)
    await record.confirm_track(db, vid, "connected_isv", owner=OWNER)
    await record.confirm_expectations(db, vid, words, owner=OWNER)
    await record.set_user_agent(db, vid, "AcmeSync", owner=OWNER)
    for file_id, (kind, name) in files.items():
        await _add_file(db, vid, file_id, kind, name=name)
    return vid


async def _facts(db: Any, vid: str, yes: Collection[str], reason: str) -> None:
    checklist = (await _snap(db, vid)).checklist
    assert checklist is not None
    for fact in checklist.facts:
        await record.set_fact(
            db, vid, fact.id, fact.id in yes, None if fact.id in yes else reason, owner=OWNER)


async def _prove(
    db: Any, vid: str, prefer: Collection[str], subjects: dict[str, str], skip: Collection[str] = ()
) -> None:
    """Each item that counts is shown by the first of ``prefer`` that it takes."""
    at = 0
    for result in (await _snap(db, vid)).results:
        item = result.item
        if result.status in ("not_applicable", "databricks") or item.id in skip:
            continue
        for group in item.proof:
            if source := next((s for s in prefer if s in group), None):
                at += 7
                await _observe(
                    db, vid, item.id, source, {**subjects, "log": "d", "repo": COMMIT}[source],
                    user_agent="AcmeSync", moments=[{"start_s": at % 170, "end_s": at % 170 + 6}])


async def _points(db: Any, vid: str, file_id: str, *said: str) -> list[str]:
    await record.propose_points(db, file_id, [
        {"start_s": n * 9, "what": what, "evidence": "e"} for n, what in enumerate(said, 1)])
    return [p["point_id"] for p in (await _snap(db, vid)).points]


async def strong(db: Any) -> str:
    vid = await _start(db, "Sync", "Sync copies CRM tables. People sign in with OAuth.", {
        "demo1": ("demo", "sync-demo.mp4"), "diagram1": ("diagram", "architecture.png"),
        "doc1": ("other", "setup-guide.pdf")})
    await record.set_source(db, vid, repo="acme/sync", commit_sha=COMMIT, owner=OWNER)
    await _facts(db, vid, APPLIES, "Not part of Sync")
    subjects = {"demo": "demo1", "diagram": "diagram1", "document": "doc1"}
    await _prove(db, vid, ("repo", "demo", "log", "diagram", "document"), subjects)
    await _prove(db, vid, ("log", "demo"), subjects)
    return vid


async def weak(db: Any) -> str:
    vid = await _start(db, "Loader", "Loader puts CSV files in Databricks.", {
        "demo2": ("demo", "demo.mp4"), "diagram2": ("diagram", "arch.png"),
        "doc2": ("other", "guide.pdf"), "old2": ("other", "old-guide.pdf")})
    await _facts(db, vid, APPLIES, "We do not have this")
    await _observe(db, vid, "connected.oauth.u2m", "document", "old2", "contradicts")
    await record.remove_file(db, vid, "old2", owner=OWNER)
    await _prove(
        db, vid, ("log", "demo", "diagram", "document"),
        {"demo": "demo2", "diagram": "diagram2", "document": "doc2"},
        skip=("connected.oauth.m2m", "connected.guided_setup", "connected.uc.least_privilege"))
    await _observe(db, vid, "connected.guided_setup", "demo", "demo2", "not_found")
    await record.add_claim(
        db, vid, "connected.uc.least_privilege", "It needs only MODIFY.", owner=OWNER)
    return vid


async def looks_better(db: Any) -> str:
    """The demo is looked at first, and then the No comes. The rest is a text of the partner's."""
    vid = await _start(db, "Bridge", "Bridge moves data to and from Databricks with OAuth.", {
        "demo3": ("demo", "demo.mp4"), "diagram3": ("diagram", "arch.png"),
        "say3": ("other", "security-whitepaper.txt")})
    await _observe(db, vid, "connected.uc.managed_tables", "demo", "demo3",
                   moments=[{"start_s": 30, "end_s": 41}])
    await _observe(db, vid, "connected.genie.branding", "demo", "demo3", "contradicts",
                   moments=[{"start_s": 70, "end_s": 75}])
    await _observe(db, vid, "connected.genie.attribution", "demo", "demo3", "not_found")
    await _facts(db, vid, {"uses_sql", "has_users"}, "Not in scope")
    left_out, reworded = await _points(
        db, vid, "demo3", "Genie answers a question", "Rows are inserted one by one")
    await _answer(db, vid, left_out, "dismissed")
    await _answer(db, vid, reworded, title="Data arrives")
    await _prove(db, vid, ("document", "diagram", "log", "demo"),
                 {"demo": "demo3", "diagram": "diagram3", "document": "say3"})
    return vid


async def answers(db: Any, vid: str | None = None) -> str:
    """The strong one was sent, and Databricks asked something."""
    vid = vid or await strong(db)
    await _looked_at(db)
    await _approve(db, vid)
    await Volumes().send(db, vid)
    await record.add_questions(db, vid, [
        {"words": "Show the bulk load.", "item_id": "connected.ingest.bulk"},
        {"words": "Which clouds?", "item_id": None}], owner=OWNER)
    first = (await _snap(db, vid)).questions[0]["question_id"]
    await record.answer_question(db, vid, first, "See the new clip.", owner=OWNER)
    await _looked_at(db)
    return vid


async def test_an_honest_strong_package_has_a_short_calm_summary(pool: Any) -> None:  # noqa: F811
    vid = await strong(pool)
    assert (await _snap(pool, vid)).score.shown == 100
    said = _said((await _manifest(pool, vid))[0])
    # Its setup documents are the proof that is asked for, so there is no row about paper (#568).
    assert list(said) == [TOGETHER, NOT_COMPARED, "The checklist", OFF]
    assert said[TOGETHER].splitlines() == [
        "The partner has not said yes to these, and the app found nothing that shows them:"
        " Metadata use follows the Acceptable Use Policy",
        "Every other item has each kind of proof that is asked for, as the app counts it, or was"
        " taken off by a No."]
    assert said["The checklist"] == "connected_isv@1 is a draft. Its items can still change."
    assert said[OFF].startswith(
        "25, with nothing about them in the evidence. The partner's reason for each:"
        " <Not part of Sync>.\n"
        "Lakebase connections carry your name; ")
    assert ("Does the product connect with JDBC? (uses_jdbc) No. The partner's reason: <Not"
            " part of Sync>. It took off: The current Databricks JDBC driver") in said[OFF]


async def test_a_weak_honest_package_names_what_is_open(pool: Any) -> None:  # noqa: F811
    said = _said((await _manifest(pool, await weak(pool)))[0])
    assert said[TOGETHER].splitlines()[:2] == [
        "There is only the partner's word for: Works without admin rights Must have. The partner"
        " says: <It needs only MODIFY.>. The app saw nothing that shows it",
        "The partner has not said yes to these, and the app found nothing that shows them:"
        " Unattended work signs in with OAuth Must have / A guided setup Must have / Metadata use"
        " follows the Acceptable Use Policy"]
    assert said[BEFORE] == (
        "It no longer counts: Document: <old-guide.pdf> (not in this package) spoke"
        " against People sign in with OAuth Must have, in check 1. The file was removed.")
    assert OTHERS not in said and "nothing about them in the evidence" in said[OFF]


async def test_a_no_that_the_evidence_is_about_is_marked(pool: Any) -> None:  # noqa: F811
    vid = await looks_better(pool)
    assert (await _snap(pool, vid)).score.shown == 100
    said = _said((await _manifest(pool, vid))[0])
    assert said[OFF] == (
        "There is evidence about: Writes to managed tables by default. No to: Does the product load"
        " data into Databricks? The partner's reason: <Not in scope>. Evidence: Demo: <demo.mp4>,"
        " at 0:30 to 0:41 / Named Databricks Genie, with the logo. No to: Does the product show"
        " answers from Genie? The partner's reason: <Not in scope>. Evidence: Demo: <demo.mp4>, at"
        " 1:10 to 1:15, which speaks against it")
    assert said["Other demo points"] == (
        "1 that the app saw and the partner left out or withdrew with the clip, at 0:09 in"
        " <demo.mp4>. Listed below.")
    # Only looked for and not found is no evidence about it
    others = _unfolded(said[OTHERS])
    assert "Genie answers show where they came from" in others
    assert "Writes to managed tables" not in others and "31, with nothing" in others
    assert said[TOGETHER].splitlines()[0] == (
        "Something speaks against: Named Databricks Genie, with the logo Must have. The partner"
        " says: Does the product show answers from Genie? No, because <Not in scope>. The app saw:"
        " Demo: <demo.mp4>, at 1:10 to 1:15, which speaks against it")
    assert "After a No, the app compares nothing with the items that it takes off." in said[
        NOT_COMPARED]
    assert said[PAPER].startswith("Nothing seen in a demo, in the logs or in the code shows these:"
                                  " People sign in with OAuth Must have: Document: <security-white")
    assert "Written setup documents" not in said[PAPER]  # it asks for nothing but a document


async def test_an_answer_to_databricks_says_so_near_the_top(pool: Any) -> None:  # noqa: F811
    said = _said((await _manifest(pool, await answers(pool)))[0])
    assert list(said.items())[1] == (
        "Questions answered", "2. The partner copied them in as questions from Databricks."
                              " Without an answer in words: 1.")


@pytest.mark.parametrize("sample", [strong, weak, looks_better, answers])
async def test_the_summary_gives_no_score_status_or_verdict(
    pool: Any, sample: Sample  # noqa: F811
) -> None:
    manifest = (await _manifest(pool, await sample(pool)))[0]
    pages = package.pages_of(manifest)
    assert pages is not None
    top = pages["read-first.html"].split("<h2>In short</h2>")[1].split("</section>")[0]
    for word in ("score", " of 100", "passed", "failed", "verified", "suspicious", "warning",
                 "misleading", "hides", "claims", *readable._STATUS.values()):
        assert word.lower() not in top.lower(), word
    # Every must-have that is open or taken off is named
    for item in manifest["items"]:
        if item["must_pass"] and item["status"] in ("open", "unclear", "claimed", "not_applicable"):
            assert item["title"].replace("'", "&#x27;") in top


async def test_what_was_removed_before_a_no_is_evidence_about_it_too(
    db_conn: psycopg.AsyncConnection,
) -> None:
    vid = await _ready(db_conn)
    await _add_file(db_conn, vid, "clip9", "demo", name="genie.mp4")
    await _observe(db_conn, vid, "connected.genie.links", "demo", "clip9", "contradicts")
    await record.remove_file(db_conn, vid, "clip9", owner=OWNER)
    await record.set_fact(db_conn, vid, "uses_genie", False, "x" * 400, owner=OWNER)
    rows = _said((await _manifest(db_conn, vid))[0])
    said = rows[OFF]
    assert ("Links in Genie answers still work. No to: Does the product show answers from Genie?"
            f" The partner's reason: <{'x' * 160}…>. Evidence: ") in said
    assert "Demo: <genie.mp4> (not in this package), which spoke against it in check 1" in said
    assert "x" * 400 in rows[OTHERS]  # the whole reason is on the fold


def _with(**given: Any) -> dict[str, str]:
    from test_validation_readable_450 import MANIFEST
    manifest = {**MANIFEST, **given}
    return _said({**manifest, "pages": readable.listed(manifest, package._terms(manifest))})


def test_a_long_list_is_folded_after_the_first_ones() -> None:
    from test_validation_readable_450 import _item
    many = _with(items=[_item(f"i{n}", "open") for n in range(9)], claims=[])
    assert many[TOGETHER].splitlines()[1].startswith("[and 5 more: Title of i4 Must have / ")
    assert "more" not in _with(items=[_item(f"i{n}", "open") for n in range(5)], claims=[])[
        TOGETHER]


def test_what_a_no_took_off_is_not_also_named_for_having_only_a_document() -> None:
    from test_validation_readable_450 import MANIFEST, _item
    terms = readable.Terms(proof={"i": (("demo", "document"),)})
    for status, rows in (("verified", 1), ("not_applicable", 0)):
        item = _item("i", status, {"source": "document", "observation": "supports",
                                   "file_id": "f2"})
        said = str(readable._Digest({**MANIFEST, "items": [item]}, terms).on_paper())
        assert said.count("Title of i") == rows


def test_a_withdrawn_file_is_told_of_once() -> None:
    from test_validation_readable_450 import MANIFEST
    (gone,) = MANIFEST["withdrawn_files"]
    assert "<old.png>, which the partner withdrew, spoke against Title of i.seen" in _with()[
        BEFORE]
    earlier = {**MANIFEST["earlier_contradictions"][0], "name": "old.png", "sha256": gone["sha256"],
               "items": [{"id": "i.seen", "title": "T", "must_pass": True, "moments": []}]}
    said = _with(earlier_contradictions=[earlier])[BEFORE]
    assert said.count("old.png") == 1


async def test_a_package_approved_before_the_summary_keeps_its_approval_and_pages(
    pool: AsyncConnectionPool, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
) -> None:
    vid, volumes = await _ready(pool), Volumes()
    await record.set_fact(pool, vid, "uses_genie", True, None, owner=OWNER)  # its cell stays (#510)
    with monkeypatch.context() as before:
        before.setattr(readable, "LAYOUT", 1)
        approved, _ = await _manifest(pool, vid)
        package_id = await _approve(pool, vid)
    assert [(f["id"], f["reason"]) for f in approved["facts"]] == [("uses_genie", None)]
    assert (await _manifest(pool, vid))[0]["pages"]["layout"] == readable.LAYOUT
    assert await _stands(pool, vid)
    await volumes.send(pool, vid)
    sent_manifest = await record.get_manifest(pool, package_id, owner=OWNER)
    assert sent_manifest == approved and package.pages_of(sent_manifest) is not None
    with zipfile.ZipFile(io.BytesIO(volumes.writes[0][1])) as sent:
        assert json.loads(sent.read("manifest.json")) == approved
        assert "In short" not in sent.read("read-first.html").decode()
    # Nor does it say what is on a page that this version cannot make again
    now = (await _manifest(pool, vid))[0]
    assert package.summary_of(now) is not None
    assert package.summary_of({**now, "score": 1}) is None
    # Its first page has no summary, so the approval page does not say that it has
    assert package.summary_of(approved) is None and package.pages_of(approved) is not None


@pytest.mark.chrome
async def test_the_first_screen_of_a_laptop_has_what_matters_in_real_chrome(
    pool: AsyncConnectionPool,  # noqa: F811
) -> None:
    """The reader's own flow: a file from the zip, with no app and no script. Only the names of the
    Nos that nothing is known about may go on below the first screen."""
    from playwright.async_api import async_playwright

    vids = [await strong(pool), await weak(pool), await looks_better(pool)]
    samples = [(await _manifest(pool, vid))[0] for vid in vids]
    samples.append((await _manifest(pool, await answers(pool, vids[0])))[0])
    tops = set()
    async with async_playwright() as p:
        browser = await p.chromium.launch(
            executable_path="/usr/bin/google-chrome", args=["--no-sandbox"])
        try:
            page = await browser.new_page(
                viewport={"width": 1366, "height": 768}, java_script_enabled=False)
            for manifest in samples:
                pages = package.pages_of(manifest)
                assert pages is not None
                await page.set_content(pages["read-first.html"])
                rows = await page.locator(".row").all()
                last = await rows[-1].bounding_box()
                assert await page.get_by_text("nothing was compared again").count() == (
                    manifest["cycle_number"] - 1)
                assert last is not None and last["y"] + 40 < 768, manifest["product_name"]
                tops.add("".join([await row.inner_text() for row in rows[:-1]]))
                # A fold works without a script, and is open on paper
                inside = page.locator(".row details li").first
                assert not await inside.is_visible()
                await page.emulate_media(media="print")
                assert await inside.is_visible()
                await page.emulate_media(media="screen")
                await page.locator(".row summary").first.click()
                assert await inside.is_visible()
        finally:
            await browser.close()
    assert len(tops) == 4  # each can be told from the others


def test_a_must_have_that_only_databricks_checks_is_not_called_proven() -> None:
    """No checklist has one yet. The sentence about all the others would not be true for it."""
    from test_validation_readable_450 import _item
    said = _with(items=[_item("i.db", "databricks"), _item("i.ok", "verified")], claims=[])[
        TOGETHER]
    assert said.startswith("The app cannot check these, only Databricks can: Title of i.db\nEvery"
                           " other item has each")


def test_a_checklist_is_changed_only_under_a_new_version() -> None:
    """The page says that a checklist is a draft, and that comes from its file. To approve one, or
    to change anything else in it, add the next version and pin it here. In place, it would end the
    approvals of packages made with it."""
    pinned = {
        "built_on@1": ("draft", "0588c932515296e7"),
        "connected_isv@1": ("draft", "6aae7feb0346101b"),
        "delta_sharing@1": ("draft", "9b50e467e224847c"), "mcpm@1": ("draft", "0b6768892ff962c7"),
        "mcpm@2": ("draft", "9967f7ce974778c3"),
    }
    refs = {p.stem.replace(".v", "@") for p in CHECKLIST_DIR.glob("*.json")}
    found = {ref: load_ref(ref) for ref in refs}
    assert {ref: (one.status, sha256[:16]) for ref, (one, sha256) in found.items()} == pinned
