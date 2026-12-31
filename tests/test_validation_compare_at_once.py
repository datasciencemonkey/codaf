"""The demo is compared as soon as it was read (#567). Its moments may stay without an answer.

Real Postgres, the real runner and handlers, and readers that count how often a model is asked.
"""

from __future__ import annotations

import json
from dataclasses import replace
from typing import Any

import pytest

from codaf.api.validations import _manifest_view, stage_and_next_step, validation_view
from codaf.validation import agent_state, compared, demo, package, readable, record
from codaf.validation.runner import _demo_to_come
from test_validation_file_checks_w7 import SECRETS
from test_validation_handlers_w9 import OWNER, Case, case, rig  # noqa: F401 - fixtures
from test_validation_order_w9 import World

NOT_ANSWERED = "Seen by the app. The partner did not say anything about it."


class Seen(World):
    """A demo with three moments. It also counts the suggestions for a partner type."""

    def __init__(self, case: Case, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
        super().__init__(case, monkeypatch, lambda item, read: "supports")
        self.suggested = 0
        self.seen: list[dict[str, Any]] = [
            {"start_s": n, "what": what, "evidence": ""}
            for n, what in enumerate(("Signs in to Sync", "Reads", "Shows a name"), 1)]

        async def points(*_: Any, **__: Any) -> Any:
            self.reads += 1
            return self.seen, {}

        async def track(*_: Any, **__: Any) -> Any:
            self.suggested += 1
            return "delta_sharing", "It shares"

        monkeypatch.setattr(demo, "read_points", points)
        monkeypatch.setattr(demo, "propose_track", track)

    @property
    def asked(self) -> tuple[int, int, int]:
        return self.calls, self.reads, self.suggested

    async def answer_point(self, nth: int, **answer: Any) -> None:
        point = (await self.case.now()).points[nth]
        await record.update_point(
            self.case.db, self.case.vid, point["point_id"],
            **{"state": "confirmed", **answer}, owner=OWNER)
        await self.settle()

    async def answer_all(self, state: Any) -> None:
        ids = [p["point_id"] for p in (await self.case.now()).points]
        await record.answer_points(
            self.case.db, self.case.vid, point_ids=ids, state=state, owner=OWNER)
        await self.settle()

    async def rows(self) -> int:
        return len(await self.case.sql("SELECT 1 FROM codaf.validation_work"))

    async def before_the_update(self, clip: str, *, confirmed: int) -> None:
        """The rows as the version before stored them: that many moments answered, and with one
        still open nothing of the clip compared and no type suggested."""
        now = await self.case.now()
        for p in now.points[:confirmed]:
            await self.case.sql(
                "UPDATE codaf.validation_points SET state = 'confirmed', reader_title = title,"
                " reader_detail = detail WHERE point_id = %s", p["point_id"])
        if confirmed < len(now.points):
            await self.case.sql("DELETE FROM codaf.validation_observations WHERE subject = %s",
                                clip)
            await self.case.sql("DELETE FROM codaf.validation_work WHERE kind = 'match_evidence'")
        await self.case.sql(
            "UPDATE codaf.validation_work SET input = input - 'asked_with'"
            " WHERE kind = 'propose_track'")


@pytest.fixture
async def world(case: Case, monkeypatch: pytest.MonkeyPatch) -> Seen:  # noqa: F811
    world = Seen(case, monkeypatch)
    await case.open("delta_sharing")
    await record.confirm_expectations(case.db, case.vid, "It shares", owner=OWNER)
    return world


def _step(now: record.Snapshot) -> tuple[str, str]:
    stage, step = stage_and_next_step(now)
    return stage, step.code


# --- What starts, and what does not ---------------------------------------------------------------


async def test_an_unanswered_moment_holds_nothing(world: Seen) -> None:
    await world.upload("demo", "clip")
    await world.upload("diagram", "plan")
    await world.settle()
    now = await world.check()
    assert {p["state"] for p in now.points} == {"proposed"} and world.calls > 0
    assert not [m for m in compared.not_compared(now) if m["source"] == "demo"]
    assert (now.can_send, now.stops, _step(now)) == (True, [], ("review", "review_package"))
    assert not _demo_to_come(now)


async def test_the_partner_type_is_suggested_once_the_demo_is_read(
    case: Case, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    world = Seen(case, monkeypatch)
    await case.open(None)
    await record.confirm_expectations(case.db, case.vid, "It shares", owner=OWNER)
    await world.upload("demo", "clip")
    await world.upload("diagram", "plan")
    await world.settle()
    now = await case.now()
    assert (now.validation["proposed_track"], world.suggested) == ("delta_sharing", 1)
    assert _step(now) == ("show", "confirm_track")
    # An answer that changes no word is no reason to ask for another suggestion
    await world.answer_point(0)
    await world.answer_all("proposed")
    await world.answer_all("confirmed")
    assert world.suggested == 1
    # Nor is the same demo once more
    (clip,) = [f["file_id"] for f in (await case.now()).files if f["kind"] == "demo"]
    await record.remove_file(case.db, case.vid, clip, owner=OWNER)
    await world.upload("demo", "clip", "again")
    await world.settle()
    assert (world.suggested, world.reads) == (1, 1)
    await world.answer_point(1, title="Writes")
    assert world.suggested == 2
    await record.confirm_track(case.db, case.vid, "delta_sharing", owner=OWNER)
    await world.settle()
    await world.check()


async def test_confirming_as_it_stands_compares_nothing_again(world: Seen) -> None:
    clip = await world.upload("demo", "clip")
    await world.settle()
    asked, rows = world.asked, await world.rows()
    await world.answer_point(0)
    await world.answer_all("proposed")
    await world.answer_all("confirmed")
    assert (world.asked, await world.rows()) == (asked, rows)
    await world.check()
    # Nor what a reader could not answer, or what another version of it would be asked otherwise:
    # that is for "Check again"
    await world.case.sql("UPDATE codaf.validation_observations SET observation = 'unusable'"
                         " WHERE subject = %s", clip)
    await world.answer_all("proposed")
    await world.answer_all("confirmed")
    assert (world.asked, await world.rows()) == (asked, rows)


async def test_confirming_while_it_is_compared_asks_nothing_twice(world: Seen) -> None:
    async def confirms(item: str, read: str) -> None:
        world.during = None
        ids = [p["point_id"] for p in (await world.case.now()).points]
        await record.answer_points(
            world.case.db, world.case.vid, point_ids=ids, state="confirmed", owner=OWNER)

    world.during = confirms
    await world.upload("demo", "clip")
    await world.settle()
    now = await world.check()
    (row,) = [w for w in now.work if w["kind"] == "match_evidence"]
    assert world.calls == len(row["input"]["item_ids"]) and "again" not in row["input"]


@pytest.mark.parametrize("change", [
    {"state": "dismissed"}, {"title": "Writes"}, {"state": "dismissed", "back": True}])
async def test_other_words_or_one_left_out_are_compared_again(
    world: Seen, change: dict[str, Any]
) -> None:
    await world.upload("demo", "clip")
    await world.settle()
    calls, back = world.calls, change.get("back")
    await world.answer_point(1, **{k: v for k, v in change.items() if k != "back"})
    assert world.calls == 2 * calls
    if back:  # what was found meanwhile was about other moments
        await world.answer_point(1)
        assert world.calls == 3 * calls
    await world.check()


async def test_the_same_demo_twice_is_compared_once(world: Seen) -> None:
    """Also when nothing was answered in between, and a new check asks nothing again either."""
    clip = await world.upload("demo", "clip")
    await world.settle()
    asked = world.asked
    await record.remove_file(world.case.db, world.case.vid, clip, owner=OWNER)
    await world.upload("demo", "clip", "again")
    await world.settle()
    now = await world.check()
    assert world.asked == asked and {p["state"] for p in now.points} == {"proposed"}
    await record.open_resubmit(world.case.db, world.case.vid, owner=OWNER)
    await world.settle()
    now = await world.check()
    assert world.asked == asked and {p["state"] for p in now.points} == {"proposed"}
    await world.answer_all("confirmed")
    assert world.asked == asked


async def test_confirming_in_a_new_check_asks_no_other_reader(
    world: Seen, monkeypatch: pytest.MonkeyPatch
) -> None:
    """That check has the answers and no comparison of its own, and the app was updated since."""
    await world.upload("demo", "clip")
    await world.settle()
    asked = world.asked
    monkeypatch.setattr(compared, "READER_VERSION", 99)
    await record.open_resubmit(world.case.db, world.case.vid, owner=OWNER)
    await world.settle()
    assert not [w for w in (await world.case.now()).work if w["kind"] == "match_evidence"]
    await world.answer_all("confirmed")
    assert world.asked == asked


async def test_a_demo_that_came_back_as_a_demo_is_not_compared_twice(world: Seen) -> None:
    """It was another file first, so it was compared with no moments. Those it gets now are no new
    question (#533), whether they are answered or not."""
    clip = await world.upload("clip", "clip")
    await world.settle()
    calls = world.calls
    await record.remove_file(world.case.db, world.case.vid, clip, owner=OWNER)
    await world.upload("demo", "clip", "again")
    await world.settle()
    assert (world.calls, world.reads) == (calls, 1)
    await world.answer_all("confirmed")
    assert world.calls == calls
    await world.answer_point(0, state="dismissed")
    assert world.calls == 2 * calls


# --- The name of the product ----------------------------------------------------------------------


async def test_another_product_in_the_recording_is_still_asked_about(world: Seen) -> None:
    """The question stood at the step that is gone. Any answer about a moment ends it."""
    for point in world.seen:
        point["what"] = "Signs in"
    await world.upload("demo", "clip")
    await world.upload("diagram", "plan")
    await world.settle()
    now = await world.case.now()
    said = "The name of your product was not found"
    assert _step(now) == ("review", "review_package") and now.can_send
    assert said in stage_and_next_step(now)[1].text
    await world.answer_point(0)
    assert said not in stage_and_next_step(await world.case.now())[1].text
    await world.case.sql("UPDATE codaf.validation_points SET state = 'proposed'")
    no_type = replace(await world.case.now(), stops=["track_not_confirmed"])
    _, step = stage_and_next_step(no_type)
    assert step.code == "confirm_track" and said in step.text


# --- An update meets a validation that exists -----------------------------------------------------


async def test_an_update_asks_nothing_where_every_moment_is_answered(world: Seen) -> None:
    clip = await world.upload("demo", "clip")
    await world.upload("diagram", "plan")
    await world.settle()
    await world.before_the_update(clip, confirmed=3)
    now = await world.case.now()
    # As the version before wrote them: the confirmed moments, by their time and words
    own = compared._sha([[p["start_s"], p["detail"] or p["title"]] for p in now.points])
    asked_with = {o["evidence"]["asked_with"] for o in now.observations if o["subject"] == clip}
    assert {a.partition(":")[0] for a in asked_with} == {own}
    assert asked_with == {compared.asked_with(now, "demo", clip)}
    manifest, sha256 = package.build_manifest(now, layout=4)  # approved with the version before
    asked, rows = world.asked, await world.rows()
    world.case.rig.runners[0].kick("test")
    await world.settle()
    assert (world.asked, await world.rows()) == (asked, rows)
    now = await world.case.now()
    assert package.as_approved(now, manifest) == (manifest, sha256)
    assert compared.not_compared(now) == [
        m for m in compared.not_compared(now) if m["source"] == "log"]
    assert "Your words changed" not in stage_and_next_step(now)[1].text


@pytest.mark.parametrize("then", ["check again", "confirm one", "confirm all"])
async def test_an_update_with_moments_still_open(world: Seen, then: str) -> None:
    """Nothing starts by itself, and nothing is lost: the review says that the demo was not
    compared, and the next press on Check, or an answer about a moment, compares it."""
    clip = await world.upload("demo", "clip")
    await world.upload("diagram", "plan")
    await world.settle()
    in_all = world.calls
    await world.before_the_update(clip, confirmed=1)
    world.calls = 0
    await world.settle()
    now = await world.case.now()
    assert world.calls == 0 and _demo_to_come(now)
    assert _step(now) == ("review", "review_package")
    assert "You can check again, or go on." in stage_and_next_step(now)[1].text
    if then == "check again":
        await record.request_check(world.case.db, world.case.vid, owner=OWNER)
        await world.settle()
    elif then == "confirm one":
        await world.answer_point(1)
    else:
        ids = [p["point_id"] for p in now.points if p["state"] == "proposed"]
        await record.answer_points(
            world.case.db, world.case.vid, point_ids=ids, state="confirmed", owner=OWNER)
        await world.settle()
    assert 0 < world.calls <= in_all
    await world.check()


async def test_an_approval_with_open_moments_stands_after_the_update(world: Seen) -> None:
    """The routes allowed it, though no screen did. That package said nothing of the moments."""
    clip = await world.upload("demo", "clip")
    await world.upload("diagram", "plan")
    await world.settle()
    await world.before_the_update(clip, confirmed=1)
    now = await world.case.now()
    approved, sha256 = package.build_manifest(now, layout=4)
    assert "points_not_answered" not in approved
    assert package.as_approved(now, approved) == (approved, sha256)
    assert package.build_manifest(now)[1] != sha256


# --- What the package and the agent say -----------------------------------------------------------


async def test_it_is_never_shown_as_the_partners_word(world: Seen) -> None:
    world.seen[2]["what"] = "Shows " + "a very long name " * 20
    clip = await world.upload("demo", "clip")
    await world.settle()
    await world.answer_point(0)
    await world.answer_point(1, state="dismissed")
    now = await world.case.now()
    manifest, _ = package.build_manifest(now)
    long = world.seen[2]["what"].strip()
    assert [p["title"] for p in manifest["points"]] == ["Signs in to Sync"]
    assert [p["read_as"] for p in manifest["left_out_points"]] == ["Reads"]
    assert manifest["points_not_answered"] == [{"read_as": long, "file_id": clip, "start_s": 3.0}]
    shown = _manifest_view(manifest).points_not_answered
    assert shown is not None and [p.model_dump() for p in shown] == manifest["points_not_answered"]

    pages = package.pages_of(manifest)
    assert pages is not None and manifest["pages"]["layout"] == 5
    page = pages[readable.EVIDENCE_PAGE]
    confirmed, _, after = page.partition("Points that the partner did not answer")
    assert after.count(NOT_ANSWERED) == 1 and long not in confirmed
    assert readable.READER in after.partition(long)[2].partition(NOT_ANSWERED)[0]
    lines = [line for row in package.summary_of(manifest) or ()
             if row["title"] == "Other demo points" for line in row["lines"]]
    told = " ".join("".join(p["text"] for p in line["parts"]) for line in lines)
    assert "1 that the app saw and the partner did not say anything about, at 0:03 in" in told

    told_agent = agent_state._in_full(
        now, False, running=True, host="", is_news=lambda *_: False)["points_in_the_demo"]
    assert told_agent == {"seen_and_need_no_answer": 1, "confirmed": 1}
    # Only when there are any, so that every other package is what it was
    await world.answer_point(2)
    assert "points_not_answered" not in package.build_manifest(await world.case.now())[0]
    assert _manifest_view(package.build_manifest(
        await world.case.now())[0]).points_not_answered is None


async def test_an_answer_after_the_approval_is_named_as_the_partners_change(world: Seen) -> None:
    await world.upload("demo", "clip")
    await world.settle()
    approved, _ = package.build_manifest(await world.case.now())
    await world.answer_all("confirmed")
    now, _ = package.build_manifest(await world.case.now())
    changed = {c["field"]: c["by_update"] for c in package.changes(approved, now)}
    assert changed == {"points": False, "points_not_answered": False}
    # Words that the app hides since then are no change by the partner (#510)
    token = f"Types {SECRETS['databricks_pat']} there"
    seen = [{**approved["points_not_answered"][0], "read_as": token}]
    hidden = {**approved, "points_not_answered": package._hides(seen)}
    assert package.changes({**approved, "points_not_answered": seen}, hidden) == [
        {"field": "points_not_answered", "hides_secret": True, "by_update": True}]


async def test_a_withdrawn_clip_has_no_unanswered_moments(world: Seen) -> None:
    clip = await world.upload("demo", "clip")
    await world.settle()
    await record.remove_file(world.case.db, world.case.vid, clip, owner=OWNER)
    manifest, _ = package.build_manifest(await world.case.now())
    assert "points_not_answered" not in manifest and manifest["left_out_points"] == []


async def test_only_moments_of_a_clip_in_the_package_are_named(world: Seen) -> None:
    """Whatever the state of a moment is: its file has to be one that is sent."""
    await world.upload("demo", "clip")
    await world.settle()
    await world.case.sql("UPDATE codaf.validation_files SET state = 'removed'")
    now = await world.case.now()
    assert {p["state"] for p in now.points} == {"proposed"}
    assert "points_not_answered" not in package.build_manifest(now)[0]


async def test_a_moment_with_a_token_is_masked_and_still_stops_the_package(world: Seen) -> None:
    token = SECRETS["databricks_pat"]
    world.seen[1]["what"] = f"Types {token} there"
    clip = await world.upload("demo", "clip")
    await world.upload("diagram", "plan")
    await world.settle()
    now = await world.case.now()
    manifest, _ = package.build_manifest(now)
    assert len(manifest["points_not_answered"]) == 3
    assert token not in json.dumps(manifest) + "".join((package.pages_of(manifest) or {}).values())
    assert token not in validation_view(now).model_dump_json()
    package.refuse_secrets(manifest, now)  # masked, so nothing in the text stops it
    assert (clip, 2) in {  # what is in the file does
        (place["file_id"], place["start_s"]) for place in package.open_places(now)}
    with pytest.raises(package.SecretSeen):
        package.refuse_seen(now)
    assert stage_and_next_step(now)[1].text.startswith("One of your files seems to show")
    # What the model is asked with has no token either
    given = demo._as_given(compared.moments_that_count(now, clip))
    assert token not in given and "Types" in given


async def test_a_dismissed_moment_is_no_longer_given_to_the_reader(world: Seen) -> None:
    clip = await world.upload("demo", "clip")
    await world.settle()
    await world.answer_point(1, state="dismissed")
    now = await world.case.now()
    assert [p["what"] for p in compared.moments_that_count(now, clip)] == [
        "Signs in to Sync", "Shows a name"]


# --- Back from "left out" -----------------------------------------------------------------------


async def _put_back(world: Seen, nth: int) -> dict[str, Any]:
    point = (await world.case.now()).points[nth]
    await record.put_back_point(world.case.db, world.case.vid, point["point_id"], owner=OWNER)
    await world.settle()
    return (await world.case.now()).points[nth]


async def test_a_moment_without_an_answer_comes_back_without_one(world: Seen) -> None:
    """Left out and put back: no answer again, in the reader's words, and compared again. Never a
    yes that nobody gave, and nothing that the page has to remember (#567)."""
    clip = await world.upload("demo", "clip")
    await world.settle()
    once = world.calls
    await world.answer_point(1, state="dismissed")
    back = await _put_back(world, 1)
    assert (back["state"], back["title"], back["reader_title"]) == ("proposed", "Reads", None)
    assert world.calls == 3 * once  # it counts again, so the clip is compared again
    manifest, _ = package.build_manifest(await world.case.now())
    assert [p["read_as"] for p in manifest["points_not_answered"]] == [
        "Signs in to Sync", "Reads", "Shows a name"]
    assert manifest["points_not_answered"][1]["file_id"] == clip


async def test_the_partners_own_words_come_back_as_theirs(world: Seen) -> None:
    """Other words, left out, put back: their answer again, with both texts, and never shown as
    something the partner did not say anything about."""
    await world.upload("demo", "clip")
    await world.settle()
    await world.answer_point(0, title="Signs in with OAuth")
    await world.answer_point(0, state="dismissed")
    back = await _put_back(world, 0)
    assert (back["state"], back["title"], back["reader_title"]) == (
        "confirmed", "Signs in with OAuth", "Signs in to Sync")
    manifest, _ = package.build_manifest(await world.case.now())
    told = [(p["title"], p["edited"]) for p in manifest["points"]]
    assert told == [("Signs in with OAuth", True)]
    assert "Signs in to Sync" not in [p["read_as"] for p in manifest["points_not_answered"]]


async def test_a_plain_yes_comes_back_as_no_answer(world: Seen) -> None:
    """The record cannot tell a plain yes that was left out from a moment without an answer that
    was left out. So it comes back without an answer: the partner can say yes again, and nothing
    is said in their name."""
    await world.upload("demo", "clip")
    await world.settle()
    await world.answer_point(2)
    await world.answer_point(2, state="dismissed")
    back = await _put_back(world, 2)
    assert (back["state"], back["title"], back["reader_title"]) == (
        "proposed", "Shows a name", None)


async def test_a_point_the_partner_added_is_theirs_again(world: Seen) -> None:
    await world.upload("demo", "clip")
    await world.settle()
    await record.add_point(world.case.db, world.case.vid, title="Exports a report", owner=OWNER)
    nth = len((await world.case.now()).points) - 1
    await world.answer_point(nth, state="dismissed")
    back = await _put_back(world, nth)
    assert (back["state"], back["title"]) == ("confirmed", "Exports a report")


async def test_a_point_the_partner_added_to_a_removed_clip_is_not_put_back(world: Seen) -> None:
    """Of a removed clip nothing is confirmed any more, also what the partner added to it."""
    clip = await world.upload("demo", "clip")
    await world.settle()
    point = await record.add_point(world.case.db, world.case.vid, title="Exports a report",
                                   file_id=clip, start_s=5, owner=OWNER)
    await record.update_point(world.case.db, world.case.vid, point, state="dismissed",
                              owner=OWNER)
    await world.case.sql(
        "UPDATE codaf.validation_files SET state = 'removed' WHERE file_id = %s", clip)
    with pytest.raises(record.RecordError, match="points_changed"):
        await record.put_back_point(world.case.db, world.case.vid, point, owner=OWNER)


@pytest.mark.parametrize("then", ["no_answer", "confirmed", "clip_removed", "before_213"])
async def test_only_what_is_left_out_comes_back(world: Seen, then: str) -> None:
    """Nothing else is put back. A moment left out before the reader's words were kept (#213)
    could have the partner's words or the reader's, so it is not put back in either's name."""
    clip = await world.upload("demo", "clip")
    await world.settle()
    if then == "confirmed":
        await world.answer_point(0)
    elif then != "no_answer":
        await world.answer_point(0, state="dismissed")
    if then == "clip_removed":
        await world.case.sql(
            "UPDATE codaf.validation_files SET state = 'removed' WHERE file_id = %s", clip)
    if then == "before_213":
        await world.case.sql(
            "UPDATE codaf.validation_points SET reader_title = NULL, reader_detail = NULL")
    before = (await world.case.now()).points[0]
    with pytest.raises(record.RecordError, match="points_changed"):
        await record.put_back_point(world.case.db, world.case.vid, before["point_id"], owner=OWNER)
    assert (await world.case.now()).points[0]["state"] == before["state"]


async def test_put_back_while_the_leave_out_is_compared_needs_no_check_again(world: Seen) -> None:
    """Undo right after "That's not right" lands while the clip is compared without the moment.
    What that comparison finds is about other moments, so the clip is compared once more after
    it: nobody has to press Check again (#567)."""
    await world.upload("demo", "clip")
    await world.settle()
    point = (await world.case.now()).points[1]
    await record.update_point(
        world.case.db, world.case.vid, point["point_id"], state="dismissed", owner=OWNER)

    async def back(item: str, read: str) -> None:
        world.during = None
        await record.put_back_point(world.case.db, world.case.vid, point["point_id"], owner=OWNER)

    world.during = back
    await world.settle()
    now = await world.check()
    assert now.points[1]["state"] == "proposed"
    assert not [m for m in compared.not_compared(now) if m["source"] == "demo"]
