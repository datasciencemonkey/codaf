"""The same bytes keep their first answer when they are uploaded again (#533).

The reader here is fickle: it speaks against an item the first time, and for it every time after
that. So whoever gets it asked once more has cleared the finding.
"""

from __future__ import annotations

import collections
from unittest.mock import AsyncMock

import pytest

from codaf.validation import compared, demo, record, repo_source
from codaf.validation.gateway import PermanentFailure, TemporaryFailure
from codaf.validation.package import build_manifest
from test_validation_handlers_w9 import OWNER, Case, case, rig  # noqa: F401 - fixtures
from test_validation_order_w9 import PATTERNS, SETUP, World, _status


class Fickle(World):
    """Speaks against ``PATTERNS`` once for each ``what``, and then for it."""

    def __init__(self, case: Case, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
        self.asked: collections.Counter[str] = collections.Counter()

        def says(item: str, read: str) -> str:
            if item != PATTERNS or read.startswith("good"):
                return "supports"
            self.asked[read.split(" | ")[0]] += 1
            return "contradicts" if self.asked[read.split(" | ")[0]] == 1 else "supports"

        super().__init__(case, monkeypatch, says)

    async def give(self, kind: str, what: str = "bad", name: str = "a") -> str:
        """Upload it, let it be read, and confirm its moments."""
        fid = await self.upload(kind, what, name)
        await self.settle()
        await self.confirm_points()
        await self.settle()
        return fid

    async def remove(self, fid: str) -> None:
        await record.remove_file(self.case.db, self.case.vid, fid, owner=OWNER)

    async def new_check(self, *, everything: bool = False) -> None:
        await record.open_resubmit(
            self.case.db, self.case.vid, everything=everything, owner=OWNER)
        await self.settle()

    async def status(self) -> str:
        return _status(await self.case.now(), PATTERNS)


@pytest.fixture
async def world(case: Case, monkeypatch: pytest.MonkeyPatch) -> Fickle:  # noqa: F811
    world = Fickle(case, monkeypatch)
    await case.open("delta_sharing")
    await record.confirm_expectations(case.db, case.vid, "It shares", owner=OWNER)
    return world


# --- 1. What speaks against an item comes back with the file ------------------------------------


@pytest.mark.parametrize(("first", "second", "between"), [
    ("clip", "clip", "nothing"), ("demo", "demo", "nothing"), ("clip", "demo", "nothing"),
    ("demo", "clip", "nothing"), ("other", "diagram", "nothing"), ("diagram", "other", "nothing"),
    ("demo", "demo", "a new check"), ("demo", "clip", "a new check"),
    ("clip", "demo", "everything again"), ("other", "other", "everything again"),
    ("demo", "demo", "another type"), ("clip", "demo", "another type"),
])
async def test_the_first_answer_comes_back_under_another_name_and_kind(
    world: Fickle, first: str, second: str, between: str
) -> None:
    case = world.case  # noqa: F811
    fid = await world.give(first)
    assert await world.status() == "failed"
    await world.remove(fid)
    assert await world.status() == "open"  # as today: a file that is gone says nothing
    if between == "another type":
        await record.confirm_track(case.db, case.vid, "built_on", owner=OWNER)
    elif between != "nothing":
        await world.new_check(everything=between == "everything again")
    await world.give(second, name="b")
    if between == "another type":
        await record.confirm_track(case.db, case.vid, "delta_sharing", owner=OWNER)
        await world.settle()
        await world.confirm_points()
        await world.settle()
    assert (await world.status(), world.asked["bad"]) == ("failed", 1)
    # And no press on Check gets around it
    await record.request_check(case.db, case.vid, owner=OWNER)
    await world.settle()
    now = await case.now()
    (fid,) = [f["file_id"] for f in now.files if f["state"] == "checked"]
    assert (_status(now, PATTERNS), world.asked["bad"]) == ("failed", 1)
    # The page says it of the file that is there, and says nothing twice
    manifest, _ = build_manifest(now)
    (item,) = [i for i in manifest["items"] if i["id"] == PATTERNS]
    (said,) = item["evidence"]
    assert (said["file_id"], said["observation"]) == (fid, "contradicts")
    assert said.get("from_check") == (None if between == "nothing" else 1)
    earlier = manifest["earlier_contradictions"]
    assert bool(earlier) is ({first, second} == {"other", "diagram"})  # what it was before


async def test_every_answer_comes_back_and_no_model_is_called(world: Fickle) -> None:
    """Also the good ones, and the moments of the clip with what the partner said to them."""
    world.points = 2
    fid = await world.upload("demo", "bad")
    await world.settle()
    first, second = (await world.case.now()).points
    await record.update_point(world.case.db, world.case.vid, first["point_id"],
                              state="confirmed", detail="My words", owner=OWNER)
    await record.update_point(
        world.case.db, world.case.vid, second["point_id"], state="dismissed", owner=OWNER)
    await world.settle()
    before = await world.case.now()
    calls, reads = world.calls, world.reads
    await world.remove(fid)
    again = await world.upload("demo", "bad", "b")
    await world.settle()
    now = await world.case.now()
    assert (world.calls, world.reads) == (calls, reads)
    assert [(p["title"], p["detail"], p["state"], p["file_id"]) for p in now.points] == [
        ("It syncs", "My words", "confirmed", again), ("It syncs", None, "dismissed", again)]
    assert [(r.item.id, r.status) for r in now.results] == [
        (r.item.id, r.status) for r in before.results]
    assert compared.not_compared(now) == [
        m for m in compared.not_compared(before) if m["source"] == "log"]


async def test_a_finding_stays_when_the_new_kind_could_not_have_shown_the_item(
    world: Fickle
) -> None:
    """A document that spoke against an item that no diagram can prove."""
    case, item = world.case, "connected.oauth.u2m"  # noqa: F811
    world.says = lambda i, _: "contradicts" if i == item else "supports"
    await record.confirm_track(case.db, case.vid, "connected_isv", owner=OWNER)
    fid = await world.give("other")
    await world.remove(fid)
    await world.give("diagram", name="b")
    now = await case.now()
    assert _status(now, item) == "failed"
    # Only what speaks against it: a diagram proves no more than any diagram can
    assert {o["item_id"] for o in compared.counting(now)} == {
        r.item.id for r in now.results if any("diagram" in g for g in r.item.proof)} | {item}


@pytest.mark.parametrize("between", ["nothing", "a new check", "a year"])
async def test_a_code_bundle_keeps_what_spoke_against_an_item(
    world: Fickle, monkeypatch: pytest.MonkeyPatch, between: str
) -> None:
    """It goes by the commit, not by the file."""
    case, item = world.case, "connected.oauth.u2m"  # noqa: F811
    asked: list[str] = []

    async def head(_: object) -> str:
        return "a" * 40

    def says(i: str, _: str) -> str:
        asked.append(i)
        return "contradicts" if asked.count(i) == 1 else "supports"

    monkeypatch.setattr(repo_source, "resolve_head", head)
    world.says = says
    await record.confirm_track(case.db, case.vid, "connected_isv", owner=OWNER)
    for name in ("a", "b"):
        fid = await world.upload("repo_bundle", "code", name)
        await record.set_source(case.db, case.vid, file_id=fid, owner=OWNER)
        await world.settle()
        again = name == "b" and between == "a year"
        assert (_status(await case.now(), item), asked.count(item)) == (
            ("verified", 2) if again else ("failed", 1))
        await world.remove(fid)
        if between == "a new check":
            await world.new_check()
        elif between == "a year" and name == "a":
            now = await case.now()
            assert await record.mark_sent(case.db, now.cycle["cycle_id"], owner=OWNER)
            await case.sql("UPDATE codaf.validations SET next_check_at = NOW()")
            await world.settle()
            await world.settle()


# --- 2. The rules that are there already go on --------------------------------------------------


async def test_another_description_is_another_question_and_going_back_is_not(
    world: Fickle
) -> None:
    fid = await world.give("other")
    await world.remove(fid)
    await record.confirm_expectations(
        world.case.db, world.case.vid, "It copies", owner=OWNER)
    fid = await world.give("other", name="b")
    assert (await world.status(), world.asked["bad"]) == ("verified", 2)
    await world.remove(fid)
    await record.confirm_expectations(
        world.case.db, world.case.vid, " It  shares\n", owner=OWNER)
    await world.give("other", name="c")
    assert (await world.status(), world.asked["bad"]) == ("failed", 2)


async def test_the_finding_counts_until_the_new_question_has_its_answer(world: Fickle) -> None:
    fid = await world.give("other")
    await record.confirm_expectations(
        world.case.db, world.case.vid, "It copies", owner=OWNER)
    world.says = lambda *_: "unusable"  # so this is the newest that was said
    await record.request_check(world.case.db, world.case.vid, owner=OWNER)
    await world.settle()
    await world.remove(fid)

    async def fail(item: str, what: str) -> None:
        raise PermanentFailure("http_400")

    world.during = fail
    await world.give("other", name="b")
    assert await world.status() == "failed"


@pytest.mark.parametrize("fails", ["the reader of moments", "the comparison"])
async def test_a_finding_counts_also_when_the_new_upload_cannot_be_read(
    world: Fickle, monkeypatch: pytest.MonkeyPatch, fails: str
) -> None:
    """And a yes to an older question does not: the new look was due, and was not made."""
    await world.remove(await world.give("clip"))
    if fails == "the reader of moments":
        monkeypatch.setattr(
            demo, "read_points", AsyncMock(side_effect=PermanentFailure("http_400")))
    else:
        monkeypatch.setattr(compared, "READER_VERSION", 99)
        world.during = AsyncMock(side_effect=PermanentFailure("http_400"))
    await world.give("demo", name="b")
    now = await world.case.now()
    assert (_status(now, PATTERNS), world.asked["bad"]) == ("failed", 1)
    said = {o["observation"] for o in compared.counting(now)
            if o["item_id"] != PATTERNS and o["source"] == "demo"}
    assert said == ({"supports"} if fails == "the reader of moments" else set())


async def test_a_record_from_before_the_description_was_kept_apart(world: Fickle) -> None:
    """Before #514 an answer had only the hash of all the words."""
    fid = await world.give("other")
    await world.case.sql(
        "UPDATE codaf.validation_observations SET evidence = evidence - 'said'")
    await world.remove(fid)
    fid = await world.give("other", name="b")
    assert (await world.status(), world.asked["bad"]) == ("failed", 1)
    await world.remove(fid)
    await record.confirm_expectations(world.case.db, world.case.vid, "It copies", owner=OWNER)
    await world.give("other", name="c")
    assert (await world.status(), world.asked["bad"]) == ("verified", 2)


async def test_a_moment_by_hand_that_came_since_is_no_new_question(world: Fickle) -> None:
    """It says where to look, and proves nothing. A small change of the description still has all
    that it needs to keep the good answers (#514)."""
    case = world.case  # noqa: F811
    await world.remove(await world.give("clip"))
    await record.add_point(case.db, case.vid, title="By hand", owner=OWNER)
    fid = await world.give("clip", name="b")
    await record.request_check(case.db, case.vid, owner=OWNER)
    await world.settle()
    now = await case.now()
    assert (await world.status(), world.asked["bad"]) == ("failed", 1)
    assert {o["evidence"]["said"] for o in now.observations if o["subject"] == fid} == {
        compared.said_with(now, "demo", fid)}


async def test_another_reader_is_asked(world: Fickle, monkeypatch: pytest.MonkeyPatch) -> None:
    fid = await world.give("other")
    await world.remove(fid)
    monkeypatch.setattr(compared, "READER_VERSION", 99)
    await world.give("other", name="b")
    assert (await world.status(), world.asked["bad"]) == ("verified", 2)


async def test_other_bytes_and_another_validation_know_nothing_of_it(world: Fickle) -> None:
    case = world.case  # noqa: F811
    fid = await world.give("other")
    await world.remove(fid)
    await world.give("other", "good")
    assert await world.status() == "verified"
    case.vid = await record.create_validation(
        case.db, partner_name="Acme", product_name="Other", launched_by=OWNER)
    await record.confirm_track(case.db, case.vid, "delta_sharing", owner=OWNER)
    await world.give("other")
    assert world.asked["bad"] == 2


# --- 3. What may ask again ----------------------------------------------------------------------


async def test_everything_again_asks_once_more_and_that_answer_is_kept(world: Fickle) -> None:
    await world.give("other")
    assert (await world.status(), world.asked["bad"]) == ("failed", 1)
    await world.new_check(everything=True)
    assert (await world.status(), world.asked["bad"]) == ("verified", 2)
    for f in (await world.case.now()).files:
        await world.remove(f["file_id"])
    await world.give("other", name="c")
    assert (await world.status(), world.asked["bad"]) == ("verified", 2)


async def test_the_yearly_check_asks_again(world: Fickle) -> None:
    case = world.case  # noqa: F811
    await world.give("other")
    now = await case.now()
    assert await record.mark_sent(case.db, now.cycle["cycle_id"], owner=OWNER)
    await case.sql("UPDATE codaf.validations SET next_check_at = NOW()")
    await world.settle()
    await world.settle()
    fid = await world.give("other", name="b")
    assert (await world.status(), world.asked["bad"]) == ("verified", 2)
    # And in it the same rule holds
    await world.remove(fid)
    await world.give("other", name="c")
    assert world.asked["bad"] == 2


@pytest.mark.parametrize("how", ["fails", "times out", "is unusable"])
async def test_no_answer_is_no_first_answer(world: Fickle, how: str) -> None:
    says = world.says

    async def fail(item: str, what: str) -> None:
        raise PermanentFailure("http_400") if how == "fails" else TemporaryFailure("timeout")

    if how == "is unusable":
        world.says = lambda *_: "unusable"
    else:
        world.during = fail
    fid = await world.give("demo")
    for _ in range(compared.MAX_UNUSABLE):  # it is not asked any more
        await record.request_check(world.case.db, world.case.vid, owner=OWNER)
        await world.settle()
    await world.remove(fid)
    world.during, world.says = None, says
    await world.upload("demo", "bad", "b")  # its moments are confirmed already
    await world.settle()
    assert (await world.status(), world.asked["bad"]) == ("failed", 1)


# --- 4. The moments of a clip -------------------------------------------------------------------


@pytest.mark.parametrize("new_check", [False, True])
async def test_moments_that_nobody_answered_come_back_without_an_answer(
    world: Fickle, new_check: bool
) -> None:
    world.points = 2
    fid = await world.upload("demo", "bad")
    await world.settle()
    first, _ = (await world.case.now()).points
    calls = world.calls
    await record.update_point(
        world.case.db, world.case.vid, first["point_id"], state="confirmed", owner=OWNER)
    await world.remove(fid)
    if new_check:
        await world.new_check()
    again = await world.upload("demo", "bad", "b")
    await world.settle()
    now = await world.case.now()
    assert (world.reads, world.calls) == (1, calls) and calls  # and nothing is compared twice
    assert not any(p["never_answered"] for p in now.points)
    assert sorted((p["state"], record.clip_of(p) == again) for p in now.points) == [
        ("confirmed", True), ("proposed", True)]
    assert [record.was_answered(p) for p in now.points if p["state"] == "proposed"] == [False]


async def test_the_moments_of_the_last_upload_come_back_also_the_partners_own(
    world: Fickle
) -> None:
    case = world.case  # noqa: F811
    for name in ("a", "b"):
        fid = await world.upload("demo", "bad", name)
        await record.add_point(case.db, case.vid, title=f"Mine {name}", file_id=fid, owner=OWNER)
        await world.remove(fid)  # before it was looked at
    again = await world.give("demo", name="c")
    now = await case.now()
    assert {p["title"] for p in now.points if p["file_id"] == again} == {
        "Mine b", "It syncs"} and world.reads == 1


async def test_a_clip_that_goes_back_to_another_file_waits_for_no_moments(world: Fickle) -> None:
    """As another file, a demo whose moments were never answered, and another file again."""
    case = world.case  # noqa: F811
    await world.remove(await world.give("clip"))
    fid = await world.upload("demo", "bad", "b")
    await world.settle()
    # They came once it was read, and nobody had to answer them (#567)
    assert not any("moments_to_come" in o["evidence"] for o in (await case.now()).observations
                   if o["subject"] == fid)
    await world.remove(fid)
    fid = await world.give("clip", name="c")
    assert not any("moments_to_come" in o["evidence"] for o in (await case.now()).observations
                   if o["subject"] == fid)
    assert (await world.status(), world.asked["bad"]) == ("failed", 1)


async def test_moments_nobody_answered_are_the_first_ones_also_in_the_next_upload(
    world: Fickle
) -> None:
    """It spoke against the item as another file, and as a demo it waits for its first moments."""
    await world.remove(await world.give("clip"))
    fid = await world.upload("demo", "bad", "b")
    await world.settle()
    await world.remove(fid)
    await world.give("demo", name="c")
    assert (await world.status(), world.asked["bad"], world.reads) == ("failed", 1, 1)


async def test_moments_that_were_read_again_are_no_new_question(world: Fickle) -> None:
    """Another partner type starts another check. Moments that nobody has an answer to do not come
    along, so there the clip is read once more."""
    case = world.case  # noqa: F811
    fid = await world.give("demo")
    await record.answer_points(
        case.db, case.vid, state="proposed", owner=OWNER,
        point_ids=[p["point_id"] for p in (await case.now()).points])
    await world.remove(fid)
    await record.confirm_track(case.db, case.vid, "built_on", owner=OWNER)
    world.points = 2  # the reader has other words this time
    await world.give("demo", name="b")
    await record.confirm_track(case.db, case.vid, "delta_sharing", owner=OWNER)
    await world.settle()
    assert (await world.status(), world.asked["bad"], world.reads) == ("failed", 1, 2)


@pytest.mark.parametrize("points", [0, 2])
async def test_new_moments_are_no_new_try_and_a_later_change_is_what_it_was(
    world: Fickle, points: int
) -> None:
    """The clip came as another file first, so nobody was asked about its moments."""
    case, world.points = world.case, points  # noqa: F811
    await world.remove(await world.give("clip"))
    fid = await world.upload("demo", "bad", "b")
    await world.settle()
    assert await world.status() == "failed"  # also before its moments are confirmed
    for point in (await case.now()).points:  # one by one, with a press on Check in between
        await record.update_point(
            case.db, case.vid, point["point_id"], state="confirmed", owner=OWNER)
        await record.request_check(case.db, case.vid, owner=OWNER)
        await world.settle()
    assert (await world.status(), world.asked["bad"]) == ("failed", 1)
    # From here on it is a file like any other: another moment is other evidence
    await record.add_point(case.db, case.vid, title="More", file_id=fid, owner=OWNER)
    await world.settle()
    assert (await world.status(), world.asked["bad"]) == ("verified", 2)


@pytest.mark.parametrize("then", ["the same", "another set"])
@pytest.mark.parametrize("way", [
    "taken back", "answered", "by way of another file", "taken back, by way of another file"])
async def test_moments_that_came_back_are_the_same_question_only_as_the_same_set(
    world: Fickle, way: str, then: str
) -> None:
    """The clip is not read again, so its answers are about the moments they were given with. A
    moment that is dropped after the upload needs a new look, as without the upload."""
    case, world.points = world.case, 2  # noqa: F811
    fid = await world.give("demo", "good")
    ids = [p["point_id"] for p in (await case.now()).points]
    calls = world.calls
    if "taken back" in way:
        await record.answer_points(
            case.db, case.vid, point_ids=ids, state="proposed", owner=OWNER)
    await world.remove(fid)
    if "another file" in way:
        await world.remove(await world.give("clip", "good", "b"))
    await world.upload("demo", "good", "c")
    await world.settle()
    assert (world.reads, world.calls) == (1, calls)
    for point_id, state in zip(
        ids, ("confirmed", "confirmed" if then == "the same" else "dismissed"), strict=True
    ):
        await record.update_point(case.db, case.vid, point_id, state=state, owner=OWNER)
    await world.settle()
    now = await world.check()
    assert world.calls == (calls if then == "the same" else 2 * calls)
    last = {o["item_id"]: o["evidence"]["read"] for o in now.observations if o["source"] == "demo"}
    assert set(last.values()) == {
        "good | It syncs | It syncs" if then == "the same" else "good | It syncs"}


# --- 5. What is kept ----------------------------------------------------------------------------


async def test_nothing_new_is_written_down_about_a_removed_file(world: Fickle) -> None:
    """The answers were in the record before. What comes back is that row, for the new file."""
    case = world.case  # noqa: F811
    fid = await world.give("other")
    await world.remove(fid)
    first = await case.sql("SELECT evidence, observed_at FROM codaf.validation_observations"
                           " WHERE subject = %s ORDER BY item_id", fid)
    again = await world.give("other", name="b")
    then = await case.sql("SELECT evidence, observed_at FROM codaf.validation_observations"
                          " WHERE subject = %s ORDER BY item_id", again)
    assert then and {e["from_file"] for e, _ in then} == {fid}
    # With its first date too, or a new upload would put off the yearly check
    assert [({k: v for k, v in e.items() if k != "from_file"}, at) for e, at in then] == first
    assert SETUP not in {o["item_id"] for o in (await case.now()).observations}
