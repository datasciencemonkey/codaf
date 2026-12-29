"""The routes of the interview (#568): "Fill it in myself" with no talk and no model, one press that
stores all or nothing and wakes the runner once, and refusals that a partner understands."""

from __future__ import annotations

import inspect
import json
import re
import time
from typing import Any

import psycopg
import pytest

from codaf.api import validation_interview, validations
from codaf.validation import compared, package, record
from codaf.validation import interview_store as store
from codaf.validation.checklist import current_version, load_checklist
from codaf.validation.interview_words import LIST_WORDS
from codaf.validation.log_checks import USER_AGENT_HELP
from test_unseen_list import DOES, TRACKS
from test_validation_api_w6 import (  # noqa: F401 - empty_volumes is a fixture
    NOT_FOUND,
    OTHER,
    OWNER,
    ROOT,
    _app,
    _client,
    _ok,
    _open_page,
    _refused,
    _upload,
    empty_volumes,
)
from test_validation_package_w7 import SECRETS, _approve, _looked_at, _names, _ready, pool  # noqa: F401
from test_validation_record_w2 import OWNER as PARTNER

Conn = psycopg.AsyncConnection
TOKEN = SECRETS["databricks_pat"]
CARD, PRESS = "/{}/interview", "/{}/interview/confirm"
TABLES = ("validations", "validation_cycles", "validation_facts", "validation_work",
          "validation_wordings", "validation_interviews")


class Runner:
    def __init__(self, dsn: str) -> None:
        self.dsn, self.found = dsn, list[int]()

    def kick(self, reason: str) -> None:
        with psycopg.connect(self.dsn) as other:  # sees only what is committed
            row = other.execute("SELECT COUNT(*) FROM codaf.validations"
                                " WHERE expectations IS NOT NULL").fetchone()
            self.found.append(row[0] if row else 0)


class Page:
    """The partner's page: the signed-in owner, and all that the app tells or wakes."""

    def __init__(self, client: Any, runner: Runner, told: list[str], asked: list[Any]) -> None:
        self.client, self.runner, self.told, self.asked = client, runner, told, asked
        self.vid = ""

    async def card(self) -> Any:
        return await _ok(self.client, "GET", CARD.format(self.vid))

    async def save(self, **changed: Any) -> Any:
        digest = changed.pop("digest", None) or (await self.card())["digest"]
        return await _ok(self.client, "PUT", CARD.format(self.vid), {"digest": digest, **changed})

    async def press(self, **given: Any) -> Any:
        given = {"digest": (await self.card())["digest"], **given}
        return await _ok(self.client, "POST", PRESS.format(self.vid), given)

    async def refused(self, method: str, body: Any, at: str = CARD) -> tuple[int, str]:
        return (await _refused(self.client, method, at.format(self.vid), body))[:2]

    async def filled(self, track: str = "connected_isv", **more: Any) -> Any:
        """As "Fill it in myself" does: the type first, then a choice for each line that it has."""
        card = await self.save(track=track)
        return await self.save(digest=card["digest"], **{
            "description": "It copies tables.", "user_agent": "Acme_Sync/1.2", "choices": {
                f: "yes" if f in DOES[track] else "no" for f in _facts(card)}, **more})


@pytest.fixture
async def page(db_conn: Conn, pg_dsn: str, monkeypatch: pytest.MonkeyPatch) -> Any:
    app, told, asked = _app(db_conn), list[str](), list[Any]()
    app.state.validation_runner = runner = Runner(pg_dsn)

    async def judge(before: str, after: str, **_access: str) -> Any:
        asked.append((before, after))
        return "small"

    monkeypatch.setattr(validations.signals, "changed", told.append)
    monkeypatch.setattr(validations.rewording, "judge", judge)
    async with _client(app) as client:
        it = Page(client, runner, told, asked)
        new = await _ok(client, "POST", "", {"partner_name": "Acme", "product_name": "Sync"}, 201)
        it.vid = new["validation_id"]
        yield it


def _facts(card: Any) -> list[str]:
    return [f for part in ("does", "does_not", "not_clear") for line in card[part]
            for f in line["fact_ids"]]


def _line(card: Any, part: str, fact: str) -> Any:
    return next(line for line in card[part] if fact in line["fact_ids"])


async def _dump(db: Any, *tables: str) -> str:
    return repr([await (await db.execute(
        f"SELECT * FROM codaf.{table} ORDER BY 1, 2")).fetchall()  # noqa: S608
        for table in tables or TABLES])


# --- With no talk and no model ------------------------------------------------------------------


@pytest.mark.parametrize("track", TRACKS)
async def test_fill_it_in_myself_from_a_new_validation_to_what_is_stored(
    page: Page, db_conn: Conn, track: str
) -> None:
    card = await page.card()
    assert (card["state"], card["missing"], _facts(card)) == ("none", ["description", "track"], [])
    assert (card["partner_name"], card["product_name"], card["confirmed_at"]) == (
        "Acme", "Sync", None)
    ids = {f.id for f in load_checklist(track, current_version(track))[0].facts}
    card = await page.filled(track, product_name="Sync 2")
    # The page has a line for each question, and none is open any more
    assert set(_facts(card)) == ids and not card["not_clear"] and not card["missing"]
    assert {f for line in card["does"] for f in line["fact_ids"]} == DOES[track]
    assert (card["state"], card["user_agent"], card["track"]) == ("ready", "Acme_Sync", track)
    assert set(card["changes"]) == {
        "product_name", "description", "track", "user_agent", *ids}
    assert page.runner.found == [] and page.told == [page.vid] * 2

    view = await page.press()
    assert (view["product_name"], view["expectations"], view["track"]) == (
        "Sync 2", "It copies tables.", track)
    assert {f["fact_id"]: f["value"] for f in view["facts"]} == {f: f in DOES[track] for f in ids}
    assert (page.runner.found, page.asked) == ([1], [])
    after = await page.card()
    assert (after["state"], after["changes"]) == ("confirmed", []) and after["confirmed_at"]

    # The reply was lost, so they press again: a success, and nothing changes
    before, told = await _dump(db_conn), len(page.told)
    again = await page.press(digest=card["digest"])
    assert again == view and await _dump(db_conn) == before
    assert len(page.told) == told


async def test_a_choice_on_the_card_comes_back_in_the_list(page: Page) -> None:
    await page.save(track="connected_isv", description="It runs SQL and shows answers from Genie")
    card = await page.card()
    assert _line(card, "not_clear", "uses_genie")["source"] is None
    card = await page.save(choices={"uses_genie": "no", "is_bi": "yes", "is_catalog": "unclear"})
    both = _line(card, "does_not", "uses_genie")
    assert both["fact_ids"] == ["uses_genie", "uses_genie_one"]
    assert both["words"] == "Show answers from Genie, or use Genie One"
    assert (both["source"], both["quote"]) == ("card", None)
    assert _line(card, "does", "is_bi")["source"] == "card"
    assert _line(card, "not_clear", "is_catalog")
    # A yes to a line with two is one to the first. The other is a line of its own then
    card = await page.save(choices={"uses_genie": "yes"})
    assert _line(card, "does", "uses_genie")["fact_ids"] == ["uses_genie"]
    assert _line(card, "does_not", "uses_genie_one")["fact_ids"] == ["uses_genie_one"]


async def test_a_no_that_the_demo_seems_to_speak_against_says_where(
    page: Page, db_conn: Conn
) -> None:
    await _upload(db_conn, page.vid, "demo1")
    await record.propose_points(db_conn, "demo1", [{"start_s": 134, "what": "Genie answers"}])
    line = _line(await page.filled(), "does_not", "uses_genie")
    assert (line["file_id"], line["at_s"], line["source"]) == ("demo1", 134, "card")


async def test_a_start_again_keeps_what_is_stored_and_drops_the_draft(
    page: Page, db_conn: Conn
) -> None:
    started = await _ok(page.client, "POST", CARD.format(page.vid))
    assert (started["state"], started["changes"]) == ("talking", [])
    await page.filled()
    await page.press()
    stored = await _dump(db_conn, *TABLES[:-1])
    await page.save(description="Something else", choices={"uses_genie": "yes"})
    kicks = len(page.runner.found)
    again = await _ok(page.client, "POST", CARD.format(page.vid))
    assert (again["state"], again["changes"], again["description"]) == (
        "talking", [], "It copies tables.")
    assert _line(again, "does_not", "uses_genie")["source"] == "stored"
    assert again["confirmed_at"]
    assert await _dump(db_conn, *TABLES[:-1]) == stored and len(page.runner.found) == kicks


# --- The press ----------------------------------------------------------------------------------


async def test_a_refused_confirm_stores_nothing_and_wakes_nobody(
    page: Page, db_conn: Conn
) -> None:
    taken = await record.create_validation(
        db_conn, partner_name="Acme", product_name="Taken", launched_by=OWNER)
    await record.confirm_track(db_conn, taken, "connected_isv", owner=OWNER)

    async def refused(code: str, digest: str | None = None) -> None:
        body = {"digest": digest or (await page.card())["digest"]}
        before, told = await _dump(db_conn), list(page.told)
        assert await page.refused("POST", body, PRESS) == (409, code)
        assert await _dump(db_conn) == before
        assert (page.runner.found, page.told) == ([], told)

    await refused("draft_incomplete")
    old = await page.save(track="connected_isv")
    await refused("draft_incomplete")
    await page.filled()
    # The card of another tab, for the press and for a save
    await refused("card_changed", old["digest"])
    before = await _dump(db_conn)
    assert await page.refused("PUT", {"digest": old["digest"], "description": "Old"}) == (
        409, "card_changed")
    assert await _dump(db_conn) == before
    # Found last, when the type is stored
    await page.save(product_name="Taken", description="New words")
    await refused("validation_exists")
    await page.save(product_name="Free")
    await page.press()
    assert page.runner.found == [1]


async def test_confirm_wakes_the_runner_once(page: Page, db_conn: Conn) -> None:
    """One piece of work, however often it is pressed. The wake of the first press can get lost
    with its reply, so the second press wakes too: many wakes are one look."""
    card = await page.filled()  # it names a User-Agent, so the logs are searched
    for n in range(1, 3):
        await page.press(digest=card["digest"])
        work = await (await db_conn.execute(
            "SELECT kind, state FROM codaf.validation_work")).fetchall()
        assert work == [("log_check", "ready")] and page.runner.found == [1] * n


async def test_after_a_send_the_card_opens_a_new_check_only_when_that_was_asked(
    page: Page, db_conn: Conn
) -> None:
    await page.filled()
    view = await page.press()
    cycle = view["cycle"]["cycle_id"]

    async def closed_is_refused() -> Any:
        """It can be read and changed, because that counts for nothing."""
        card = await page.save(choices={"uses_genie": "yes"})
        assert card["changes"] == ["uses_genie"]
        before, kicks = await _dump(db_conn), len(page.runner.found)
        assert await page.refused("POST", {"digest": card["digest"]}, PRESS) == (
            409, "no_open_cycle")
        assert await _dump(db_conn) == before and len(page.runner.found) == kicks
        return card

    await db_conn.execute("UPDATE codaf.validation_cycles SET closed_at = NOW()")
    await closed_is_refused()
    await db_conn.execute("UPDATE codaf.validation_cycles SET closed_at = NULL")
    assert await record.mark_sent(db_conn, cycle, owner=OWNER)
    card = await closed_is_refused()
    kicks = len(page.runner.found)
    for n in range(2):  # and again after a lost reply
        view = await page.press(digest=card["digest"], new_check=True)
        assert (view["cycle"]["number"], view["cycle"]["is_open"]) == (2, True)
        assert next(f for f in view["facts"] if f["fact_id"] == "uses_genie")["value"] is True
        assert len(page.runner.found) == kicks + n + 1


async def test_a_new_description_goes_to_the_judge_as_in_its_own_route(
    page: Page, db_conn: Conn
) -> None:
    await page.filled()
    view = await page.press()
    await _upload(db_conn, page.vid, "demo1")
    now = await record.get_validation(db_conn, page.vid, owner=OWNER)
    await record.add_observation(
        db_conn, cycle_id=view["cycle"]["cycle_id"], work_id="reader", item_id="connected.demo",
        source="demo", observation="supports", subject="demo1", evidence={
            "said": compared.said_with(now, "demo", "demo1"),
            "asked_with": compared.asked_with(now, "demo", "demo1")})
    page.told.clear()
    await page.save(choices={"is_bi": "yes"})
    await page.press()
    assert page.asked == []  # the same description
    await page.save(description="It copies the tables.")
    await page.press()
    assert page.asked == [("It copies tables.", "It copies the tables.")]
    # A save, a press, a save, a press, and the verdict; one wake for each press
    assert (len(page.told), len(page.runner.found)) == (5, 3)


# --- Refusals -----------------------------------------------------------------------------------


async def test_someone_elses_is_not_found(page: Page, db_conn: Conn) -> None:
    theirs = await record.create_validation(
        db_conn, partner_name="Acme", product_name="Theirs", launched_by=OTHER)
    digest = (await store.start(db_conn, theirs, owner=OTHER)).digest
    routes = {
        (method, route.path) for route in validation_interview.router.routes
        for method in route.methods}
    tried = [("GET", CARD, None), ("POST", CARD, None),
             ("PUT", CARD, {"digest": digest, "description": "Mine now"}),
             ("POST", PRESS, {"digest": digest, "new_check": True})]
    assert routes == {(m, ROOT + at.format("{validation_id}")) for m, at, _ in tried}
    before = await _dump(db_conn)
    for method, at, body in tried:
        for vid in (theirs, "missing", "a%00b", "x" * 129):
            assert await _refused(page.client, method, at.format(vid), body) == (
                404, "not_found", NOT_FOUND), (method, at, vid)
    assert await _dump(db_conn) == before and page.told == page.runner.found == []


async def test_a_hostile_or_huge_body_gets_a_clean_refusal_and_saves_nothing(
    page: Page, db_conn: Conn
) -> None:
    digest = (await page.save(track="connected_isv"))["digest"]
    before, told = await _dump(db_conn), list(page.told)
    invalid = (422, "invalid_request")
    huge = "key = 'a " * 100_000
    began = time.monotonic()
    for change, expected in (
        ({"product_name": " \n"}, (422, "product_name_empty")),
        ({"description": ""}, (422, "expectations_empty")),
        ({"partner_name": "x" * 81}, (422, "partner_name_too_long")),
        ({"description": huge}, (422, "expectations_too_long")),
        ({"product_name": huge}, (422, "product_name_too_long")),
        ({"user_agent": huge}, (422, "user_agent_not_partner_product")),
        ({"user_agent": "curl/8.0"}, (422, "generic_user_agent")),
        ({"user_agent": "a\x00b"}, (422, "user_agent_not_partner_product")),
        ({"description": "a\x00b"}, (422, "expectations_invalid")),
        ({"description": "a\ud800b"}, (422, "expectations_invalid")),
        ({"description": 7}, invalid),
        ({"track": "other"}, invalid),
        ({"choices": {"uses_genie": "maybe"}}, invalid),
        ({"choices": {"uses_genie": True}}, invalid),
        ({"choices": ["uses_genie"]}, invalid),
        ({"choices": {"nothing": "yes"}}, (404, "fact_not_found")),
        ({"choices": {f"f{n}\x00": "no" for n in range(30_000)}}, (404, "fact_not_found")),
        ({"state": "confirmed"}, invalid),
        ({"digest": None}, invalid),
        ({"digest": "x" * 65}, invalid),
        ({"digest": "\x00é", "description": "Other words"}, (409, "card_changed")),
    ):
        assert await page.refused("PUT", {"digest": digest, **change}) == expected, str(change)[:80]
    for body, expected in (
        ({}, invalid), ([], invalid), ({"digest": digest, "new_check": "maybe"}, invalid),
        ({"digest": digest, "listed": []}, invalid), ({"digest": "\x00"}, (409, "card_changed")),
    ):
        assert await page.refused("POST", body, PRESS) == expected, body
    assert time.monotonic() - began < 10
    # What no page sends, and what is over 1 MiB: the same answer as elsewhere
    for content in (b"{", b"[" * 100_000, b"\xff", b" " * (2**20 + 1)):
        ours, elsewhere = [await page.client.put(
            f"{ROOT}/{page.vid}{at}", content=content, headers={"Content-Type": "application/json"},
        ) for at in ("/interview", "/expectations")]
        assert (ours.status_code, ours.text) == (elsewhere.status_code, elsewhere.text)
        assert ours.status_code in (400, 413, 422)
    assert await _dump(db_conn) == before and (page.told, page.runner.found) == (told, [])
    # An empty User-Agent and a field that is null stay as they are
    card = await page.save(user_agent="", product_name=None)
    assert (card["user_agent"], card["product_name"]) == (None, "Sync")


async def test_the_same_save_twice_is_the_same_card(page: Page, db_conn: Conn) -> None:
    """A double click, or a reply that was lost."""
    digest = (await page.save(track="connected_isv"))["digest"]
    change = {"description": "It copies tables.", "product_name": "Sync 2",
              "choices": {"uses_genie": "no", "writes_data": "yes", "touches_data": "no"}}
    card = await page.save(digest=digest, **change)
    before = await _dump(db_conn)
    assert await page.save(digest=digest, **change) == card
    assert await _dump(db_conn) == before
    # One other value, and it is another card's save
    assert await page.refused("PUT", {"digest": digest, **change, "product_name": "Sync 3"}) == (
        409, "card_changed")


@pytest.mark.parametrize(("names", "said"), [
    (("partner_name",), "The partner name has"),
    (("product_name",), "The product name has"),
    (("partner_name", "product_name"), "The partner name and the product name have"),
])
async def test_a_name_with_a_token_is_refused_at_the_press_in_words_that_fit(
    page: Page, db_conn: Conn, names: tuple[str, ...], said: str
) -> None:
    card = await page.filled(**{name: f"Try {TOKEN}" for name in names})
    before = await _dump(db_conn)
    assert await _refused(page.client, "POST", PRESS.format(page.vid), {
        "digest": card["digest"]}) == (
        409, "secret_found", f"{said} what looks like a password or a token, so nothing was saved."
        " Take it out, then accept again.")
    assert await _dump(db_conn) == before and page.runner.found == []
    await page.save(**{name: "Clean" for name in names})
    assert TOKEN not in json.dumps(await page.press())


async def test_a_text_that_is_too_long_is_never_searched_for_tokens(
    page: Page, monkeypatch: pytest.MonkeyPatch
) -> None:
    searched: list[int] = []
    search = store.without_secrets

    def spy(text: str | None) -> str | None:
        searched.append(len(text or ""))
        return search(text)

    monkeypatch.setattr(store, "without_secrets", spy)
    digest = (await page.card())["digest"]
    for name, _, limit in validation_interview._TEXTS:
        searched.clear()
        status, code = await page.refused("PUT", {"digest": digest, name: "x" * (limit + 1)})
        assert (status, code.endswith("_too_long")) == (422, True)
        assert limit + 1 not in searched, name
    await page.save(description="x" * 8000)
    assert 8000 in searched  # the spy sees what is searched


async def test_the_largest_card_is_taken_and_a_token_never_comes_back(page: Page) -> None:
    text = f"Set {TOKEN} " + "it loads tables every day. " * 400
    card = await page.filled(
        partner_name="P" * 80, product_name="p" * 120, description=text[:8000],
        choices=dict.fromkeys(LIST_WORDS, "no"))
    assert len(card["description"]) <= 8000 and "[a password or token was removed]" in (
        card["description"])
    assert TOKEN not in json.dumps([card, await page.press(), await page.card()])


def test_each_code_of_the_interview_has_words() -> None:
    source = inspect.getsource(store) + inspect.getsource(validation_interview)
    codes = set(re.findall(r'RecordError\("([a-z_]+)"\)', source)) | set(USER_AGENT_HELP) | {
        f"{name}_{end}" for _, name, _ in validation_interview._TEXTS
        for end in ("empty", "too_long", "invalid")}
    assert {"card_changed", "draft_incomplete", "fact_not_found"} <= codes
    assert codes <= set(validations.ANSWERS)


async def test_an_open_page_hears_of_each_change_of_the_card(db_conn: Conn) -> None:
    app = _app(db_conn)
    vid = await record.create_validation(
        db_conn, partner_name="Acme", product_name="Sync", launched_by=OWNER)
    async with _client(app) as client, _open_page(app, vid) as open_page:
        page = Page(client, None, [], [])  # type: ignore[arg-type]
        page.vid = vid
        await open_page.frame()
        for change in (
            lambda: _ok(client, "POST", CARD.format(vid)),
            lambda: page.save(track="mcpm", description="It answers questions"), page.press,
        ):
            await change()
            assert await open_page.frame() == ("changed", {"validation_id": vid})
        await page.card()
        assert open_page.chunks.empty()


# --- A token in a name --------------------------------------------------------------------------


@pytest.mark.parametrize("name", ["partner_name", "product_name"])
async def test_a_token_in_a_name_can_be_taken_out_on_the_card(pool: Any, name: str) -> None:  # noqa: F811
    vid = await _ready(pool)
    await _names(pool, vid, name, f"Try {TOKEN}")
    with pytest.raises(package.SecretFound) as stopped:
        await _approve(pool, vid)
    assert "Take it out of the name, then approve again." in stopped.value.words
    assert "new validation" not in stopped.value.words
    seen = await store.read(pool, vid, owner=PARTNER)
    card = await store.edit(pool, vid, seen.digest, store.Card(**{name: "Clean"}), owner=PARTNER)
    assert await store.confirm(pool, vid, card.digest, owner=PARTNER)
    await _looked_at(pool)
    await _approve(pool, vid)
