"""The draft of the interview and its confirmation (#568), on real Postgres: a draft counts for
nothing, a press stores all of the card or nothing, and it works with no talk and no model."""

from __future__ import annotations

import asyncio
import json
import logging
import re
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any

import psycopg
import pytest

from codaf.db import migrations
from codaf.db.migrations import VERSIONED_MIGRATIONS, run_migrations
from codaf.validation import file_checks, interview, package, readable, record
from codaf.validation import interview_store as store
from codaf.validation.checklist import current_version, load_checklist
from codaf.validation.interview import Answer, Asked, Given, Talk, demo_shows, take
from codaf.validation.interview_store import Card
from codaf.validation.interview_words import LIST_WORDS
from test_unseen_list import DOES, TRACKS, Partner, case, files_api, rig  # noqa: F401 - fixtures
from test_unseen_list import partner as partner  # noqa: PLC0414 - a fixture
from test_validation_agent_w12 import TABLES as ALL_TABLES
from test_validation_file_checks_w7 import SECRETS
from test_validation_order_w9 import World
from test_validation_package_w7 import Volumes, _approve, _looked_at, _ready, pool  # noqa: F401
from test_validation_record_w2 import OWNER, _insert, _live, _new, _refused, _upload

TABLES = [t for t in ALL_TABLES if t != "validation_interviews"]
TODAY = f"{datetime.now(UTC):%Y-%m-%d}"
IN_THE_LIST = f"Confirmed in the list before the demo script, {TODAY}"
TOKEN = "dapi" + "0123456789abcdef" * 2
GONE = "[a password or token was removed]"
Conn = psycopg.AsyncConnection


async def _dump(db: Any) -> str:
    async with record.acquire_connection(db) as conn:
        return repr([
            (table, await (await conn.execute(
                f"SELECT * FROM codaf.{table} ORDER BY 1, 2")).fetchall())  # noqa: S608
            for table in TABLES])


def _ids(track: str) -> list[str]:
    return [f.id for f in load_checklist(track, current_version(track))[0].facts]


def _filled(track: str = "connected_isv", does: set[str] | None = None, **given: Any) -> Card:
    """"Fill it in myself": the partner says what it does, and nothing else is ticked."""
    yes = DOES[track] if does is None else does
    return Card(**{"description": "It copies tables", "track": track, "choices": {
        f: "yes" if f in yes else "no" for f in _ids(track)}, **given})


async def _fill(db: Any, vid: str, card: Card) -> store.Interview:
    seen = await store.read(db, vid, owner=OWNER)
    return await store.edit(db, vid, seen.digest, card, owner=OWNER)


async def _press(db: Any, vid: str, card: Card | None = None, **given: Any) -> bool:
    seen = await (_fill(db, vid, card) if card else store.read(db, vid, owner=OWNER))
    return await store.confirm(db, vid, seen.digest, owner=OWNER, **given)


async def _facts(db: Any, vid: str) -> dict[str, tuple[bool, str | None]]:
    now = await record.get_validation(db, vid, owner=OWNER)
    return {f: (row["value"], row["reason"]) for f, row in now.facts.items()}


async def _says(
    db: Any, vid: str, turn: str, text: str, *given: Given, about: tuple[str, ...] = ()
) -> store.Interview:
    """One turn: the partner's message, what the agent notes, and what it asks next."""
    await store.hear(db, vid, turn, text, owner=OWNER)
    now = await record.get_validation(db, vid, owner=OWNER)
    points = [{**p, "clip_withdrawn": record.clip_withdrawn(p, now.files)} for p in now.points]

    def change(talk: Talk) -> Talk:
        draft, _ = take(talk, given, points=points, turn_id=turn, at=datetime.now(UTC).isoformat())
        return replace(talk, draft=draft, asked=(*talk.asked, Asked(turn, about)))

    return await store.note(db, vid, change, owner=OWNER)


def _lines(card: Any) -> dict[str, Any]:
    return {f: line for line in card for f in line.fact_ids}


# --- The migration ------------------------------------------------------------------------------


async def test_migration_219_on_a_database_with_data_and_twice(
    db_conn: Conn, monkeypatch: pytest.MonkeyPatch
) -> None:
    await db_conn.execute("DROP SCHEMA codaf CASCADE")
    monkeypatch.setattr(migrations, "VERSIONED_MIGRATIONS", tuple(
        m for m in VERSIONED_MIGRATIONS if m[0] < 219))
    await run_migrations(db_conn)
    monkeypatch.undo()
    await _insert(
        db_conn, "validations", validation_id="v1", partner_name="Acme", product_name="Sync")
    await _insert(
        db_conn, "validation_cycles", cycle_id="c1", validation_id="v1", number=1, origin="renewal")
    await _insert(
        db_conn, "validation_facts", cycle_id="c1", fact_id="uses_genie", value=False, reason="No")
    for _ in range(2):  # and again, with its record lost
        await run_migrations(db_conn)
        rows = await (await db_conn.execute(
            "SELECT value, reason, shown_sha256, said_before FROM codaf.validation_facts"
            " JOIN codaf.validation_cycles USING (cycle_id)")).fetchall()
        assert rows == [(False, "No", None, None)]
        await db_conn.execute("DELETE FROM codaf.schema_migrations WHERE version = 219")
    await db_conn.execute("UPDATE codaf.validation_cycles SET origin = 'start_over'")
    with pytest.raises(psycopg.errors.CheckViolation):
        await db_conn.execute("UPDATE codaf.validation_cycles SET origin = 'other'")


# --- A draft counts for nothing -----------------------------------------------------------------


async def test_a_draft_changes_nothing_that_counts(db_conn: Conn) -> None:
    vid = await _new(db_conn)
    await _upload(db_conn, vid, "demo1")
    before = await _dump(db_conn)
    assert (await store.read(db_conn, vid, owner=OWNER)).state == "none"
    assert (await store.start(db_conn, vid, owner=OWNER)).state == "talking"
    said = await _says(db_conn, vid, "t1", "We never use Genie.", Given(
        "uses_genie", "no", "never use Genie"), about=("uses_sql",))
    assert said.talk.draft.answers["uses_genie"].value == "no"
    # The same turn again is one message
    await store.hear(db_conn, vid, "t1", "We never use Genie.", owner=OWNER)
    card = await _fill(db_conn, vid, _filled())
    assert (card.state, len(card.talk.heard), len(card.talk.asked)) == ("ready", 1, 1)
    assert {"description", "track", "uses_genie"} <= set(card.changes)
    assert await _dump(db_conn) == before


async def test_only_the_owner(db_conn: Conn) -> None:
    vid = await _new(db_conn)
    digest = (await _fill(db_conn, vid, _filled())).digest
    for owner in ("other@example.com", None):
        them: Any = {"owner": owner}
        for call in (
            store.read(db_conn, vid, **them), store.start(db_conn, vid, **them),
            store.hear(db_conn, vid, "t", "Hi", **them),
            store.note(db_conn, vid, lambda talk: talk, **them),
            store.edit(db_conn, vid, digest, Card(), **them),
            store.confirm(db_conn, vid, digest, **them),
        ):
            await _refused("not_found", call)
    assert (await store.read(db_conn, vid, owner=OWNER)).digest == digest


async def test_a_token_is_masked_in_message_quote_and_description(
    db_conn: Conn, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    vid = await _new(db_conn)
    await store.start(db_conn, vid, owner=OWNER)
    text = f"We never use Genie. The key {TOKEN} is ours."
    await _says(db_conn, vid, "t1", text, Given("uses_genie", "no", text))
    # Cut in the middle of a token, and with what Postgres refuses
    long = "We sync.\x00 \ud800" + "word " * 1597 + TOKEN
    assert long.index(TOKEN) < store.MAX_MESSAGE < len(long)
    await store.hear(db_conn, vid, "t2", long, owner=OWNER)
    await _press(db_conn, vid, Card(description=f"It syncs with {TOKEN}", track="connected_isv"))
    kept = await store.read(db_conn, vid, owner=OWNER)
    first, second = (h.text for h in kept.talk.heard)
    assert first == f"We never use Genie. The key {GONE} is ours."
    assert GONE.startswith(second.rpartition("word ")[2])
    assert "dapi" not in second and len(second) <= store.MAX_MESSAGE
    assert (await _facts(db_conn, vid))["uses_genie"] == (False, first)
    now = await record.get_validation(db_conn, vid, owner=OWNER)
    assert now.validation["expectations"] == kept.talk.described == f"It syncs with {GONE}"
    rows = await (await db_conn.execute("SELECT * FROM codaf.validation_interviews")).fetchall()
    assert "dapi" not in repr(rows) + await _dump(db_conn) + caplog.text


async def test_a_long_message_with_few_spaces_is_kept(db_conn: Conn) -> None:
    vid = await _new(db_conn)
    limit = store.MAX_MESSAGE
    long = {
        "none": "x" * (limit + 500), "early": "We " + "x" * limit,
        # The cut is in the middle of the token
        "token": "x" * (limit - 21) + "/" + TOKEN + "." + "y" * 9, "words": "sync " * limit,
    }
    for turn, text in long.items():
        await store.hear(db_conn, vid, turn, text, owner=OWNER)
    kept = {h.turn_id: h.text for h in (await store.read(db_conn, vid, owner=OWNER)).talk.heard}
    assert kept["none"] == long["none"][:limit] and kept["early"] == long["early"][:limit]
    assert "dapi" not in kept["token"] and len(kept["token"]) > limit - 50
    assert kept["words"].endswith("sync") and all(len(text) <= limit for text in kept.values())


def test_a_huge_message_is_cut_before_it_is_masked_and_no_piece_of_a_token_stays(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    looked: list[int] = []

    def mask(text: str | None) -> str | None:
        looked.append(len(text or ""))
        return file_checks.without_secrets(text)

    monkeypatch.setattr(store, "without_secrets", mask)
    cap = store._MAX_READ
    # All but the start is masked, so what is right before the first cut is kept
    for filler, between, secret, hidden in (
        ("a1B2c3D4 ", " ", TOKEN, "da" + "pi"), ("a1B2c3D4 ", ",", TOKEN, "da" + "pi"),
        ("a1B2c3D4!", ",", TOKEN, "da" + "pi"),  # no space close by
        ("a1B2c3D4 ", " ", "password:q7!RtZ2mKx9", "q7!"),
    ):
        long = "Our key: password='" + filler * ((cap - 200) // 9) + "'"
        for piece in range(1, len(secret) + 2):
            start = long + "," * (cap - piece - len(long) - 1) + between
            kept = store._message(start + secret + " and more" * 100)
            assert hidden not in kept.replace(GONE, ""), (filler, between, piece)
            assert kept.startswith("Our key:") and len(kept) <= store.MAX_MESSAGE
    assert max(looked) <= cap


def test_a_cut_in_a_long_text_keeps_nothing_after_the_last_space() -> None:
    # Masking makes the text short, so the end of the first cut is kept. A password can hold
    # any character but a space or a line break, so the cut goes back to the last of them
    cap, space = store._MAX_READ, re.compile(r"[ \n]")
    words = "We sync the data every night. " * 258
    head, signature = "ey" + "JhbGciOiJSUzI1NiJ9", "c2ln" * 9
    second = ".".join((head, "ey" + "JzdWIiOiJhY21lIn0", signature))
    odd = ("postgresql://admin:" + "Wint3rTime2026!" + "@db.example.test/main",
           "pwd=" + "Gr33n&Apple_Tree", "tok" + "en=" + "s6m~Qx9pL2vR7tY4")
    cases = [(".a.b.c.d.e.", second, len(second) - len(signature) + 5),
             (".a.b.c.d.e.", SECRETS["github_token"], 14)]
    cases += [(";", s, n) for s in (*SECRETS.values(), *odd) for n in range(1, len(s) + 1)]
    for joiner, secret, into in cases:
        payload = "a" * (cap - into - len(words) - len(head) - len(signature) - 12 - len(joiner))
        big = ".".join((head, "ey" + "JzdWIiOi" + payload, signature))
        start = words + big + joiner
        assert len(start) + into == cap and len(big) > 20000
        kept = store._message(start + secret + " and more" * 100)
        assert kept.startswith(words.strip()) and len(kept) <= store.MAX_MESSAGE
        rest, value = kept[len(words.strip()):], space.split(secret)[-1]  # value: no label
        assert ("ey" + "J") not in rest, (secret, into)
        assert not any(value[n:n + 3] in rest for n in range(len(value) - 2)), (secret, into)
        if not space.search(secret[:into]):
            assert kept == words.strip(), (secret, into)


async def test_only_the_newest_messages_are_kept(db_conn: Conn) -> None:
    vid = await _new(db_conn)
    for n in range(store.MAX_MESSAGES + 2):
        await store.hear(db_conn, vid, f"t{n}", f"Message {n}", owner=OWNER)
    heard = (await store.read(db_conn, vid, owner=OWNER)).talk.heard
    assert [h.turn_id for h in heard] == [f"t{n}" for n in range(2, store.MAX_MESSAGES + 2)]


async def test_nothing_is_compared_before_the_confirmation(db_conn: Conn) -> None:
    vid = await _new(db_conn)
    await store.start(db_conn, vid, owner=OWNER)
    await _upload(db_conn, vid, "demo1")
    assert await record.propose_points(db_conn, "demo1", [{"start_s": 1, "what": "It syncs"}])
    card = await _fill(db_conn, vid, _filled())
    now = await record.get_validation(db_conn, vid, owner=OWNER)
    assert {w["kind"] for w in now.work} == {"check_file", "read_demo"}
    # The description alone would start the look for a type, which the card has already
    point = now.points[0]["point_id"]
    await record.update_point(db_conn, vid, point, state="confirmed", owner=OWNER)
    assert await store.confirm(db_conn, vid, card.digest, owner=OWNER)
    assert {kind for kind, _ in await _live(db_conn, vid)} == {"read_demo", "match_evidence"}


# --- The press ----------------------------------------------------------------------------------


@pytest.mark.parametrize("track", TRACKS)
async def test_the_card_settles_every_question_with_no_talk(db_conn: Conn, track: str) -> None:
    vid = await _new(db_conn)
    empty = await store.read(db_conn, vid, owner=OWNER)
    assert empty.summary.missing == ("description", "type")
    await _refused("draft_incomplete", store.confirm(db_conn, vid, empty.digest, owner=OWNER))
    card = await _fill(db_conn, vid, _filled(track, user_agent="Acme_Sync/1.2"))
    assert card.summary.not_clear == () == card.summary.missing
    assert await store.confirm(db_conn, vid, card.digest, owner=OWNER)
    assert await _facts(db_conn, vid) == {
        f: (True, None) if f in DOES[track] else (False, IN_THE_LIST) for f in _ids(track)}
    now = await record.get_validation(db_conn, vid, owner=OWNER)
    assert (now.validation["track"], now.validation["expectations"],
            now.validation["user_agent_product"]) == (track, "It copies tables", "Acme_Sync")
    after = await store.read(db_conn, vid, owner=OWNER)
    assert (after.state, after.changes, after.plan_number) == ("confirmed", (), 1)
    assert not any(r.unanswered for r in now.results)


async def test_the_words_of_the_partner_are_the_reason(db_conn: Conn) -> None:
    vid = await _new(db_conn)
    await store.start(db_conn, vid, owner=OWNER)
    await _says(db_conn, vid, "t1", "We never use Genie. We connect with JDBC.",
                Given("uses_genie", "no", "We never use Genie"),
                Given("uses_jdbc", "yes", "We connect with JDBC"))
    card = await _fill(db_conn, vid, Card(
        description="It syncs", track="connected_isv", choices={"has_users": "unclear"}))
    assert await store.confirm(db_conn, vid, card.digest, owner=OWNER)
    facts = await _facts(db_conn, vid)
    assert facts["uses_genie"] == (False, "We never use Genie")
    # Their line names both, but they said nothing about this one
    assert facts["uses_genie_one"] == (False, IN_THE_LIST)
    assert facts["uses_sql"] == facts["uses_jdbc"] == (True, None)  # who uses JDBC uses SQL
    assert "has_users" not in facts and "has_users" in _lines(card.summary.not_clear)


async def test_what_follows_from_a_yes_is_no_no_though_it_was_not_ticked(db_conn: Conn) -> None:
    vid = await _new(db_conn)
    await _press(db_conn, vid, _filled(does=set()))  # also if it was a no before
    await _press(db_conn, vid, _filled(does={"uses_jdbc", "writes_data", "has_users"}))
    facts = await _facts(db_conn, vid)
    assert {f for f, (value, _) in facts.items() if value} == {
        "uses_jdbc", "uses_sql", "writes_data", "touches_data", "has_users"}


async def test_confirm_stores_all_or_nothing(
    db_conn: Conn, monkeypatch: pytest.MonkeyPatch
) -> None:
    vid = await _new(db_conn)
    card = await _fill(db_conn, vid, _filled(
        product_name="Other", user_agent="Acme_Sync/1.2"))
    before, set_fact, calls = await _dump(db_conn), record.set_fact, []

    async def breaks(*args: Any, **given: Any) -> None:
        calls.append(args)
        if len(calls) == 20:
            raise record.RecordError("busy")
        await set_fact(*args, **given)

    monkeypatch.setattr(record, "set_fact", breaks)
    await _refused("busy", store.confirm(db_conn, vid, card.digest, owner=OWNER))
    monkeypatch.undo()
    assert await _dump(db_conn) == before
    assert await store.read(db_conn, vid, owner=OWNER) == card
    # A name that another validation of this type has
    other = await record.create_validation(
        db_conn, partner_name="Acme", product_name="Taken", launched_by=OWNER)
    await record.confirm_track(db_conn, other, "connected_isv", owner=OWNER)
    taken = await _fill(db_conn, vid, Card(product_name="Taken"))
    before = await _dump(db_conn)
    await _refused("validation_exists", store.confirm(db_conn, vid, taken.digest, owner=OWNER))
    assert await _dump(db_conn) == before


async def test_confirm_twice_is_one_plan(db_conn: Conn) -> None:
    vid = await _new(db_conn)
    card = await _fill(db_conn, vid, _filled())
    assert await store.confirm(db_conn, vid, card.digest, owner=OWNER) is True
    before = await _dump(db_conn), await store.read(db_conn, vid, owner=OWNER)
    assert await store.confirm(db_conn, vid, card.digest, owner=OWNER) is False
    assert (await _dump(db_conn), await store.read(db_conn, vid, owner=OWNER)) == before
    assert before[1].plan_number == 1
    # What is only said since changes nothing that is stored
    await store.hear(db_conn, vid, "t1", "Thanks", owner=OWNER)
    assert await store.confirm(db_conn, vid, card.digest, owner=OWNER) is False
    # An answer that changed elsewhere since: the old card is no longer what is stored
    await record.set_fact(db_conn, vid, "uses_genie", True, owner=OWNER)
    await _refused("card_changed", store.confirm(db_conn, vid, card.digest, owner=OWNER))


async def test_each_accept_ends_the_talk(db_conn: Conn) -> None:
    vid = await _new(db_conn)
    await _press(db_conn, vid, _filled())
    stored = await _facts(db_conn, vid)
    for again in ("start", "start", "edit"):
        if again == "start":
            assert (await store.start(db_conn, vid, owner=OWNER)).state == "talking"
        else:
            await _fill(db_conn, vid, Card())
        await _press(db_conn, vid)
        assert not await _press(db_conn, vid)
        now = await store.read(db_conn, vid, owner=OWNER)
        assert (now.state, now.plan_number, now.changes) == ("confirmed", 1, ())
    assert await _facts(db_conn, vid) == stored


@pytest.mark.parametrize(("name", "track", "taken"), [
    ("New", "mcpm", False), ("Old", "connected_isv", False), ("New", "connected_isv", True)])
async def test_a_new_name_with_a_new_type_is_compared_as_a_pair(
    db_conn: Conn, name: str, track: str, taken: bool
) -> None:
    """The other validation has the new name with the old type, the old name with the new type, or
    just what this one wants to be."""
    other, vid = [await record.create_validation(
        db_conn, partner_name="Acme", product_name=n, launched_by=OWNER) for n in (name, "Mine")]
    await record.confirm_track(db_conn, other, track, owner=OWNER)
    await record.confirm_track(db_conn, vid, "mcpm", owner=OWNER)
    if name == "Old":
        await _press(db_conn, vid, Card(description="It syncs", product_name="Old"))
    card = await _fill(db_conn, vid, _filled(product_name="New"))
    before = await _dump(db_conn)
    if taken:
        await _refused("validation_exists", store.confirm(db_conn, vid, card.digest, owner=OWNER))
        assert await _dump(db_conn) == before
        return
    assert await store.confirm(db_conn, vid, card.digest, owner=OWNER)
    now = (await record.get_validation(db_conn, vid, owner=OWNER)).validation
    assert (now["product_name"], now["track"]) == ("New", "connected_isv")


async def test_a_name_with_a_token_is_not_replaced_by_the_mask(db_conn: Conn) -> None:
    vid = await record.create_validation(
        db_conn, partner_name="Acme", product_name=f"Sync {TOKEN}", launched_by=OWNER)
    card = await _fill(db_conn, vid, _filled())
    assert card.talk.draft.product_name == f"Sync {GONE}"
    before = await _dump(db_conn)
    await _refused("secret_found", store.confirm(db_conn, vid, card.digest, owner=OWNER))
    assert await _dump(db_conn) == before
    # And one that is typed on the card
    typed = await _fill(db_conn, vid, Card(product_name=f"Other {TOKEN}"))
    await _refused("secret_found", store.confirm(db_conn, vid, typed.digest, owner=OWNER))
    assert await _press(db_conn, vid, Card(product_name="Sync"))
    now = await record.get_validation(db_conn, vid, owner=OWNER)
    assert now.validation["product_name"] == "Sync"


@pytest.mark.parametrize("talked", [False, True])
@pytest.mark.parametrize("what", ["description", "names", "user_agent"])
async def test_an_old_card_after_a_field_changed_elsewhere(
    db_conn: Conn, what: str, talked: bool
) -> None:
    vid = await _new(db_conn)
    card = await _fill(db_conn, vid, _filled(user_agent="Acme_Sync/1.2"))
    assert await store.confirm(db_conn, vid, card.digest, owner=OWNER)
    if what == "description":
        await record.confirm_expectations(db_conn, vid, "It copies views", owner=OWNER)
    elif what == "names":
        async with record._tx(db_conn) as conn:
            await record.set_names(conn, vid, "Acme", "Other", owner=OWNER)
    else:
        await record.set_user_agent(db_conn, vid, "Acme_Other", owner=OWNER)
    if talked:  # the draft is saved again, beside what is stored now
        await store.hear(db_conn, vid, "t1", "Thanks", owner=OWNER)
    await _refused("card_changed", store.confirm(db_conn, vid, card.digest, owner=OWNER))


async def test_two_presses_at_the_same_moment_are_one(pool: Any) -> None:  # noqa: F811
    vid = await record.create_validation(
        pool, partner_name="Acme", product_name="Twice", launched_by=OWNER)
    card = await _fill(pool, vid, _filled())
    done = await asyncio.gather(*(
        store.confirm(pool, vid, card.digest, owner=OWNER) for _ in range(3)))
    assert sorted(done) == [False, False, True]
    assert (await store.read(pool, vid, owner=OWNER)).plan_number == 1


@pytest.mark.parametrize("does", [{"has_users"}, {"uses_jdbc", "writes_data"}])
async def test_the_same_edit_again_is_no_error(db_conn: Conn, does: set[str]) -> None:
    """A double click, or the reply was lost. Also where a yes made another unticked line a yes."""
    vid = await _new(db_conn)
    old = (await store.read(db_conn, vid, owner=OWNER)).digest
    card = _filled(does=does, description=f"It syncs {TOKEN}", user_agent="Acme_Sync/1.2")
    saved = await store.edit(db_conn, vid, old, card, owner=OWNER)
    assert saved.digest != old
    assert await store.edit(db_conn, vid, old, card, owner=OWNER) == saved
    for other in (replace(card, description="Other"), replace(card, choices={"is_bi": "yes"})):
        await _refused("card_changed", store.edit(db_conn, vid, old, other, owner=OWNER))
    assert await store.read(db_conn, vid, owner=OWNER) == saved


async def test_an_old_card_is_refused(db_conn: Conn, monkeypatch: pytest.MonkeyPatch) -> None:
    vid = await _new(db_conn)
    await _upload(db_conn, vid, "demo1")
    seen = await _fill(db_conn, vid, _filled())

    async def refused() -> None:
        nonlocal seen
        before = await _dump(db_conn)
        for call in (store.confirm(db_conn, vid, seen.digest, owner=OWNER), store.edit(
                db_conn, vid, seen.digest, Card(description="Other words"), owner=OWNER)):
            await _refused("card_changed", call)
        assert await _dump(db_conn) == before
        new = await store.read(db_conn, vid, owner=OWNER)
        assert new.digest != seen.digest
        seen = new

    # In a second tab, by the agent, by the demo's reader, and by an update of the words
    await _fill(db_conn, vid, Card(choices={"uses_genie": "yes"}))
    await refused()
    await _says(db_conn, vid, "t1", "We use Lakebase.", Given(
        "uses_lakebase", "yes", "We use Lakebase"))
    await refused()
    await record.propose_points(
        db_conn, "demo1", [{"start_s": 5, "what": "It connects to Databricks with JDBC"}])
    await refused()
    monkeypatch.setattr(interview, "LIST_WORDS", {
        **interview.LIST_WORDS, "is_bi": "Show other words"})
    await refused()
    assert await store.confirm(db_conn, vid, seen.digest, owner=OWNER)


async def test_bad_fields_are_refused_with_a_code(db_conn: Conn) -> None:
    vid = await _new(db_conn)
    before = await store.read(db_conn, vid, owner=OWNER)
    for card, code in (
        (Card(track="other"), "unknown_track"),
        (Card(choices={"uses_magic": "yes"}), "fact_not_found"),
        (Card(description="x" * 8001), "expectations_too_long"),
        (Card(description="a\x00b"), "expectations_invalid"),
        (Card(partner_name="x" * 81), "partner_name_too_long"),
        (Card(user_agent="python-requests/2"), "generic_user_agent"),
    ):
        await _refused(code, _fill(db_conn, vid, card))
    assert await store.read(db_conn, vid, owner=OWNER) == before


# --- A validation that has its answers already --------------------------------------------------


async def test_the_card_of_a_validation_that_exists_has_what_is_stored(db_conn: Conn) -> None:
    vid = await _new(db_conn)
    await record.confirm_expectations(db_conn, vid, "It copies tables", owner=OWNER)
    await record.confirm_track(db_conn, vid, "connected_isv", owner=OWNER)
    await record.set_fact(db_conn, vid, "uses_genie", False, "Not our thing", owner=OWNER)
    await record.set_fact(db_conn, vid, "uses_sql", True, owner=OWNER)
    card = await store.read(db_conn, vid, owner=OWNER)
    assert (card.state, card.talk.described) == ("none", "It copies tables")
    line = _lines(card.summary.does_not)["uses_genie"]
    assert (line.source, line.quote) == ("stored", "Not our thing")
    assert _lines(card.summary.does)["uses_sql"].source == "stored"
    before = (await record.get_validation(db_conn, vid, owner=OWNER)).facts
    # Only what is new is stored. What they had answered keeps its reason and its date
    card = await _fill(db_conn, vid, _filled(does={"uses_sql", "touches_data"}))
    assert await store.confirm(db_conn, vid, card.digest, owner=OWNER)
    after = (await record.get_validation(db_conn, vid, owner=OWNER)).facts
    assert {f: after[f] for f in before} == before and len(after) == 26
    # Changing one later on the page of the questions wins over the draft, and stands on the card
    await record.set_fact(db_conn, vid, "uses_genie", True, owner=OWNER)
    await record.confirm_expectations(db_conn, vid, "It copies views", owner=OWNER)
    card = await store.read(db_conn, vid, owner=OWNER)
    assert "uses_genie" in _lines(card.summary.does)
    assert (card.talk.draft.description, card.changes) == ("It copies views", ())
    # And a new talk does not lose them
    assert (await store.start(db_conn, vid, owner=OWNER)).changes == ()


async def test_not_sure_any_more_takes_an_answer_back(db_conn: Conn) -> None:
    vid = await _new(db_conn)
    await _press(db_conn, vid, _filled())
    await _upload(db_conn, vid, "demo1")
    await db_conn.execute("UPDATE codaf.validation_work SET state = 'done'")
    genie = {i.id for i in load_checklist("connected_isv", current_version("connected_isv"))[0]
             .items if "uses_genie" in i.applies_when
             and any("demo" in group for group in i.proof)}
    await _press(db_conn, vid, Card(choices={"uses_genie": "unclear"}))
    assert "uses_genie" not in await _facts(db_conn, vid)
    # What the No took off counts again, so the demo is asked about it
    assert genie and genie <= set((await _live(db_conn, vid))[("match_evidence", "demo1")])
    assert [c["after"] for c in (await store.read(db_conn, vid, owner=OWNER)).plan_changes] == [
        None]


async def test_plan_number(db_conn: Conn) -> None:
    vid = await _new(db_conn)

    async def plan() -> tuple[int | None, list[str]]:
        now = await store.read(db_conn, vid, owner=OWNER)
        return now.plan_number, [c["what"] for c in now.plan_changes]

    assert await plan() == (None, [])
    await _press(db_conn, vid, _filled())
    number, what = await plan()
    assert number == 1 and what == ["type", *_ids("connected_isv")]
    await record.set_fact(db_conn, vid, "uses_genie", False, "Another reason", owner=OWNER)
    await _upload(db_conn, vid, "demo1")
    now = await record.get_validation(db_conn, vid, owner=OWNER)
    await record.add_observation(
        db_conn, cycle_id=now.cycle["cycle_id"], work_id="w", item_id="connected.demo",
        source="demo", subject="demo1", observation="supports", evidence={})
    await _press(db_conn, vid, Card(description="It copies tables and views"))
    assert (await plan())[0] == 1  # no answer is another one
    await _press(db_conn, vid, Card(choices={"uses_genie": "yes", "is_bi": "yes"}))
    assert await plan() == (2, ["uses_genie", "is_bi"])
    await record.set_fact(db_conn, vid, "is_bi", False, "It does not", owner=OWNER)
    await record.confirm_track(db_conn, vid, "mcpm", owner=OWNER)
    assert await plan() == (4, ["type"])
    # One that has all its answers from before there were numbers
    await db_conn.execute("DELETE FROM codaf.validation_interviews")
    await _press(db_conn, vid)
    assert await plan() == (1, [])


async def test_new_check_with_this_answer(pool: Any) -> None:  # noqa: F811
    vid, volumes = await _ready(pool), Volumes()
    await _approve(pool, vid)
    await volumes.send(pool, vid)
    sent = await record.get_validation(pool, vid, owner=OWNER)
    ((_, body),) = volumes.writes
    package_id = sent.package["package_id"] if sent.package else ""
    manifest = await record.get_manifest(pool, package_id, owner=OWNER)
    card = await _fill(pool, vid, Card(product_name="Sync 2", choices={"uses_genie": "yes"}))
    await _refused("no_open_cycle", store.confirm(pool, vid, card.digest, owner=OWNER))
    assert await store.confirm(pool, vid, card.digest, new_check=True, owner=OWNER)
    now = await record.get_validation(pool, vid, owner=OWNER)
    assert now.is_open and now.cycle["number"] == sent.cycle["number"] + 1
    assert now.facts["uses_genie"]["value"] is True
    # Pressed again, also with the wish for a new check, there is no third one
    assert not await store.confirm(pool, vid, card.digest, new_check=True, owner=OWNER)
    await _press(pool, vid, new_check=True)
    assert (await record.get_validation(pool, vid, owner=OWNER)).cycle == now.cycle
    assert await record.get_manifest(pool, package_id, owner=OWNER) == manifest
    assert manifest["product_name"] != "Sync 2" and len(volumes.writes) == 1 and body


# --- When the video and the partner disagree ----------------------------------------------------


NO_AND_DEMO = "The partner says No, and the demo seems to show it:"


def _go_through(manifest: dict[str, Any]) -> list[str]:
    first = (package.summary_of(manifest) or [])[0]
    assert first["title"] == "To go through with the partner"
    return ["".join(p["text"] for p in under) for line in first["lines"]
            if line["parts"] and line["parts"][0]["text"] == NO_AND_DEMO for under in line["under"]]


async def test_a_no_against_the_video_is_shown_to_both_and_stands(db_conn: Conn) -> None:
    vid = await _new(db_conn)
    await _upload(db_conn, vid, "demo1")
    await record.propose_points(db_conn, "demo1", [
        {"start_s": 134, "what": "A user asks Genie a question in plain words", "evidence": "Ask"},
        {"start_s": 200, "what": "It reads a metric view", "evidence": "Jobs, Lakebase"},
        {"start_s": 210, "what": "It connects to Databricks without JDBC", "evidence": ""}])
    await store.start(db_conn, vid, owner=OWNER)
    now = await record.get_validation(db_conn, vid, owner=OWNER)
    ask = now.points[0]["point_id"]
    # What a moment says about Genie, and then the partner's own word
    await _says(db_conn, vid, "t1", "We never use Genie.",
                Given("uses_genie", "yes", "asks Genie a question", ask),
                Given("uses_genie", "no", "We never use Genie"))
    card = await _fill(db_conn, vid, Card(
        description="It syncs", track="connected_isv", choices={"uses_sql": "yes"}))
    line = _lines(card.summary.does_not)
    assert (line["uses_genie"].quote, line["uses_genie"].file_id, line["uses_genie"].at_s) == (
        "We never use Genie", "demo1", 134)
    # And what the words of a moment say, for a line that nobody mentioned
    assert (line["uses_metric_views"].file_id, line["uses_metric_views"].at_s) == ("demo1", 200)
    # Not what a menu names, or what the demo says no to
    assert line["uses_lakebase"].at_s is None and line["uses_jdbc"].at_s is None
    assert await store.confirm(db_conn, vid, card.digest, owner=OWNER)
    facts = await _facts(db_conn, vid)
    assert facts["uses_genie"] == (False, "We never use Genie")
    assert facts["uses_metric_views"] == (False, IN_THE_LIST)

    async def said() -> list[str]:
        now = await record.get_validation(db_conn, vid, owner=OWNER)
        manifest, _ = package.build_manifest(now)
        assert manifest["pages"]["layout"] == 5
        lines = _go_through(manifest)
        page = (package.pages_of(manifest) or {})[readable.EVIDENCE_PAGE]
        assert (NO_AND_DEMO in page) is bool(lines)
        text = ["".join(p["text"] for p in entry)
                for title in package.summary_of(manifest) or [] for line in title["lines"]
                for entry in (line["parts"], *line["under"])]
        assert any(f"{IN_THE_LIST}. It took off: " in entry for entry in text)
        assert not [entry for entry in text if ".." in entry]
        return [entry.partition(" The partner says No, because ")[2] for entry in lines]

    # The same No in other words keeps what the talk found
    await record.set_fact(db_conn, vid, "uses_genie", False, "We never use Genie", owner=OWNER)
    views = f"{IN_THE_LIST}. The demo seems to show it: Demo: demo1.bin, at 3:20"
    assert await said() == [
        "We never use Genie. The demo seems to show it: Demo: demo1.bin, at 2:14", views]
    # A new check has a copy of the clip
    await record.open_resubmit(db_conn, vid, owner=OWNER)
    assert len(await said()) == 2
    now = await record.get_validation(db_conn, vid, owner=OWNER)
    assert (await store.read(db_conn, vid, owner=OWNER)).changes == ()
    # The partner says that this moment is something else
    await record.update_point(
        db_conn, vid, now.points[0]["point_id"], state="dismissed", owner=OWNER)
    assert await said() == [views]
    # Without the clip there is nothing to show, on the card either
    (clip,) = now.files
    await record.remove_file(db_conn, vid, clip["file_id"], owner=OWNER)
    assert await said() == []
    card = await store.read(db_conn, vid, owner=OWNER)
    assert all(one.at_s is None for one in card.summary.does_not)
    # Another demo, after the talk
    await _upload(db_conn, vid, "demo2")
    await record.propose_points(db_conn, "demo2", [{"start_s": 7, "what": "Genie answers"}])
    assert await said() == [
        "We never use Genie. The demo seems to show it: Demo: demo2.bin, at 0:07"]
    assert (await _facts(db_conn, vid)) == facts


def _moment(title: str, detail: str | None = None, **given: Any) -> dict[str, Any]:
    return {"title": title, "detail": detail, "evidence_text": None, "state": "proposed",
            "file_id": "demo1", "start_s": 5, "clip_withdrawn": False, **given}


def _against(*points: dict[str, Any]) -> set[str]:
    return {fact for fact in LIST_WORDS if demo_shows(fact, points)}


@pytest.mark.parametrize("title", [
    "A dashboard in Acme Sync shows the status of each sync",
    "Mosaic AI is listed in the left menu",
    "The new table is visible in Catalog Explorer",
    "Genie is turned off", "Genie is disabled", "Genie is off", "Genie is absent",
    "Acme skips Genie", "Acme replaces Genie with its own chat",
    "The presenter is sharing the screen", "Login page of Salesforce",
    "Acme calls the Salesforce API", "The connection uses TLS encryption",
    # And more that an honest demo shows
    "Genie is listed in the left menu", "Genie answers a question, but Acme has its own chat",
    "Genie answers a question. It is turned off in Acme", "Genie would answer a question",
    "Genie answers a question. The next slide shows Acme with Genie disabled",
    "Genie answers a question. It is not part of Acme",
    "Genie answers a question. Acme has its own chat in place of Genie",
    "It connects to Oracle with JDBC", "It reads an Iceberg table", "Lakebase is in the menu",
    "It does not connect to Databricks with JDBC", "A competitor connects to Databricks with JDBC",
    "The table arrived with Delta Sharing", "A SQL query runs in the staging workspace",
    "A Python job writes a report", "The CLI prints the monitoring data",
])
def test_an_honest_demo_accuses_nobody(title: str) -> None:
    assert _against(_moment(title)) == set()
    assert _against(_moment("Acme at work", title)) == set()


@pytest.mark.parametrize(("title", "fact"), [
    ("Genie answers a question about sales", "uses_genie"),
    ("A user asks Genie a question.", "uses_genie"),
    ("The app shows an answer from Genie", "uses_genie"),
    ("Genie One answers a question", "uses_genie_one"),
    ("The app stores its settings in Lakebase", "uses_lakebase"),
    ("The app connects to Databricks through JDBC", "uses_jdbc"),
    ("It connects to a SQL warehouse with the ODBC driver", "uses_sql"),
    ("It reads a table through the Iceberg REST Catalog", "uses_iceberg"),
    ("The app reads a metric view", "uses_metric_views"),
    ("A customer shares a table with OpenSharing", "embeds_sharing"),
    ("A customer shares a table through Delta Sharing", "embeds_sharing"),
])
def test_what_the_demo_plainly_shows(title: str, fact: str) -> None:
    assert _against(_moment(title)) == {fact} == _against(_moment("Acme at work", title))


@pytest.mark.parametrize("given", [
    {"clip_withdrawn": True}, {"clip_withdrawn": None}, {"state": "dismissed"},
    {"file_id": None}, {"start_s": None},
])
def test_a_moment_that_no_longer_counts_shows_nothing(given: dict[str, Any]) -> None:
    gone, good = (_moment("Genie answers a question", **g) for g in (given, {"start_s": 9}))
    assert demo_shows("uses_genie", [gone]) is None
    assert demo_shows("uses_genie", [gone, good]) == good


async def test_a_new_moment_beside_a_no_keeps_its_reason(db_conn: Conn) -> None:
    vid = await _new(db_conn)
    await _press(db_conn, vid, _filled())
    old = "Confirmed in the list before the demo script, 2026-01-02."
    await record.set_fact(db_conn, vid, "uses_genie", False, old, owner=OWNER)
    await _upload(db_conn, vid, "demo1")
    await record.propose_points(
        db_conn, "demo1", [{"start_s": 9, "what": "A user asks Genie for it"}])
    now = await record.get_validation(db_conn, vid, owner=OWNER)
    await _says(db_conn, vid, "t1", "Look.", Given(
        "uses_genie", "yes", "asks Genie for it", now.points[0]["point_id"]))
    assert await _press(db_conn, vid)
    fact = (await record.get_validation(db_conn, vid, owner=OWNER)).facts["uses_genie"]
    assert (fact["value"], fact["reason"], fact["shown_at_s"]) == (False, old, 9)


async def test_what_only_the_demo_said_goes_with_its_clip(db_conn: Conn) -> None:
    vid = await _new(db_conn)
    await _upload(db_conn, vid, "demo1")
    await record.propose_points(db_conn, "demo1", [{"start_s": 9, "what": "Genie answers"}])
    now = await record.get_validation(db_conn, vid, owner=OWNER)
    await store.start(db_conn, vid, owner=OWNER)
    seen = await _says(db_conn, vid, "t1", "We sync tables.", Given(
        "uses_genie", "yes", "Genie answers", now.points[0]["point_id"]))
    assert seen.talk.draft.answers["uses_genie"].at_s == 9
    await record.remove_file(db_conn, vid, "demo1", owner=OWNER)
    after = await store.read(db_conn, vid, owner=OWNER)
    assert "uses_genie" not in after.talk.draft.answers


async def _shows_genie(pool: Any, vid: str) -> None:  # noqa: F811
    now = await record.get_validation(pool, vid, owner=OWNER)
    async with pool.connection() as conn:
        await conn.execute(
            "INSERT INTO codaf.validation_points (point_id, cycle_id, team_id, launched_by, title,"
            " source, file_id, start_s, state, reader_title) SELECT 'p-genie', cycle_id, team_id,"
            " launched_by, 'Genie answers', 'demo', 'demo1', 5, 'confirmed', 'Genie answers'"
            " FROM codaf.validation_cycles WHERE cycle_id = %s", (now.cycle["cycle_id"],))


async def test_it_holds_no_send_and_takes_no_points(pool: Any) -> None:  # noqa: F811
    vid, volumes = await _ready(pool), Volumes()
    await _press(pool, vid, _filled(does=set()))
    await _looked_at(pool)
    before = await record.get_validation(pool, vid, owner=OWNER)
    await _shows_genie(pool, vid)
    now = await record.get_validation(pool, vid, owner=OWNER)
    assert (now.can_send, now.score) == (before.can_send, before.score) and now.can_send
    await _approve(pool, vid)
    await volumes.send(pool, vid)
    assert len(volumes.writes) == 1


async def test_a_package_approved_with_the_third_layout_stays_approved(
    pool: Any,  # noqa: F811
) -> None:
    """The app before this one said nothing about the demo there, and an update ends no approval."""
    vid = await _ready(pool)
    await record.set_fact(pool, vid, "uses_genie", False, "No Genie", owner=OWNER)
    await _looked_at(pool)
    await _shows_genie(pool, vid)
    now = await record.get_validation(pool, vid, owner=OWNER)
    assert "uses_genie" in store.against_a_no(now)
    old, sha256 = package.build_manifest(now, app_version="1.0.0", layout=3)
    assert "start_s" not in json.dumps(old["facts"]) and _go_through(old) == []
    assert package.as_approved(now, old)[1] == sha256
    assert len(_go_through(package.build_manifest(now)[0])) == 1


# --- To 60 --------------------------------------------------------------------------------------


@pytest.mark.parametrize(("track", "shows"), [
    ("connected_isv", {"connected.demo", "connected.oauth.u2m", "connected.guided_setup"}),
    ("built_on", {"built_on.demo", "built_on.core_platform", "built_on.auth.users"}),
    ("delta_sharing", {"delta_sharing.demo"}),
    ("mcpm", {"mcpm.demo"}),
])
async def test_the_card_a_fair_demo_and_one_yes_reach_60(
    partner: Partner, track: str, shows: set[str]
) -> None:
    """A partner with a demo and a diagram who never answers a question by itself: they fill in
    the card, with no talk and no model, and say yes to the list after the demo. The demo shows
    what ``test_reaches_60_through_the_real_routes`` says. Without the card a Connected partner
    gets 11 (``test_a_question_without_an_answer_keeps_its_items_off_the_list``)."""
    world: World = partner.world
    db, vid = world.case.db, partner.browser.vid
    partner.shows = shows
    await partner.upload("demo", "a demo")
    await partner.upload("diagram", "a diagram")
    await world.settle()
    assert await _press(db, vid, _filled(track))
    await partner.confirm_moments()
    await world.settle()
    view = await partner.view()
    assert all(f["value"] is not None for f in view["facts"])
    after = await partner.press()
    assert after["score"] >= 60 and after["can_send"]


# --- What survives a round trip -----------------------------------------------------------------


async def test_a_talk_comes_back_as_it_was(db_conn: Conn) -> None:
    vid = await _new(db_conn)
    answer = Answer("no", "said", "We never", None, None, "2026-12-29T00:00:00+00:00")

    def change(talk: Talk) -> Talk:
        return replace(talk, asked=(Asked("t0", ("uses_genie",)),), draft=replace(
            talk.draft, tip="Show it", answers={"uses_genie": answer}, hints={"uses_sql": "sql"}))

    noted = await store.note(db_conn, vid, change, second_look="not_run", owner=OWNER)
    assert (noted.state, noted.second_look) == ("ready", "not_run")
    assert await store.read(db_conn, vid, owner=OWNER) == noted
    assert noted.talk.draft.answers == {"uses_genie": answer} and noted.tip is None
    await _press(db_conn, vid, Card(description="It syncs", track="mcpm"))
    assert (await store.read(db_conn, vid, owner=OWNER)).tip == "Show it"


@pytest.fixture(autouse=True)
def _no_text_in_the_log(caplog: pytest.LogCaptureFixture) -> Any:
    yield
    assert "never use Genie" not in caplog.text


