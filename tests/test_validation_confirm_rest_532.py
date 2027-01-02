"""Many demo points answered with one press, and taken back with one (#532).

The whole app over the fake volumes of ``test_validation_file_routes_w7.py``.
"""

from __future__ import annotations

from typing import Any

import pytest

from codaf.validation import package, record
from test_validation_file_checks_w7 import SECRETS, mp4
from test_validation_file_routes_w7 import (  # noqa: F401 - fixtures
    OWNER,
    Owner,
    files_api,
    owner,
    pool,
)

CHANGED = (409, "points_changed")


async def _read(owner: Owner, *said: str, name: str = "tour.mp4") -> list[str]:  # noqa: F811
    """A clip whose reader saw these, a second apart: the ids of its points."""
    clip = await owner.checked("demo", name, mp4(
        end=(8 + len(name)).to_bytes(4, "big") + b"free" + name.encode()))
    await record.propose_points(owner.pool, clip, [
        {"start_s": n, "what": what, "evidence": ""} for n, what in enumerate(said)])
    await owner.pool_run("UPDATE codaf.validation_work SET state = 'done' WHERE kind = 'read_demo'")
    return [p["point_id"] for p in (await owner.ok("GET", ""))["points"] if p["file_id"] == clip]


async def _states(owner: Owner) -> dict[str, tuple[str, bool | None]]:  # noqa: F811
    view = await owner.ok("GET", "")
    return {p["title"]: (p["state"], p["answered"]) for p in view["points"]}


def _all(state: str, ids: list[str]) -> dict[str, Any]:
    return {"state": state, "point_ids": ids}


async def _compared(owner: Owner) -> list[str]:  # noqa: F811
    now = await record.get_validation(owner.pool, owner.vid, owner=OWNER)
    return [w["state"] for w in now.work if w["kind"] == "match_evidence"]


async def test_forty_points_are_confirmed_as_one_change_and_taken_back(
    owner: Owner  # noqa: F811
) -> None:
    await owner.ready()
    await owner.pool_run("UPDATE codaf.validation_work SET state = 'done'")
    ids = await _read(owner, *(f"Point {n}" for n in range(40)))
    single, left_out, reworded, *rest = ids
    assert await _compared(owner) == ["ready"]  # at once, whatever is answered (#567)
    await owner.pool_run("UPDATE codaf.validation_work SET state = 'done'")
    await owner.ok("PUT", f"/points/{single}", {"state": "confirmed"})
    assert "ready" not in await _compared(owner)
    await owner.ok("PUT", f"/points/{left_out}", {"state": "dismissed"})
    assert (await _compared(owner)).count("ready") == 1
    await owner.pool_run("UPDATE codaf.validation_work SET state = 'done'")
    view = await owner.ok("PUT", "/points", _all("confirmed", [reworded, *rest, rest[0]]))
    by_id = {p["point_id"]: p for p in view["points"]}
    assert [by_id[i]["state"] for i in ids] == ["confirmed", "dismissed"] + ["confirmed"] * 38
    assert {(by_id[i]["edited"], by_id[i]["read_as"]) for i in rest} == {
        (False, f"Point {n}") for n in range(3, 40)}
    assert "ready" not in await _compared(owner)

    # What was answered by itself since then is no part of what is taken back
    await owner.ok("PUT", f"/points/{reworded}", {"state": "confirmed", "title": "Mine"})
    await owner.ok("PUT", f"/points/{rest[0]}", {"state": "dismissed"})
    view = await owner.ok("PUT", "/points", _all("proposed", [reworded, *rest]))
    by_id = {p["point_id"]: p for p in view["points"]}
    assert [by_id[i]["state"] for i in ids] == [
        "confirmed", "dismissed", "confirmed", "dismissed"] + ["proposed"] * 36
    assert by_id[rest[1]]["read_as"] is None and by_id[rest[1]]["answered"] is False
    row = await _compared(owner)  # for the two that are other ones now, and not for the rest
    assert row.count("ready") == 1
    assert await owner.refused("PUT", "/points", json=_all("proposed", rest)) == CHANGED

    await owner.ok("PUT", "/points", _all("confirmed", rest[1:]))
    assert await _compared(owner) == row


async def test_one_that_was_answered_or_is_gone_stops_them_all(
    owner: Owner  # noqa: F811
) -> None:
    """Nothing is saved then, so the page never has to say which of them were. A "No" from another
    tab stays a no, and what the partner did not see is never confirmed."""
    await owner.ready()
    ids = await _read(owner, "Signs in", "Reads", "Shows a name")
    before = await _states(owner)
    for wrong in ("nope", "p" * 40):
        assert await owner.refused(
            "PUT", "/points", json=_all("confirmed", [*ids, wrong])) == CHANGED
        assert await _states(owner) == before
    await owner.ok("PUT", f"/points/{ids[1]}", {"state": "dismissed"})
    assert await owner.refused("PUT", "/points", json=_all("confirmed", ids)) == CHANGED
    assert await _states(owner) == {**before, "Reads": ("dismissed", True)}
    for body in (_all("confirmed", []), _all("dismissed", ids), _all("confirmed", ["\0"]),
                 {"state": "confirmed"}):
        status, _ = await owner.refused("PUT", "/points", json=body)
        assert status in (404, 422)
    assert await _states(owner) == {**before, "Reads": ("dismissed", True)}


@pytest.mark.parametrize("where", ["what", "evidence", "beside it"])
async def test_a_point_where_a_token_was_seen_needs_its_own_look(
    owner: Owner, where: str  # noqa: F811
) -> None:
    await owner.ready()
    clip = await owner.checked("demo", "tour.mp4", mp4(end=b"\0\0\0\x08free"))
    text = f"Types {SECRETS['databricks_pat']} there"
    plain = {"what": "Signs in", "evidence": "", "start_s": 12.2}
    await record.propose_points(owner.pool, clip, [
        {**plain, "start_s": 3}, plain, {**plain, "start_s": 13},
        {**plain, "start_s": 12.7, "what": "Types it", "evidence": text} if where == "beside it"
        else {**plain, "start_s": 20, where: text},
    ])
    points = [p for p in (await owner.ok("GET", ""))["points"] if p["file_id"] == clip]
    flagged = [p for p in points if p["own_look"]]
    assert [p["start_s"] for p in flagged] == ([12.2, 12.7] if where == "beside it" else [20])
    every = [p["point_id"] for p in points]
    assert await owner.refused("PUT", "/points", json=_all("confirmed", every)) == (
        409, "point_needs_look")
    rest = [p["point_id"] for p in points if not p["own_look"]]
    view = await owner.ok("PUT", "/points", _all("confirmed", rest))
    assert [p["state"] for p in view["points"] if p["own_look"]] == ["proposed"] * len(flagged)
    for p in flagged:  # its own look
        view = await owner.ok("PUT", f"/points/{p['point_id']}", {"state": "confirmed"})
    assert not any(p["own_look"] for p in view["points"])


async def test_a_clip_removed_in_the_same_check_stays_out_of_both(
    owner: Owner  # noqa: F811
) -> None:
    """Another tab still offers to take the confirmation back. A point has no fifth state: one of a
    removed clip is never without an answer, and never confirmed with others."""
    await owner.ready()
    gone, kept = await _read(owner, "a", "b", name="1.mp4"), await _read(owner, "c", name="2.mp4")
    await owner.ok("PUT", "/points", _all("confirmed", [*gone, *kept]))
    clip = next(f["file_id"] for f in await owner.rows() if f["name"] == "1.mp4")
    await owner.ok("DELETE", f"/files/{clip}")
    assert await owner.refused("PUT", "/points", json=_all("proposed", gone)) == CHANGED
    await owner.ok("PUT", "/points", _all("proposed", [*gone, *kept]))
    assert await _states(owner) == {
        "a": ("confirmed", True), "b": ("confirmed", True), "c": ("proposed", False)}
    # A point that is without an answer all the same, as an older version could have left it
    await owner.pool_run("UPDATE codaf.validation_points SET state = 'proposed'")
    assert await owner.refused("PUT", "/points", json=_all("confirmed", gone)) == CHANGED
    await owner.ok("PUT", "/points", _all("confirmed", kept))


async def test_the_page_can_tell_the_points_of_a_removed_clip_apart(
    owner: Owner  # noqa: F811
) -> None:
    """As the package does, in the next check too, with what was never answered as that."""
    await owner.ready()
    yes, no, never = await _read(owner, "Signs in", "Reads", "Shows a name", name="old.mp4")
    await owner.ok("PUT", f"/points/{yes}", {"state": "confirmed"})
    await owner.ok("PUT", f"/points/{no}", {"state": "dismissed"})
    await owner.ok("POST", "/points", {"title": "By hand"})
    await _read(owner, "Lists")
    old = next(f["file_id"] for f in await owner.rows() if f["name"] == "old.mp4")
    await owner.ok("DELETE", f"/files/{old}")
    assert await owner.refused("PUT", "/points", json=_all("confirmed", [never])) == CHANGED
    said = {
        "Signs in": (True, "confirmed", True), "Reads": (True, "dismissed", True),
        "Shows a name": (True, "dismissed", False), "By hand": (False, "confirmed", True),
        "Lists": (False, "proposed", False),
    }

    def rows(view: Any) -> dict[str, Any]:
        return {p["title"]: (p["clip_withdrawn"], p["state"], p["answered"])
                for p in view["points"]}

    assert rows(await owner.ok("GET", "")) == said
    view = await owner.ok("POST", "/cycles")
    assert rows(view) == said
    now = await record.get_validation(owner.pool, owner.vid, owner=OWNER)
    sent = package.build_manifest(now)[0]
    assert {p["title"]: p["clip_withdrawn"] for p in sent["points"]} == {
        "Signs in": True, "By hand": False}
    assert [(p["read_as"], p["answered"]) for p in sent["left_out_points"]] == [
        ("Reads", True), ("Shows a name", False)]
