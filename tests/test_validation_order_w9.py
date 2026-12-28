"""Every item that counts is compared with every current piece of evidence that can prove it or
speak against it, whatever the order of answers, files and partner types (#377).

Real Postgres, the real runner and handlers. The readers are fakes whose answer depends only on the
item and on what they read, so the right end result can be worked out without any runner.
"""

from __future__ import annotations

import asyncio
import collections
import contextlib
import hashlib
import random
import zlib
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

import pytest

from codaf.validation import demo, diagram, handlers, log_checks, record, repo_source, review
from codaf.validation.file_checks import CheckedFile
from codaf.validation.gateway import PermanentFailure
from codaf.validation.log_checks import CHECKS
from codaf.validation.status import Observation, _answers, evaluate, score
from test_validation_handlers_w9 import OWNER, Case, case, rig  # noqa: F401 - fixtures

PATTERNS, SETUP, FACT = (
    "delta_sharing.patterns", "delta_sharing.guided_setup", "embeds_sharing")
CLIPS = ("demo", "clip")
Said = Callable[[str, str], str]


class World:
    """A validation whose readers answer with ``says(item, what is read)``. ``during`` runs while a
    reader is at work, which is when the owner can get in between."""

    def __init__(self, case: Case, monkeypatch: pytest.MonkeyPatch, says: Said) -> None:  # noqa: F811
        self.case, self.says, self.calls = case, says, 0
        self.names: dict[str, str] = {}  # path in the volume -> what is in it
        self.points = 1
        self.during: Callable[[str, str], Awaitable[None]] | None = None

        async def answer(item: Any, read: str) -> tuple[str, dict[str, Any]]:
            self.calls += 1
            if self.during is not None:
                await self.during(item["id"], read)
            return self.says(item["id"], read), {}

        async def opened(_: Any, file: Any, token: str) -> tuple[bytes, CheckedFile]:
            clip = file["name"].endswith(".mp4")
            return self.names[file["volume_path"]].encode(), (
                CheckedFile("video/mp4", 10.0, True) if clip else CheckedFile("image/png"))

        async def points(*_: Any, **__: Any) -> Any:
            return [{"start_s": 1, "what": "It syncs", "evidence": ""}] * self.points, {}

        async def track(*_: Any, **__: Any) -> Any:
            return "delta_sharing", "It shares"

        async def head(source: str) -> str:
            return _commit(source)

        @contextlib.asynccontextmanager
        async def tree(source: str, commit: str) -> AsyncIterator[str]:
            yield commit

        async def logs(items: Any, *, user_agent: str | None, **_: Any) -> Any:
            found = {}
            for item in items:
                agent = user_agent if CHECKS[item["id"]].tables else None
                said, _none = await answer(item, f"log {agent}")
                found[item["id"]] = said, {"user_agent": agent}
            return found

        monkeypatch.setattr(handlers._Handlers, "_open", opened)
        monkeypatch.setattr(demo, "read_points", points)
        monkeypatch.setattr(demo, "propose_track", track)
        monkeypatch.setattr(demo, "match", lambda content, _s, item, *a, **k: answer(
            item, content.decode()))
        monkeypatch.setattr(diagram, "read_diagram", lambda content, _m, item, *a, **k: answer(
            item, content.decode()))
        monkeypatch.setattr(review, "review_item", lambda tree, item, *a, **k: answer(item, tree))
        monkeypatch.setattr(repo_source, "resolve_head", head)
        monkeypatch.setattr(repo_source, "commit_tree", tree)
        monkeypatch.setattr(log_checks, "run_log_check", logs)

    async def upload(self, kind: str, what: str) -> str:
        """``clip``: a clip uploaded as another file."""
        fid = f"{self.case.vid}-{len(self.names)}"
        path = f"/Volumes/main/pf/private/{fid}"
        self.names[path] = what
        await record.receive_file(
            self.case.db, self.case.vid, file_id=fid, kind="other" if kind == "clip" else kind,
            name="a.mp4" if kind in CLIPS else "a.png", media_type=None, size_bytes=1,
            sha256=hashlib.sha256(what.encode()).hexdigest(), volume_path=path, owner=OWNER)
        return fid

    async def answer(self, value: bool, fact: str = FACT) -> None:
        await record.set_fact(
            self.case.db, self.case.vid, fact, value, "Tables only", owner=OWNER)

    async def settle(self) -> None:
        """Let the runner work until nothing is ready or running, however many passes it takes."""
        rig = self.case.rig  # noqa: F811
        if not rig.runners:
            await rig.make(**handlers.make_handlers(self.case.db, host="https://x")).start()
        async with asyncio.timeout(20):
            while True:
                rig.runners[0].kick("test")
                before = rig.passes
                while rig.passes == before or not rig.idle.is_set():
                    await asyncio.sleep(0.002)
                left = await self.case.sql(
                    "SELECT 1 FROM codaf.validation_work WHERE state IN ('ready', 'running')")
                if not left:
                    return

    async def confirm_points(self) -> None:
        for point in (await self.case.now()).points:
            if point["state"] == "proposed":
                await record.update_point(
                    self.case.db, self.case.vid, point["point_id"], state="confirmed", owner=OWNER)

    async def check(self) -> record.Snapshot:
        """The result is the one of comparing everything with everything, now, in one go."""
        now = await self.case.now()
        assert now.checklist is not None
        read: list[tuple[str, str, str, str | None]] = []  # source, subject, what is read, agent
        for f in now.files:
            if f["state"] == "checked":
                source = "demo" if f["name"].endswith(".mp4") else record.FILE_SOURCE[f["kind"]]
                read.append((source, f["file_id"], self.names[f["volume_path"]], None))
        if now.cycle["repo"]:
            commit = _commit(now.cycle["repo"])
            read.append(("repo", commit, commit, None))
        product = now.validation["user_agent_product"]
        full = []
        for r in now.results:
            for source, subject, what, agent in read:
                if any(source in group for group in r.item.proof):
                    full.append(Observation(len(full), r.item.id, source, subject,
                                            self.says(r.item.id, what), {"user_agent": agent}))
            if r.item.id in CHECKS and any("log" in group for group in r.item.proof):
                agent = product if CHECKS[r.item.id].tables else None
                if product or not CHECKS[r.item.id].tables:
                    full.append(Observation(len(full), r.item.id, "log", "",
                                            self.says(r.item.id, f"log {agent}"),
                                            {"user_agent": agent}))
        right = evaluate(now.checklist.items, full, now.basis)
        counts = {r.item.id for r in right if r.status != "not_applicable"}
        seen = [Observation(o["observation_id"], o["item_id"], o["source"], o["subject"],
                            o["observation"], o["evidence"]) for o in now.observations]
        got, want = _answers(seen, now.basis), _answers(full, now.basis)
        assert {i: got.get(i) for i in counts} == {i: want.get(i) for i in counts}
        assert [(r.item.id, r.status) for r in now.results] == [
            (r.item.id, r.status) for r in right]
        assert now.score == score(right) and now.comparison is None
        return now


def _commit(source: str) -> str:
    return f"{zlib.crc32(source.encode()):040x}"


def _hashed(item: str, what: str) -> str:
    said = zlib.crc32(f"{item}|{what}".encode()) % 7
    return "contradicts" if said == 0 else "supports" if said < 5 else "not_found"


def _status(now: record.Snapshot, item: str) -> str:
    return next(r.status for r in now.results if r.item.id == item)


# --- An answer taken back, for each kind of evidence --------------------------------------------


@pytest.mark.parametrize("other", ["other", "demo", "removed demo"])
async def test_a_contradiction_is_found_although_something_else_already_proved_the_item(
    case: Case, monkeypatch: pytest.MonkeyPatch, other: str  # noqa: F811
) -> None:
    world = World(case, monkeypatch, lambda item, what: (
        "contradicts" if what == "bad" and item in (PATTERNS, SETUP) else "supports"))
    await case.open("delta_sharing")
    first = await world.upload("demo" if "demo" in other else other, "good")
    await world.settle()
    await world.confirm_points()
    await world.settle()
    assert _status(await world.check(), PATTERNS) == "verified"

    async def says_no(item: str, what: str) -> None:
        world.during = None
        await world.answer(False)

    if other == "removed demo":
        await world.answer(False)
        await record.remove_file(case.db, case.vid, first, owner=OWNER)
    else:
        world.during = says_no
    await world.upload("clip", "bad")
    await world.settle()
    assert _status(await world.check(), PATTERNS) == "not_applicable"
    await world.answer(True)
    await world.settle()
    now = await world.check()
    assert _status(now, PATTERNS) == ("failed" if other == "removed demo" else "conflict")
    assert {"must_pass_failed", "must_pass_conflict"} & set(now.stops)


@pytest.mark.parametrize(
    ("source", "fact", "item"),
    [("repo", "uses_jdbc", "connected.jdbc.driver"),
     ("log", "uses_sql", "connected.telemetry.sql")],
)
async def test_the_code_and_the_logs_are_asked_again_too(
    case: Case, monkeypatch: pytest.MonkeyPatch, source: str, fact: str, item: str  # noqa: F811
) -> None:
    first, second = ("other", "repo") if source == "repo" else ("repo", "log")

    async def give(what: str) -> None:
        if what == "other":
            await world.upload("other", "good")
        elif what == "repo":
            await record.set_source(case.db, case.vid, repo="acme/sync", owner=OWNER)
        else:
            await record.set_user_agent(case.db, case.vid, "Acme", owner=OWNER)

    bad = _commit("acme/sync") if source == "repo" else "log Acme"
    world = World(case, monkeypatch, lambda i, what: (
        "contradicts" if (i, what) == (item, bad) else "supports"))
    await case.open()
    await give(first)
    await world.settle()
    assert _status(await world.check(), item) == "verified"
    await world.answer(False, fact)
    await give(second)
    await world.settle()
    before = world.calls
    await world.answer(True, fact)
    await world.settle()
    assert _status(await world.check(), item) == "conflict"
    # Only what this answer had ruled out
    checklist = (await case.now()).checklist
    assert checklist is not None
    assert world.calls - before <= sum(fact in i.applies_when for i in checklist.items)


async def test_logs_searched_for_an_older_name_are_no_answer_for_the_new_one(
    case: Case, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    item = "connected.telemetry.sql"
    world = World(case, monkeypatch, lambda i, what: (
        "contradicts" if (i, what) == (item, "log New") else "supports"))
    await case.open()
    await record.set_user_agent(case.db, case.vid, "Old", owner=OWNER)
    await world.settle()
    await world.answer(False, "uses_sql")
    await record.set_user_agent(case.db, case.vid, "New", owner=OWNER)
    await world.settle()
    await world.answer(True, "uses_sql")
    await world.settle()
    assert _status(await world.check(), item) == "failed"


async def test_a_review_that_goes_on_for_another_one_takes_its_items(
    case: Case, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    """The source is changed and changed back during a review, and an answer in between brings items
    back that this review was not made for. The new review finds the old one at the same commit."""
    world = World(case, monkeypatch, _hashed)
    await case.open()
    await world.answer(False, "uses_jdbc")

    async def there_and_back(item: str, what: str) -> None:
        world.during = None
        await record.set_source(case.db, case.vid, repo="acme/b", owner=OWNER)
        await world.answer(True, "uses_jdbc")
        await record.set_source(case.db, case.vid, repo="acme/a", owner=OWNER)
        case.rig.runners[0].kick("test")
        async with asyncio.timeout(10):
            while not any(w["state"] == "done" for w in (await case.now()).work):
                await asyncio.sleep(0.01)

    world.during = there_and_back
    await record.set_source(case.db, case.vid, repo="acme/a", owner=OWNER)
    await world.settle()
    await world.check()


async def test_check_again_compares_a_file_whose_reader_failed_also_for_proven_items(
    case: Case, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    world = World(case, monkeypatch, lambda item, what: (
        "contradicts" if (item, what) == (PATTERNS, "bad") else "supports"))
    await case.open("delta_sharing")
    await world.upload("clip", "good")
    await world.settle()

    async def fail(item: str, what: str) -> None:
        raise PermanentFailure("http_400")

    world.during = fail
    await world.upload("clip", "bad")
    await world.settle()
    assert _status(await case.now(), PATTERNS) == "verified"
    world.during = None
    await record.request_check(case.db, case.vid, owner=OWNER)
    await world.settle()
    assert _status(await world.check(), PATTERNS) == "conflict"


async def test_an_answer_taken_back_as_the_comparison_ends_is_not_missed(
    case: Case, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    world = World(case, monkeypatch, lambda *_: "supports")
    await case.open("delta_sharing")
    await world.answer(False)
    await world.upload("clip", "good")
    each = handlers._Handlers._each

    async def and_then(self: Any, work: Any) -> Any:
        async for found in each(self, work):
            yield found
        monkeypatch.setattr(handlers._Handlers, "_each", each)
        await world.answer(True)  # it has read its last item, and its row is still running

    monkeypatch.setattr(handlers._Handlers, "_each", and_then)
    await world.settle()
    await world.check()
    assert not any("again" in w["input"] for w in (await case.now()).work)


async def test_a_type_switched_back_before_the_old_row_ended_is_compared(
    case: Case, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    world = World(case, monkeypatch, lambda *_: "supports")
    await case.open("delta_sharing")

    async def switch(item: str, what: str) -> None:
        world.during = None
        await record.confirm_track(case.db, case.vid, "built_on", owner=OWNER)

    world.during = switch
    await world.upload("clip", "good")
    runner = case.rig.make(**handlers.make_handlers(case.db, host="https://x"))
    move = runner._move

    async def moved(fence: Any, work: Any, state: str, **given: Any) -> None:
        if state == "cancelled":  # its answer was refused, and it is still running
            await record.confirm_track(case.db, case.vid, "delta_sharing", owner=OWNER)
        await move(fence, work, state, **given)

    monkeypatch.setattr(runner, "_move", moved)
    await runner.start()
    await world.settle()
    assert (await world.check()).score > 0


@pytest.mark.parametrize("points", [0, 1])
@pytest.mark.parametrize("track_first", [True, False])
async def test_a_demo_with_nothing_confirmed_in_it_is_compared_whenever_the_type_came(
    case: Case, monkeypatch: pytest.MonkeyPatch, points: int, track_first: bool  # noqa: F811
) -> None:
    world = World(case, monkeypatch, _hashed)
    world.points = points
    await case.open("delta_sharing" if track_first else None)
    await world.upload("demo", "a demo")
    await world.settle()
    for point in (await case.now()).points:
        await record.update_point(
            case.db, case.vid, point["point_id"], state="dismissed", owner=OWNER)
    if not track_first:
        await record.confirm_track(case.db, case.vid, "delta_sharing", owner=OWNER)
    await world.settle()
    await world.check()


# --- Progress -----------------------------------------------------------------------------------


async def test_an_item_counts_as_compared_once_every_file_was_read_for_it(case: Case) -> None:  # noqa: F811
    await case.open("delta_sharing")
    now = await case.now()
    assert now.checklist is not None
    a, b, c, d = [i.id for i in now.checklist.items if i.proof][:4]
    files = [await case.upload("other", f"{n}.md", b"%d" % n, checked=True) for n in range(2)]
    await case.sql("DELETE FROM codaf.validation_work")
    cycle = now.cycle["cycle_id"]

    async def row(name: str, items: list[str], fid: str | None, **values: Any) -> None:
        await case.rig.work(name, values.pop("kind", "read_diagram"), cycle_id=cycle, **values)
        await record_input(name, items, fid)

    async def record_input(name: str, items: list[str], fid: str | None) -> None:
        given = {"target": name, "item_ids": items, **({"file_id": fid} if fid else {})}
        await case.sql("UPDATE codaf.validation_work SET input = %s WHERE work_id = %s",
                       record.Jsonb(given), name)

    async def seen(name: str, item: str, fid: str) -> None:
        await record.add_observation(
            case.db, cycle_id=cycle, work_id=name, item_id=item, source="document", subject=fid,
            observation="supports", evidence={})

    await row("r1", [a, b, c], files[0], state="running", leader_epoch=1)
    await row("r2", [b, c], files[1])
    assert (await case.now()).comparison == (0, 3)
    await seen("r1", a, files[0])
    await seen("r1", b, files[0])
    assert (await case.now()).comparison == (1, 3)  # the second file is still to be read for b
    await seen("r2", b, files[1])
    assert (await case.now()).comparison == (2, 3)
    # Logs with no rows yet look again in an hour: neither done nor to be done now
    await row("r3", [c, d], None, kind="log_check", state="waiting", waiting_for="time",
              due_at="2099-01-01")
    assert (await case.now()).comparison == (2, 3)
    # After an error it is still being compared
    await case.sql("UPDATE codaf.validation_work SET error_code = 'http_503' WHERE work_id = 'r3'")
    assert (await case.now()).comparison == (2, 4)


# --- Any order ----------------------------------------------------------------------------------


async def test_any_order_ends_like_comparing_everything_at_once(
    case: Case, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    world = World(case, monkeypatch, _hashed)
    await case.open()  # the settings
    done: collections.Counter[str] = collections.Counter()
    for seed in range(SEEDS):
        roll, busy = random.Random(seed), asyncio.Lock()  # noqa: S311 - a test
        world.points = roll.choice((0, 1, 1))
        case.vid = await record.create_validation(
            case.db, partner_name="Acme", product_name=f"P{seed}", launched_by=OWNER)
        did: list[str] = []

        async def change(
            when: str = "between", roll: random.Random = roll, did: list[str] = did
        ) -> None:
            now = await case.now()
            what = roll.choice(
                ("answer",) * 6 + ("upload",) * 3 + ("remove", "type", "code", "logs", "points"))
            did.append(what)
            with contextlib.suppress(record.RecordError):  # such as an answer before a type
                if what == "answer" and now.checklist and now.checklist.facts:
                    fact = roll.choice(now.checklist.facts).id
                    said = now.facts.get(fact)
                    await world.answer(not said["value"] if said else False, fact)
                elif what == "upload" and len(now.files) < 4:
                    await world.upload(
                        roll.choice(("demo", "clip", "diagram", "other")), f"f{roll.random()}")
                elif what == "remove" and now.files:
                    fid = roll.choice(now.files)["file_id"]
                    await record.remove_file(case.db, case.vid, fid, owner=OWNER)
                elif what == "type":
                    await record.confirm_track(case.db, case.vid, roll.choice(
                        ("delta_sharing",) * 3 + ("built_on",) * 3 + ("connected_isv",)),
                        owner=OWNER)
                elif what == "code":
                    await record.set_source(
                        case.db, case.vid, repo=roll.choice(("acme/a", "acme/b")), owner=OWNER)
                elif what == "logs":
                    await record.set_user_agent(
                        case.db, case.vid, roll.choice(("Acme", "Acme2")), owner=OWNER)
                elif what == "points":
                    await world.confirm_points()
                else:
                    return
                done[f"{what}, {when}"] += 1

        async def between(
            item: str, what: str, roll: random.Random = roll, busy: asyncio.Lock = busy,
            change: Any = change,
        ) -> None:
            if roll.random() < 0.15 and not busy.locked():
                async with busy:
                    await change("during")

        await record.confirm_track(
            case.db, case.vid, roll.choice(("delta_sharing", "built_on")), owner=OWNER)
        await world.upload("demo", f"first {seed}")
        world.during = between
        for _ in range(6):
            await change()
            if roll.random() < 0.6:
                await world.settle()
        world.during = None
        await world.settle()
        await world.confirm_points()
        await world.settle()
        try:
            await world.check()
        except AssertionError as error:
            raise AssertionError(f"seed {seed}: {did}\n{error}") from error
    assert len(done) == 14 and min(done.values()) >= 5, done  # each change, at both times


SEEDS = 40
