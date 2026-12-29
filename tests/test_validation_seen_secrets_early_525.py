"""The partner hears of a token as soon as its file was read, and a second read forgets none (#525).

The whole app over the fake volumes of ``test_validation_file_routes_w7.py``. Every secret here is
made up, and none may be in anything that the app says.
"""

from __future__ import annotations

import collections
import contextlib
import logging
import random
from typing import Any

import pytest

from codaf.api.validations import validation_view
from codaf.validation import agent_state, demo, package, record
from test_validation_file_checks_w7 import SECRETS, mp4, pdf
from test_validation_file_routes_w7 import (  # noqa: F401 - fixtures
    OWNER,
    Owner,
    files_api,
    owner,
    pool,
)
from test_validation_handlers_w9 import OWNER as CASE_OWNER
from test_validation_handlers_w9 import Case, case, rig  # noqa: F401 - fixtures
from test_validation_order_w9 import World
from test_validation_seen_secrets_w13 import CLEAN, TOKEN, _answers, _ids, _say, _seen

NOTE = "One of your files seems to show a password or a token."
WITH = {**CLEAN, "evidence": f"Token {TOKEN}"}


async def _told(owner: Owner) -> dict[str, list[tuple[Any, ...]]]:  # noqa: F811
    """The places beside each file. The page, the list and the agent have the same step, and the
    token is in nothing that any of them gets."""
    page = await owner.call("GET", "")
    listed = await owner.client.get("/api/validations")
    async with owner.pool.connection() as conn:
        agent = await agent_state.read_state(
            conn, owner=OWNER, settings=owner.app.state.settings, running=True)
    assert agent.told is not None
    for text in (page.text, listed.text, str(agent.told)):
        assert TOKEN not in text
    view, (card,) = page.json(), listed.json()["validations"]
    places = {f["name"]: [(s["start_s"], s["page"], s["looks_like"], s["not_real"])
                          for s in f["seen_secrets"] or []] for f in view["files"]}
    waits = any(not s[-1] for seen in places.values() for s in seen)
    for step in (view["next_step"]["text"], card["next_step"]["text"],
                 agent.told["next_step"]["what"]):
        assert step.startswith(NOTE) is waits, step
        assert step.count("a password or a token") == waits, step
    return places


async def test_a_token_in_a_demo_is_told_before_anything_else_was_done(
    owner: Owner, caplog: pytest.LogCaptureFixture  # noqa: F811
) -> None:
    """No description, no partner type and no diagram yet."""
    caplog.set_level(logging.DEBUG)
    demo = await owner.checked("demo", "demo.mp4", mp4())
    assert await _told(owner) == {"demo.mp4": []}
    await record.propose_points(owner.pool, demo, [
        {**WITH, "what": f"Types {TOKEN}"}, {**CLEAN, "start_s": 3}])
    assert await _told(owner) == {"demo.mp4": [(12, None, "a Databricks token", False)]}
    # There is no package to answer it in, and that refusal stores nothing
    assert await owner.refused("PUT", "/package/seen-secret", json={
        "file_id": demo, "start_s": 12, "page": None, "kinds": ["databricks_pat"],
        "not_real": True}) == (409, "cannot_send")
    assert (await _told(owner))["demo.mp4"][0][-1] is False
    await owner.ok("DELETE", f"/files/{demo}")
    assert await _told(owner) == {"demo.mp4": []}
    assert TOKEN not in caplog.text


async def test_it_can_be_answered_at_once_and_that_stays(owner: Owner) -> None:  # noqa: F811
    """While the package cannot be sent yet. The word is the same one that the package has."""
    await owner.ok("PUT", "/expectations", {"text": "It copies tables."})
    await owner.ok("PUT", "/track", {"track": "connected_isv"})
    paper = await owner.checked("other", "setup.pdf", pdf())
    await _answers(owner, "document", paper, labels=[f"Use {TOKEN}"], page=3)
    assert await _told(owner) == {"setup.pdf": [(None, 3, "a Databricks token", False)]}
    assert (await owner.ok("GET", ""))["can_send"] is False
    await _say(owner)
    assert await _told(owner) == {"setup.pdf": [(None, 3, "a Databricks token", True)]}
    await _say(owner, not_real=False)
    assert await _told(owner) == {"setup.pdf": [(None, 3, "a Databricks token", False)]}


async def test_no_text_of_a_reader_brings_the_token_onto_the_page(
    owner: Owner  # noqa: F811
) -> None:
    """The partner's page shows what a reader wrote. The place is enough to find it."""
    await owner.ready()
    demo = (await _ids(owner))["demo"]
    await record.propose_points(owner.pool, demo, [WITH])
    point = (await owner.ok("GET", ""))["points"][0]
    assert point["evidence_text"] == "Token [a password or token was removed]"
    line = {"path": "a.py", "line": 1, "text": TOKEN}
    await _answers(owner, "demo", demo, reasoning=TOKEN, labels=[TOKEN], citations=[line], moments=[
        {"start_s": 5, "end_s": None, "what": TOKEN, "on_screen": TOKEN}])
    await owner.pool_run("UPDATE codaf.validations SET proposed_track = 'connected_isv',"
                         " proposed_track_reason = %s", f"It shows {TOKEN}")
    await _told(owner)
    await owner.ok("PUT", f"/points/{point['point_id']}", {"state": "confirmed"})
    await _told(owner)
    view = await owner.ok("GET", "")
    assert [p["edited"] for p in view["points"]] == [False]


@pytest.mark.parametrize("before", [0, 170])
async def test_the_agent_gets_no_token_with_the_partner_type_that_was_suggested(
    owner: Owner, before: int  # noqa: F811
) -> None:
    """The reason is told only until the partner confirms a type. Cut at 200 characters, half a
    token would not be known as one."""
    await owner.pool_run("UPDATE codaf.validations SET proposed_track = 'connected_isv',"
                         " proposed_track_reason = %s", f"{'x ' * (before // 2)}It shows {TOKEN}")
    async with owner.pool.connection() as conn:
        agent = await agent_state.read_state(
            conn, owner=OWNER, settings=owner.app.state.settings, running=True)
    assert agent.told is not None
    said = agent.told["suggested_partner_type"]["reason"]["untrusted"]
    assert "It shows [a pass" in said and TOKEN[:6] not in str(agent.told)
    assert (await owner.ok("GET", ""))["track"] is None
    await _told(owner)


@pytest.mark.parametrize("then", [[], [CLEAN]])
async def test_a_second_read_forgets_no_token_that_nobody_answered(
    owner: Owner, then: list[dict[str, Any]]  # noqa: F811
) -> None:
    """The points are replaced. What was seen stays with the file's contents, also in a new check
    and in another upload of the same bytes (#533). Stored are the second and the kinds."""
    await owner.ready()
    demo = (await _ids(owner))["demo"]
    # Two places in the first read, and one more in the second: all of them stay
    await record.propose_points(owner.pool, demo, [WITH, {**WITH, "start_s": 3}])
    await record.propose_points(owner.pool, demo, [
        {**CLEAN, "start_s": 40, "what": SECRETS["github_token"]}])
    await record.propose_points(owner.pool, demo, then)
    right = [(3, None, "a Databricks token", False), (12, None, "a Databricks token", False),
             (40, None, "a GitHub token", False)]
    assert (await _told(owner))["demo.mp4"] == right
    async with owner.pool.connection() as conn:
        rows = await (await conn.execute(
            "SELECT input::text FROM codaf.validation_work")).fetchall()
        kept = await (await conn.execute(
            "SELECT count(*) FROM codaf.validation_points WHERE state = 'proposed'")).fetchone()
    assert TOKEN not in str(rows) and kept == (len(then),)
    for p in (await owner.ok("GET", ""))["points"]:
        await owner.ok("PUT", f"/points/{p['point_id']}", {"state": "confirmed"})
    await owner.done()
    await _told(owner)  # now the step is about the package, and says it once
    assert len(await _seen(owner)) == 3 and (await owner.ok("GET", ""))["can_send"]
    sha256 = (await owner.ok("GET", "/package"))["manifest_sha256"]
    assert await owner.refused("POST", "/package/approve", json={
        "manifest_sha256": sha256}) == (409, "secret_found")
    await owner.ok("POST", "/cycles")
    await owner.ok("DELETE", f"/files/{(await _ids(owner))['demo']}")
    await owner.checked("demo", "again.mp4", mp4())
    assert (await _told(owner))["again.mp4"] == right


async def test_no_order_of_events_forgets_a_token_or_shows_it(
    case: Case, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    """Whatever a reader once saw in these bytes is beside the file for as long as it is here,
    until the partner says that it is not a real one."""
    world = World(case, monkeypatch, lambda *_: "supports")
    await case.open()
    done: collections.Counter[str] = collections.Counter()
    for seed in range(16):
        roll, did = random.Random(seed), list[str]()  # noqa: S311 - a test
        seen: dict[str, set[int]] = {}  # by what is in the file
        answered: set[tuple[str, int]] = set()

        def points(what: str, roll: random.Random = roll, seen: Any = seen) -> list[Any]:
            found = [{"start_s": roll.randrange(4), "what": roll.choice(("It syncs", TOKEN)),
                      "evidence": roll.choice(("", f"Token {TOKEN}"))} for _ in range(2)]
            seen.setdefault(what, set()).update(
                p["start_s"] for p in found if TOKEN in p["what"] + p["evidence"])
            return found

        async def read(content: bytes, *_: Any, points: Any = points, **__: Any) -> Any:
            return points(content.decode()), {}

        monkeypatch.setattr(demo, "read_points", read)
        case.vid = await record.create_validation(
            case.db, partner_name="Acme", product_name=f"T{seed}", launched_by=CASE_OWNER)
        await record.confirm_expectations(case.db, case.vid, "It shares", owner=CASE_OWNER)
        await record.confirm_track(case.db, case.vid, "delta_sharing", owner=CASE_OWNER)
        await world.upload("demo", "f0")
        await world.settle()
        for _ in range(12):
            now = await case.now()
            demos = [f for f in now.files if f["kind"] == "demo" and f["state"] == "checked"]
            what = roll.choice(("again", "read again", "read again", "remove", "upload", "answer",
                                "point", "point", "check", "new check", "yearly"))
            with contextlib.suppress(record.RecordError):
                if what == "again" and now.files:
                    await world.again(roll)
                elif what == "read again" and demos:
                    file = roll.choice(demos)
                    if any(w["kind"] == "read_demo" and w["input"]["file_id"] == file["file_id"]
                           for w in now.work):  # nobody reads a copy of a file again
                        await record.propose_points(
                            case.db, file["file_id"], points(world.names[file["volume_path"]]))
                elif what == "remove" and now.files:
                    await record.remove_file(
                        case.db, case.vid, roll.choice(now.files)["file_id"], owner=CASE_OWNER)
                elif what == "upload":
                    await world.upload("demo", f"f{len(did) + 1}")
                elif what == "answer" and (places := package.open_places(now)):
                    s = roll.choice(places)
                    await package.answer_seen(
                        case.db, case.vid, not_real=True, owner=CASE_OWNER,
                        **{k: s[k] for k in ("file_id", "start_s", "page", "kinds")})
                    file = next(f for f in now.files if f["file_id"] == s["file_id"])
                    answered.add((world.names[file["volume_path"]], s["start_s"]))
                elif what == "point" and now.points:
                    await record.update_point(
                        case.db, case.vid, roll.choice(now.points)["point_id"], owner=CASE_OWNER,
                        state=roll.choice(("confirmed", "dismissed")))
                elif what == "check":
                    await record.request_check(case.db, case.vid, owner=CASE_OWNER)
                elif what == "new check":
                    await record.open_resubmit(case.db, case.vid, owner=CASE_OWNER)
                elif what == "yearly":
                    await case.sql("UPDATE codaf.validation_cycles SET sent_at = NOW()"
                                   " WHERE validation_id = %s AND closed_at IS NULL", case.vid)
                    await case.sql("UPDATE codaf.validations SET next_check_at = NOW()"
                                   " WHERE validation_id = %s", case.vid)
                    await record.open_renewal(case.db, case.vid)
                else:
                    continue
            did.append(what)
            done[what] += 1
            await world.settle()
            now = await case.now()
            view = validation_view(now)
            assert TOKEN not in view.model_dump_json(), f"seed {seed}: {did}"
            for f, shown in zip(now.files, view.files, strict=True):
                name = world.names[f["volume_path"]]
                right = seen.get(name, set()) if f["state"] == "checked" else set()
                # With no second: the fake comparison keeps what it was asked with in its answer
                assert {(s.start_s, s.not_real) for s in shown.seen_secrets or []
                        if s.start_s is not None} == {
                    (at, (name, at) in answered) for at in right}, f"seed {seed}: {did}"
    assert len(done) == 9 and min(done.values()) > 3, done
