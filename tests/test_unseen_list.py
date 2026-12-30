"""One yes to what the app did not see in the demo (#567): what is on the list, what a press stores,
and that every partner type gets to 60 with it. The real routes and the real runner, on real
Postgres, with the made-up readers of ``World``."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import AsyncIterator, Collection
from datetime import UTC, datetime
from typing import Any

import pytest

from codaf.auth.middleware import issue_csrf_token
from codaf.validation import record
from codaf.validation.checklist import current_version, load_checklist
from codaf.validation.gateway import PermanentFailure
from codaf.validation.package import build_manifest, summary_of
from codaf.validation.unseen_words import HEADINGS, PLAIN_WORDS
from test_validation_file_routes_w7 import (  # noqa: F401 - files_api is a fixture
    OUTBOX,
    PRIVATE,
    ROOT,
    FilesApi,
    _app,
    files_api,
)
from test_validation_file_routes_w7 import Owner as Browser
from test_validation_handlers_w9 import OWNER, Case, case, rig  # noqa: F401 - fixtures
from test_validation_order_w9 import World

TRACKS = ("connected_isv", "built_on", "delta_sharing", "mcpm")
# What a product of this type usually does. All other questions are answered with a no
DOES = {
    "connected_isv": {"uses_sql", "uses_api", "has_users", "runs_unattended", "touches_data",
                      "writes_data", "has_connector_list"},
    "built_on": {"uses_genie", "is_agent"},
    "delta_sharing": {"embeds_sharing"},
    "mcpm": set[str](),
}
SHARE_DEMO = "delta_sharing.demo"
GRANT, SETUP, CLEANUP = (
    "delta_sharing.grant", "delta_sharing.guided_setup", "delta_sharing.cleanup")
CHANGED = (409, "draft_changed")


class Partner:
    """A partner in the browser. The demo shows ``shows``, the diagram is one, and nobody has code,
    logs or documents."""

    def __init__(self, world: World, browser: Browser) -> None:
        self.world, self.browser, self.shows = world, browser, set[str]()
        self.against: dict[str, str] = {}  # item -> the source that speaks against it
        world.says = self.says

    def says(self, item: str, read: str) -> str:
        source = "log" if read.startswith("log ") else "diagram" if read == "a diagram" else "demo"
        if self.against.get(item) == source:
            return "contradicts"
        seen = item in self.shows if source == "demo" else (
            source == "diagram" and item.endswith(".diagram"))
        return "supports" if seen else "not_found"

    async def view(self) -> Any:
        return await self.browser.ok("GET", "")

    async def upload(self, kind: str, what: str) -> None:
        name = "a.mp4" if kind == "demo" else "a.png"
        assert (await self.browser.upload(kind, name, what.encode())).status_code == 201
        file = (await self.world.case.now()).files[-1]
        self.world.names[file["volume_path"]] = what

    async def confirm_moments(self) -> None:
        ids = [p["point_id"] for p in (await self.view())["points"] if p["state"] == "proposed"]
        await self.browser.ok("PUT", "/points", {"state": "confirmed", "point_ids": ids})

    async def answer(self, does: Collection[str]) -> None:
        for fact in (await self.view())["facts"]:
            yes = fact["fact_id"] in does
            await self.browser.ok("PUT", f"/facts/{fact['fact_id']}", {
                "value": yes, "reason": None if yes else "It does not"})

    async def three_things(self, track: str, *, does: Collection[str] | None = None) -> Any:
        """The description, the type with its questions, the demo and the diagram, all looked at."""
        await self.browser.ok("PUT", "/expectations", {"text": "It works with Databricks"})
        await self.browser.ok("PUT", "/track", {"track": track})
        await self.answer(DOES[track] if does is None else does)
        await self.upload("demo", "a demo")
        await self.upload("diagram", "a diagram")
        await self.world.settle()
        await self.confirm_moments()
        await self.world.settle()
        return await self.view()

    async def press(self, *left_out: str) -> Any:
        """Yes to every line on the screen but these."""
        view = await self.view()
        return await self.browser.ok("POST", "/claims", {
            "listed": [i for i in _ids(view) if i not in left_out], "left_out": left_out,
            "digest": view["unseen_digest"]})


@pytest.fixture
async def partner(
    case: Case, files_api: FilesApi, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> AsyncIterator[Partner]:
    world = World(case, monkeypatch, lambda *_: "not_found")
    app = _app(case.db, CODAF_OWNER_USER=OWNER)
    browser = Browser(app, case.db, files_api)
    browser.client.headers.update({
        "X-Forwarded-User": OWNER,
        "X-CoDAF-CSRF": issue_csrf_token(app.state.settings.csrf_secret, OWNER)})
    saved = await browser.client.put(f"{ROOT}/settings", json={
        "private_volume": PRIVATE, "outbox_volume": OUTBOX, "warehouse_id": None})
    assert saved.is_success, saved.text
    new = await browser.client.post(ROOT, json={"partner_name": "Acme", "product_name": "Sync"})
    browser.vid = case.vid = new.json()["validation_id"]
    yield Partner(world, browser)
    await browser.client.aclose()


def _ids(view: Any) -> list[str]:
    return [line["item_id"] for line in view["unseen"]]


def _out(view: Any) -> set[str]:
    return {line["item_id"] for line in view["unseen"] if line["left_out"]}


def _item(view: Any, item_id: str) -> Any:
    return next(i for i in view["items"] if i["item_id"] == item_id)


# --- To 60 --------------------------------------------------------------------------------------


@pytest.mark.parametrize(("track", "shows", "lines", "score"), [
    ("connected_isv", {"connected.demo", "connected.oauth.u2m", "connected.guided_setup"}, 15, 62),
    ("built_on", {"built_on.demo", "built_on.core_platform", "built_on.auth.users"}, 15, 62),
    ("delta_sharing", {"delta_sharing.demo"}, 7, 62),
    ("mcpm", {"mcpm.demo"}, 12, 60),
])
async def test_reaches_60_through_the_real_routes(
    partner: Partner, track: str, shows: set[str], lines: int, score: int
) -> None:
    """The partner answers the questions of the type, gives a demo and a diagram, says yes to the
    list once, and gives no code, logs or documents.

    What the demo has to show for it, next to a diagram that is accepted as one. The least there is
    for a product with the answers in ``DOES``; the more must-haves apply, the more it has to show:

    * Connected: the product at work with Databricks from start to finish, a person who signs in
      with OAuth, and the guided setup. That is 3 must-haves; with yes to more questions it is more.
    * Built On: the product at work from start to finish, that Databricks is its core, and an end
      user who signs in. That is 3 must-haves.
    * OpenSharing: the product at work with Databricks from start to finish.
    * MCP: the server at work with Databricks from start to finish. Exactly 60, so nothing on the
      list may be left out.
    """
    partner.shows = shows
    before = await partner.three_things(track)
    assert (before["next_step"]["code"], before["can_send"]) == ("review_package", True)
    assert before["score_by_word"] == 0 and before["score"] < 60
    assert len(before["unseen"]) == lines and _out(before) == set()
    # What only the partner can confirm is there too
    alone = {i["item_id"] for i in before["items"] if i["who"] == "partner_confirms"}
    assert alone and alone <= set(_ids(before))
    after = await partner.press()
    assert (after["score"], after["unseen"]) == (score, []) and score >= 60
    assert after["score_shown"] == before["score_shown"] < 60
    assert {_item(after, i)["status"] for i in _ids(before)} == {"claimed"}
    package = await partner.browser.ok("GET", "/package")
    await partner.browser.ok(
        "POST", "/package/approve", {"manifest_sha256": package["manifest_sha256"]})


async def test_a_question_without_an_answer_keeps_its_items_off_the_list(partner: Partner) -> None:
    """They may not apply, so nobody is asked to say yes to them. The score has them all the same:
    a Connected partner who answers none of the questions does not get to 60 this way."""
    partner.shows = {"connected.demo", "connected.guided_setup"}
    await partner.browser.ok("PUT", "/expectations", {"text": "It works with Databricks"})
    await partner.browser.ok("PUT", "/track", {"track": "connected_isv"})
    await partner.upload("demo", "a demo")
    await partner.upload("diagram", "a diagram")
    await partner.world.settle()
    await partner.confirm_moments()
    await partner.world.settle()
    view = await partner.view()
    assert view["unseen"] and all(not _item(view, i)["applies_when"] for i in _ids(view))
    assert (await partner.press())["score"] == 11


# --- One press ----------------------------------------------------------------------------------


async def test_one_press_is_one_claim_each_with_date(partner: Partner) -> None:
    before = await partner.three_things("delta_sharing")
    after = await partner.press(GRANT)
    day = f"{datetime.now(UTC):%Y-%m-%d}"
    for line in before["unseen"]:
        said = [e for e in _item(after, line["item_id"])["evidence"] if e["source"] == "partner"]
        assert [e["words"] for e in said] == ([] if line["item_id"] == GRANT else [
            f'Confirmed in the list after the demo, {day}: "{line["words"]}"'])
    # Databricks reads whose word it is
    now = await partner.world.case.now()
    manifest, _ = build_manifest(now)
    assert {c["item_id"] for c in manifest["claims"]} == {*_ids(before)} - {GRANT}
    told = [text for title in summary_of(manifest) or [] for line in title["lines"]
            for parts in line["under"]
            if "in the list after" in (text := "".join(p["text"] for p in parts))]
    assert len(told) == len(manifest["claims"])
    assert not [text for text in told if '".. ' in text]
    # The same press again is about another list
    assert await partner.browser.refused("POST", "/claims", json={
        "listed": _ids(before), "left_out": [], "digest": before["unseen_digest"]}) == CHANGED


async def test_it_is_stored_all_or_not_at_all(
    partner: Partner, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = await partner.three_things("delta_sharing")
    add, calls = record.add_observation, []

    async def breaks(*args: Any, **given: Any) -> bool:
        calls.append(given["item_id"])
        if len(calls) == 3:
            raise record.RecordError("busy")
        return await add(*args, **given)

    monkeypatch.setattr(record, "add_observation", breaks)
    assert await partner.browser.refused("POST", "/claims", json={
        "listed": _ids(before), "left_out": [], "digest": before["unseen_digest"]}) == (409, "busy")
    assert await partner.view() == before


async def test_an_old_list_stores_nothing(partner: Partner) -> None:
    view = await partner.three_things("delta_sharing")
    first, *rest = _ids(view)
    for listed, left_out in (
        (rest, []),  # a line is new
        ([first, *rest, SHARE_DEMO + ".old"], []),  # a line is gone
        ([first, *rest], [first]),  # both
        ([], []),
    ):
        assert await partner.browser.refused("POST", "/claims", json={
            "listed": listed, "left_out": left_out, "digest": view["unseen_digest"]}) == CHANGED
    whole = {"listed": [first, *rest], "left_out": []}
    for bad in ({**whole, "listed": ["\x00"], "digest": "0"}, whole):
        assert await partner.browser.refused("POST", "/claims", json=bad) == (
            422, "invalid_request")
    assert await partner.view() == view
    # A clip that shows one of them came meanwhile, in another tab
    partner.shows = {GRANT}
    await partner.upload("demo", "a second demo")
    assert await partner.browser.refused("POST", "/claims", json={
        "listed": _ids(view), "left_out": [], "digest": view["unseen_digest"]}) == CHANGED
    await partner.world.settle()
    await partner.confirm_moments()
    await partner.world.settle()
    assert await partner.browser.refused("POST", "/claims", json={
        "listed": _ids(view), "left_out": [], "digest": view["unseen_digest"]}) == CHANGED
    assert set(_ids(await partner.view())) == {*_ids(view)} - {GRANT}


async def test_words_that_changed_while_the_page_was_open_store_nothing(
    partner: Partner, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The items are the same, but the partner said yes to another sentence."""
    seen = await partner.three_things("delta_sharing")
    words = {**PLAIN_WORDS, "Read-only access for the recipient": "Another sentence"}
    monkeypatch.setattr(record, "PLAIN_WORDS", words)
    now = await partner.view()
    assert _ids(now) == _ids(seen) and now["unseen_digest"] != seen["unseen_digest"]
    assert await partner.browser.refused("POST", "/claims", json={
        "listed": _ids(seen), "left_out": [], "digest": seen["unseen_digest"]}) == CHANGED
    assert await partner.view() == now
    assert (await partner.press())["unseen"] == []


# --- What was left out ---------------------------------------------------------------------------


async def test_what_was_left_out_stays_open(partner: Partner) -> None:
    """It says neither yes nor no, holds nothing up, and is asked once."""
    before = await partner.three_things("delta_sharing")
    after = await partner.press(GRANT, SETUP)
    assert set(_ids(after)) == _out(after) == {GRANT, SETUP}
    for item in (GRANT, SETUP):
        assert _item(after, item) == _item(before, item)
    assert after["can_send"] and after["next_step"]["code"] == "review_package"
    manifest, _ = build_manifest(await partner.world.case.now())
    assert "Left out" not in str(manifest)
    # They change their mind about one of the two
    after = await partner.press(SETUP)
    assert (_ids(after), _out(after)) == ([SETUP], {SETUP})
    assert _item(after, GRANT)["status"] == "claimed"
    # Or say yes to the item itself
    await partner.browser.ok("POST", f"/items/{SETUP}/claim", {"words": "We do"})
    assert (await partner.view())["unseen"] == []
    # Taking that back is a newer word than leaving it out was, so it is a question again
    now = await partner.world.case.now()
    await record.add_observation(
        partner.world.case.db, cycle_id=now.cycle["cycle_id"], work_id="w", item_id=SETUP,
        source="partner", subject="partner", observation="not_found", evidence={"words": "No"})
    view = await partner.view()
    assert (_ids(view), _out(view)) == ([SETUP], set())


async def test_a_new_demo_asks_again_only_about_what_it_does_not_show(partner: Partner) -> None:
    await partner.three_things("delta_sharing")
    await partner.press(GRANT, SETUP)

    async def another(what: str) -> Any:
        await partner.upload("demo", what)
        await partner.world.settle()
        if any(p["state"] == "proposed" for p in (await partner.view())["points"]):
            await partner.confirm_moments()
        await partner.world.settle()
        return await partner.view()

    partner.shows = {GRANT}
    view = await another("a second demo")
    assert (_ids(view), _out(view)) == ([SETUP], set())
    view = await partner.press(SETUP)
    assert _out(view) == {SETUP}
    # One clip fewer shows nothing new, and the same bytes are the same demo
    file = next(f for f in view["files"] if f["kind"] == "demo")
    await partner.browser.ok("DELETE", f"/files/{file['file_id']}")
    assert SETUP in _out(await partner.view())
    assert SETUP in _out(await another("a demo"))


async def test_a_new_check_takes_it_along(partner: Partner) -> None:
    """As it does with the yes to the others. "Check everything again" asks again."""
    await partner.three_things("delta_sharing")
    await partner.press(GRANT)
    await partner.browser.ok("POST", "/cycles")
    await partner.world.settle()
    view = await partner.view()
    assert (_ids(view), _out(view)) == ([GRANT], {GRANT})
    await partner.browser.ok("POST", "/cycles?everything=true")
    await partner.world.settle()
    view = await partner.view()
    assert (_ids(view), _out(view)) == ([GRANT], set())


# --- What is on it -------------------------------------------------------------------------------


@pytest.mark.parametrize("source", ["demo", "log"])
async def test_nothing_against_an_item_is_on_the_list(partner: Partner, source: str) -> None:
    partner.against = {GRANT: source}
    view = await partner.three_things("delta_sharing")
    assert _item(view, GRANT)["status"] == "failed" and GRANT not in _ids(view)
    assert view["unseen"] and _item(await partner.press(), GRANT)["status"] == "failed"
    # Nor can it be put there
    assert await partner.browser.refused("POST", "/claims", json={
        "listed": [GRANT], "left_out": [], "digest": view["unseen_digest"]}) == CHANGED


async def test_what_is_half_there_is_on_it_until_the_partner_says_yes(partner: Partner) -> None:
    """A document has to show this one, and a demo that does is not enough."""
    tools = "mcpm.tools_list"
    await partner.three_things("mcpm")
    now = await partner.world.case.now()
    demo = next(f["file_id"] for f in now.files if f["kind"] == "demo")
    await record.add_observation(
        partner.world.case.db, cycle_id=now.cycle["cycle_id"], work_id="w", item_id=tools,
        source="demo", subject=demo, observation="supports", evidence={})
    view = await partner.view()
    assert _item(view, tools)["status"] == "shown" and tools in _ids(view)
    view = await partner.press()
    assert (_item(view, tools)["status"], view["unseen"]) == ("shown", [])


async def test_it_is_empty_until_the_demo_was_compared(partner: Partner) -> None:
    browser, world = partner.browser, partner.world

    async def empty() -> None:
        assert (await partner.view())["unseen"] == []

    async def said() -> str:
        """Why the list is empty, though nothing is read: the step and ``not_compared`` say it."""
        view = await partner.view()
        assert any(n["file_id"] for n in view["not_compared"]) and view["can_send"]
        text: str = view["next_step"]["text"]
        return text

    await empty()
    await browser.ok("PUT", "/expectations", {"text": "It shares"})
    await browser.ok("PUT", "/track", {"track": "delta_sharing"})
    await partner.answer(DOES["delta_sharing"])
    await empty()
    await partner.upload("diagram", "a diagram")
    await world.settle()
    await empty()  # no demo
    await partner.upload("demo", "a demo")
    await empty()  # not checked
    during: list[Any] = []

    async def look(item: str, read: str) -> None:
        during.append((await partner.view())["unseen"])

    world.during = look
    await world.settle()  # it is compared as soon as it was read (#567)
    world.during = None
    assert during and not any(during)
    listed = (await partner.view())["unseen"]
    assert listed
    await partner.confirm_moments()
    assert (await partner.view())["unseen"] == listed  # a yes to a moment asks for nothing
    # A paused look goes on by itself, and may see it
    await world.case.sql("UPDATE codaf.validation_work SET state = 'waiting', waiting_for = 'time',"
                         " error_code = 'http_503', due_at = NOW() + INTERVAL '5 minutes'"
                         " WHERE kind = 'match_evidence'")
    await world.case.sql("DELETE FROM codaf.validation_observations WHERE source = 'demo'"
                         " AND item_id = %s", GRANT)
    await empty()
    assert "not compared yet. The app tries again by itself" in await said()
    # The same if that look was never made: then the partner can ask for it
    await world.case.sql("UPDATE codaf.validation_work SET state = 'cancelled', waiting_for = NULL,"
                         " due_at = NULL WHERE kind = 'match_evidence'")
    await empty()
    assert "was not compared. You can check again, or go on" in await said()
    # Another file
    await world.case.sql("UPDATE codaf.validation_work SET state = 'failed', waiting_for = NULL,"
                         " due_at = NULL WHERE kind = 'match_evidence'")
    assert GRANT in _ids(await partner.view())  # one look that failed does not hide the others
    await partner.upload("demo", "a second demo")
    await empty()


async def test_no_list_when_nobody_looked_or_the_package_went_out(
    partner: Partner, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fails(item: str, read: str) -> str:
        if read.startswith("a demo"):
            raise PermanentFailure("http_400")
        return partner.says(item, read)

    partner.world.says = fails
    view = await partner.three_things("delta_sharing")
    assert (view["unseen"], view["can_send"]) == ([], True)
    assert any(n["file_id"] for n in view["not_compared"])  # what the page says in its place
    partner.world.says = partner.says
    await partner.browser.ok("POST", "/check")
    await partner.world.settle()
    assert (await partner.view())["unseen"]
    now = await partner.world.case.now()
    assert await record.mark_sent(partner.world.case.db, now.cycle["cycle_id"], owner=OWNER)
    assert (await partner.view())["unseen"] == []


# --- The words and the order ----------------------------------------------------------------------


def test_every_line_has_words_a_yes_fits_and_a_heading() -> None:
    items = [i for t in TRACKS for i in load_checklist(t, current_version(t))[0].items
             if i.who != "databricks"]
    by_id = {"built_on.genie.branding"}
    assert set(PLAIN_WORDS) == {i.title for i in items} | by_id, "a title changed: see its words"
    assert set(HEADINGS) == {i.id for i in items}
    for item in items:
        words = record.plain_words(item)
        assert len(words) <= 225, item.id  # about four lines on a phone
        assert not re.search(r"  |[-(] |\.$", words), item.id
    # A line names each part of its question. If one changed, look at its words, then at this
    asked = json.dumps(sorted((i.id, i.question) for i in items))
    assert hashlib.sha256(asked.encode()).hexdigest()[:16] == "5d8d1f3e91701ff0"


def test_one_title_can_stand_for_two_questions() -> None:
    connected, built_on = (
        record.plain_words(next(i for i in load_checklist(t, current_version(t))[0].items
                                if i.id.endswith(".genie.branding")))
        for t in ("connected_isv", "built_on"))
    assert "Powered by Genie" in connected and "Powered by Genie" not in built_on


def test_the_order_is_by_heading_and_must_haves_first() -> None:
    items = list(load_checklist("connected_isv", 1)[0].items)
    by_id = {i.id: i for i in items}
    few = [by_id[f"connected.{i}"] for i in (
        "telemetry.set_by_product", "uc.acceptable_use", "docs", "guided_setup")]
    assert record.headings(few) == {}
    assert [i.id.partition(".")[2] for i in record._in_order(few)] == [
        "docs", "guided_setup", "telemetry.set_by_product", "uc.acceptable_use"]
    more = [by_id[f"connected.{i}"] for i in (
        "demo", "telemetry.set_by_product", "telemetry.sql", "telemetry.api",
        "telemetry.format", "oauth.token_care", "docs")]
    of, order = record.headings(more), record._in_order(more)
    assert [i.id.partition(".")[2] for i in order] == [
        "telemetry.sql", "telemetry.api", "telemetry.format", "telemetry.set_by_product",
        "demo", "docs", "oauth.token_care"]
    assert list(dict.fromkeys(of[i.id] for i in order)) == [
        "How Databricks knows your product", "Recording, diagram and documents",
        "How it signs in and connects"]
