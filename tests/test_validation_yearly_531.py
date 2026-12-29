"""The yearly check, from its date to a package that is sent, for every partner type (#531).

Real Postgres, the real runner and handlers, and the made-up readers of ``World``. That no step ever
asks for a press that the page does not offer is held by the random orders in
``test_validation_order_w9.py`` (``World.offered``).
"""

from __future__ import annotations

import collections
import contextlib
import random
import zlib
from typing import Any

import pytest

from codaf.api.validations import stage_and_next_step, validation_view
from codaf.validation import compared, handlers, log_checks, record
from codaf.validation.gateway import GatewayError, PermanentFailure, TemporaryFailure
from codaf.validation.log_checks import NeedsGrant, NoRowsYet
from codaf.validation.package import build_manifest
from test_validation_handlers_w9 import OWNER, Case, case, rig  # noqa: F401 - fixtures
from test_validation_order_w9 import World, _commit, _status
from test_validation_unknown_commit_552 import DRIVER, Partner, partner  # noqa: F401 - a fixture

SHARE = "delta_sharing.grant"
TYPES = ("connected_isv", "mcpm", "built_on", "delta_sharing")


async def _show(world: World) -> None:
    """What the partner does in every check: a demo, a diagram, and yes to its points."""
    await world.upload("demo", "the demo")
    await world.upload("diagram", "the diagram")
    await world.settle()
    await world.confirm_points()
    await world.settle()


async def _sent(case: Case, monkeypatch: pytest.MonkeyPatch, track: str) -> World:  # noqa: F811
    """A validation of this type whose first package was sent."""
    world = World(case, monkeypatch, lambda *_: "supports")
    await case.open(track)
    await record.confirm_expectations(case.db, case.vid, "It syncs", owner=OWNER)
    await record.set_user_agent(case.db, case.vid, "Acme", owner=OWNER)
    await _show(world)
    await _send(case)
    return world


async def _send(case: Case) -> None:  # noqa: F811
    now = await case.now()
    for r in now.results:  # what only the partner can say
        if r.item.who == "partner_confirms" and r.status != "claimed":
            await record.add_claim(case.db, case.vid, r.item.id, "We do", owner=OWNER)
    now = await case.now()
    assert (stage_and_next_step(now)[1].code, now.stops) == ("review_package", [])
    assert await record.mark_sent(case.db, now.cycle["cycle_id"], owner=OWNER)


async def _year_passes(case: Case, world: World) -> None:  # noqa: F811
    """The date comes, and the runner sees it by itself."""
    await case.sql("UPDATE codaf.validations SET next_check_at = NOW()")
    await world.settle()
    await world.settle()


@pytest.mark.parametrize("track", TYPES)
async def test_a_yearly_check_goes_from_its_date_to_a_sent_package(
    case: Case, monkeypatch: pytest.MonkeyPatch, track: str  # noqa: F811
) -> None:
    world = await _sent(case, monkeypatch, track)
    await _year_passes(case, world)
    now = await case.now()
    assert (now.cycle["number"], now.cycle["origin"], now.files) == (2, "renewal", [])
    assert stage_and_next_step(now)[1].code == "upload_demo"
    await _show(world)
    now = await world.check()
    assert compared.not_compared(now) == []
    logs = [w["state"] for w in now.work if w["kind"] == "log_check"]
    assert logs == ([] if track == "mcpm" else ["done"])  # mcpm: nothing a log can tell
    await _send(case)
    assert (await case.now()).cycle["sent_at"] is not None


async def test_logs_that_speak_against_an_item_can_be_searched_again_while_others_wait(
    case: Case, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    """The step says "check your logs", and the row sleeps because other items have no rows yet. A
    row answers an item once, so it can never clear this one: Check starts another."""
    world = World(case, monkeypatch, lambda item, what: (
        "contradicts" if what.startswith("log") and item == SHARE else "supports"))
    logs = Logs(world, monkeypatch)
    logs.how = "partly quiet"
    await case.open("delta_sharing")
    await record.confirm_expectations(case.db, case.vid, "It shares", owner=OWNER)
    await _show(world)
    now = await case.now()
    (row,) = [w for w in now.work if w["kind"] == "log_check"]
    step = stage_and_next_step(now)[1]
    assert (row["state"], step.code, step.item_id) == ("waiting", "fix_item", SHARE)
    assert "check your logs" in step.text and record.check_would(now) == {"log_check"}
    world.says = lambda *_: "supports"
    await record.request_check(case.db, case.vid, owner=OWNER)
    await world.settle()
    now = await case.now()
    assert stage_and_next_step(now)[1].code == "review_package" and now.can_send
    # Without that reason the logs keep their hour
    assert record.check_would(now) == set()
    rows = [w["work_id"] for w in now.work]
    await record.request_check(case.db, case.vid, owner=OWNER)
    assert [w["work_id"] for w in (await case.now()).work] == rows


async def test_a_yearly_check_without_a_warehouse_holds_nothing(
    case: Case, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    world = await _sent(case, monkeypatch, "delta_sharing")
    Logs(world, monkeypatch).how = "no warehouse"
    await _year_passes(case, world)
    await _show(world)
    now = await case.now()
    step = stage_and_next_step(now)[1]
    assert step.code == "review_package" and "no SQL warehouse is running" in step.text
    manifest, _ = build_manifest(now)
    assert {n["source"] for n in manifest["not_compared"]} == {"log"}
    await _send(case)


@pytest.mark.parametrize("first", ["upload", "check", "check, then upload"])
async def test_the_newest_code_is_reviewed_with_the_partners_first_act_and_once(
    case: Case, monkeypatch: pytest.MonkeyPatch, first: str  # noqa: F811
) -> None:
    """Not at the date: a review costs many model calls, and the partner may never come back.
    Nothing else would start it, because the same repository cannot be given again."""
    world = await _sent(case, monkeypatch, "connected_isv")
    await record.open_resubmit(case.db, case.vid, owner=OWNER)
    await record.set_source(case.db, case.vid, repo="acme/sync", owner=OWNER)
    await world.settle()
    await _send(case)
    await _year_passes(case, world)

    async def reviews() -> list[Any]:
        return [w for w in (await case.now()).work if w["kind"] == "repo_review"]

    calls = world.calls
    assert await reviews() == []
    # An answer is no start either, also when items count again with it
    for value in (False, True):
        for fact in (await case.now()).checklist.facts:
            await world.answer(value, fact.id)
    await world.settle()
    assert (await reviews(), world.calls) == ([], calls)
    if first != "upload":
        await record.request_check(case.db, case.vid, owner=OWNER)
        await world.settle()
        assert [w["state"] for w in await reviews()] == ["done"]
    if first != "check":
        await world.upload("demo", "the first")
        assert len(await reviews()) == 1  # at once, and no second one after Check
        await world.settle()
    rows = [w["work_id"] for w in await reviews()]
    await _show(world)
    now = await world.check()
    assert [w["work_id"] for w in await reviews()] == rows
    assert [w["state"] for w in now.work if w["kind"] == "repo_review"] == ["done"]
    assert now.cycle["commit_sha"] is not None
    await _send(case)


async def test_a_review_that_check_started_in_vain_is_not_started_again_by_the_upload(
    case: Case, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    """That is up to the partner, as in every check."""
    world = await _sent(case, monkeypatch, "connected_isv")
    await record.open_resubmit(case.db, case.vid, owner=OWNER)
    await record.set_source(case.db, case.vid, repo="acme/sync", owner=OWNER)
    await world.settle()
    await _send(case)
    await _year_passes(case, world)
    await record.request_check(case.db, case.vid, owner=OWNER)
    await case.sql("UPDATE codaf.validation_work SET state = 'failed', error_code = 'http_400'"
                   " WHERE kind = 'repo_review' AND state = 'ready'")
    await world.upload("demo", "the first")
    states = [w["state"] for w in (await case.now()).work if w["kind"] == "repo_review"]
    assert states == ["failed"]


async def test_a_check_for_a_question_still_asks_no_model(
    case: Case, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    world = await _sent(case, monkeypatch, "delta_sharing")
    calls = world.calls
    await record.add_questions(
        case.db, case.vid, [{"words": "Why?", "item_id": None}], owner=OWNER)
    await world.settle()
    assert world.calls == calls and stage_and_next_step(await case.now())[1].code == (
        "answer_databricks")


@pytest.mark.parametrize("works", ["nothing", "gives no usable answer", "one look", "the logs"])
async def test_the_date_is_held_only_if_no_look_at_all_could_be_made(
    case: Case, monkeypatch: pytest.MonkeyPatch, works: str  # noqa: F811
) -> None:
    """#507: the app's access was taken away for that time, so all that is sent is from before.
    Then the next date counts from that. One look that was made is enough for a new year."""
    world = await _sent(case, monkeypatch, "delta_sharing")
    logs = Logs(world, monkeypatch)
    logs.how = "no warehouse"
    await record.open_resubmit(case.db, case.vid, owner=OWNER)
    await world.settle()
    await case.sql("UPDATE codaf.validation_observations SET observed_at = NOW()"
                   " - INTERVAL '340 days'")
    await case.sql("UPDATE codaf.validations SET valid_until = NOW() + INTERVAL '20 days'")
    logs.how = "work" if works == "the logs" else "no warehouse"
    one = [r.item.id for r in (await case.now()).results if ("demo",) in r.item.proof][0]
    if works == "gives no usable answer":
        world.says = lambda *_: "unusable"
    elif works == "one look":
        world.says = lambda item, _: "supports" if item == one else "unusable"
    else:
        async def no_access(*_: Any) -> Any:
            raise PermanentFailure("permission_denied")
        monkeypatch.setattr(handlers._Handlers, "_open", no_access)
    await case.sql("UPDATE codaf.validations SET next_check_at = NOW()")
    await world.settle()
    await world.settle()
    now = await case.now()
    assert (now.cycle["number"], now.cycle["origin"], now.can_send) == (2, "resubmit", True)
    assert compared.not_compared(now)
    assert await record.mark_sent(case.db, now.cycle["cycle_id"], owner=OWNER)
    held = works in ("nothing", "gives no usable answer")
    ((due, later),) = await case.sql("SELECT next_check_at <= NOW(), next_check_at > NOW() +"
                                     " INTERVAL '330 days' FROM codaf.validations")
    assert (due, later) == (held, not held)
    # So the next one opens by itself, and the date starts no review and asks no model (#531)
    calls = world.calls
    await world.settle()
    await world.settle()
    now = await case.now()
    assert (now.cycle["number"], world.calls) == (3 if held else 2, calls)


@pytest.mark.parametrize("applies", [False, True])
async def test_a_yearly_check_in_which_neither_the_code_nor_the_logs_can_be_looked_at(
    partner: Partner, monkeypatch: pytest.MonkeyPatch, applies: bool  # noqa: F811
) -> None:
    """#552 and #502 and #507 together. The search holds the send while it runs, and both failures
    hold nobody up. The known problem in the code does, if its item applies this year. The new files
    were looked at, so the date moves."""
    case = partner.case  # noqa: F811
    await partner.code("acme/a")
    await partner.answer(False, "uses_jdbc")
    await partner.send()
    during: list[tuple[bool, bool]] = []

    async def broken(*_: Any, **__: Any) -> Any:
        now = await case.now()
        during.append((now.can_send, "still_checking" in now.stops))
        raise PermanentFailure("http_400")

    monkeypatch.setattr(log_checks, "run_log_check", broken)
    partner.no_head = "private_or_missing"
    await _year_passes(case, partner)
    for kind, what in (("demo", "a new demo"), ("diagram", "a new diagram"),
                       ("other", "a new document")):
        await partner.upload(kind, what)
    await partner.settle()
    await partner.confirm_points()
    await partner.answer(applies, "uses_jdbc")
    await partner.settle()
    await partner.offered()
    await partner.again()
    await partner.offered()
    now = await case.now()
    assert len(during) >= 2 and {*during} == {(False, True)}
    assert (now.cycle["origin"], now.cycle["commit_sha"]) == ("renewal", None)
    assert {w["state"] for w in now.work if w["kind"] in ("log_check", "repo_review")} == {"failed"}
    if applies:
        assert now.stops == ["must_pass_conflict"] and _status(now, DRIVER) == "conflict"
        assert stage_and_next_step(now)[1].item_id == DRIVER
        partner.no_head, partner.bad = None, set()  # fixed, and public again. Still no logs
        await partner.again()
    await partner.send()
    ((later,),) = await case.sql("SELECT next_check_at > NOW() + INTERVAL '330 days'"
                                 " FROM codaf.validations")
    assert later


async def test_a_yearly_check_with_no_look_at_all_moves_no_date(
    partner: Partner, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    """The date falls into an open check, and everything fails for good, the newest commit too. What
    is sent is last year's. The check after it has nothing to send, and still knows the problem."""
    case = partner.case  # noqa: F811
    await partner.code("acme/a")
    await partner.answer(False, "uses_jdbc")
    await partner.send()
    await case.sql("UPDATE codaf.validation_observations SET observed_at = NOW()"
                   " - INTERVAL '340 days'")
    await case.sql("UPDATE codaf.validations SET valid_until = NOW() + INTERVAL '20 days'")

    async def no_access(*_: Any) -> Any:
        raise PermanentFailure("permission_denied")

    Logs(partner, monkeypatch).how, partner.no_head = "broken", "private_or_missing"
    monkeypatch.setattr(handlers._Handlers, "_open", no_access)
    await record.open_resubmit(case.db, case.vid, owner=OWNER)
    await _year_passes(case, partner)
    await partner.again()
    now = await case.now()
    assert (now.cycle["number"], now.cycle["commit_sha"]) == (2, None)
    await partner.send()
    ((due,),) = await case.sql("SELECT next_check_at <= NOW() FROM codaf.validations")
    calls = partner.calls
    await partner.settle()
    await partner.settle()
    await partner.answer(True, "uses_jdbc")
    now = await case.now()
    assert due and (now.cycle["number"], now.cycle["origin"]) == (3, "renewal")
    assert _status(now, DRIVER) in ("conflict", "failed") and partner.calls == calls
    assert not now.can_send and "score_too_low" in now.stops


async def test_a_finding_of_code_that_nobody_can_look_at_again_holds_no_date(
    partner: Partner  # noqa: F811
) -> None:
    """#560: it still counts, but there is no code to look at. The date is of what was looked at,
    or the next yearly check would open at once, each time."""
    case, says = partner.case, partner.says  # noqa: F811
    partner.bad = set()
    now = await case.now()
    item = next(r.item.id for r in now.results if not r.item.must_pass
                and r.status != "not_applicable" and any("repo" in g for g in r.item.proof))
    partner.says = lambda i, read: (
        "contradicts" if i == item and read == _commit("acme/a") else says(i, read))
    await partner.code("acme/a")
    await partner.send()
    await case.sql("UPDATE codaf.validation_observations SET observed_at = NOW()"
                   " - INTERVAL '340 days'")
    await case.sql("UPDATE codaf.validations SET valid_until = NOW() + INTERVAL '20 days'")
    await record.open_resubmit(case.db, case.vid, everything=True, owner=OWNER)
    partner.no_head = "private_or_missing"
    await partner.settle()
    bundle = await partner.upload("repo_bundle", "another bundle")
    await record.set_source(case.db, case.vid, file_id=bundle, owner=OWNER)
    await record.remove_file(case.db, case.vid, bundle, owner=OWNER)
    await partner.settle()
    now = await case.now()
    assert now.cycle["repo"] is now.cycle["source_file_id"] is None
    assert [o["item_id"] for o in compared.of_older_code(now)] == [item]
    await partner.send()
    ((later,),) = await case.sql("SELECT next_check_at > NOW() + INTERVAL '330 days'"
                                 " FROM codaf.validations")
    assert later


# --- What the partner is told --------------------------------------------------------------------


async def test_the_yearly_check_is_told_once(
    case: Case, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    """Not again when what was sent runs out a month later, not once for each year that passed, and
    nothing is said to need new evidence before the partner showed anything."""
    world = await _sent(case, monkeypatch, "delta_sharing")
    world.says = lambda item, what: "not_found" if what.startswith("log") else "supports"

    async def told() -> list[str]:
        return [a.kind for a in validation_view(await case.now()).alerts]

    for _ in range(2):
        await _year_passes(case, world)
        assert await told() == ["new_check_started"]
        await case.sql("UPDATE codaf.validations SET valid_until = NOW()")
        await world.settle()
        assert await told() == ["new_check_started"]
        await world.upload("demo", "another demo")
        await world.settle()  # its points are not confirmed, so it was not compared
        assert await told() == ["new_check_started"]
        await _show(world)
        assert await told() == ["new_check_started"]
        await _send(case)
        assert await told() == []  # what it asked for is done
        await world.settle()
        assert await told() == []
    await _year_passes(case, world)
    (alert,) = (await case.now()).alerts
    await record.mark_alert_seen(case.db, case.vid, alert["alert_id"], owner=OWNER)
    await case.sql("UPDATE codaf.validations SET valid_until = NOW()")
    await world.settle()
    # Also when another check took the place of this one
    await record.open_resubmit(case.db, case.vid, owner=OWNER)
    await case.sql("DELETE FROM codaf.validation_alerts WHERE kind = 'lapsed'")
    await world.settle()
    assert await told() == []


@pytest.mark.parametrize("first", ["it ran out", "the yearly check", "an open check"])
async def test_what_was_sent_with_old_answers_brings_one_line(
    case: Case, monkeypatch: pytest.MonkeyPatch, first: str  # noqa: F811
) -> None:
    """#549: after a send that held the date (#451) both dates can have passed. Whichever comes
    first, the partner reads one line. Other alerts stay."""
    world = await _sent(case, monkeypatch, "delta_sharing")

    async def told() -> list[str]:
        return [a.kind for a in validation_view(await case.now()).alerts]

    async def runs_out() -> None:
        await case.sql("UPDATE codaf.validations SET valid_until = NOW()")
        await world.settle()
        await world.settle()

    if first == "it ran out":
        await case.sql("UPDATE codaf.validations SET next_check_at = NOW() + INTERVAL '1 day'")
        await runs_out()
        assert await told() == ["time_to_check_again"]
        cycle = (await case.now()).cycle["cycle_id"]
        await record.raise_alert(case.db, cycle, "needs_new_evidence", SHARE)
        await _year_passes(case, world)
        assert await told() == ["needs_new_evidence", "new_check_started"]
    elif first == "an open check":  # it ran out, and then the yearly date falls into the check
        await case.sql("UPDATE codaf.validations SET next_check_at = NOW() + INTERVAL '1 day'")
        await runs_out()
        await record.open_resubmit(case.db, case.vid, owner=OWNER)
        await _year_passes(case, world)
        assert (await case.now()).cycle["origin"] == "resubmit"
        assert await told() == ["time_to_check_again"]
    else:
        await _year_passes(case, world)
        await runs_out()
        assert await told() == ["new_check_started"]


async def test_a_validation_that_ran_out_is_told_if_nothing_else_was(
    case: Case, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    world = await _sent(case, monkeypatch, "delta_sharing")
    await record.open_resubmit(case.db, case.vid, owner=OWNER)
    await case.sql("UPDATE codaf.validations SET valid_until = NOW()")
    await world.settle()
    assert [a.kind for a in validation_view(await case.now()).alerts] == ["time_to_check_again"]


# --- Any order, every partner type ---------------------------------------------------------------


class Logs:
    """The logs as they can be. ``how`` is the state that the next search finds."""

    HOW = ("work", "work", "no warehouse", "stopped", "quiet", "partly quiet", "no access", "slow",
           "broken")

    def __init__(self, world: World, monkeypatch: pytest.MonkeyPatch) -> None:
        self.how, self.world = "work", world
        self._works = log_checks.run_log_check
        monkeypatch.setattr(log_checks, "run_log_check", self.search)

    async def search(self, items: Any, *, user_agent: str | None, **more: Any) -> Any:
        items = list(items)
        seen: dict[str, Any] = {"row_count": 0, "user_agent": user_agent}
        half = [i for i in items if zlib.crc32(i["id"].encode()) % 2]
        error: GatewayError
        if self.how == "no warehouse":
            raise PermanentFailure("no_running_warehouse")
        if self.how == "slow":
            raise TemporaryFailure("http_503")
        if self.how == "broken":
            raise PermanentFailure("http_400")
        if self.how == "work" or self.how == "partly quiet" and not half:
            return await self._works(items, user_agent=user_agent, **more)
        found = await self._works(
            [i for i in items if i not in half], user_agent=user_agent, **more)
        waiting, failed = {}, {}
        if self.how == "quiet":
            error, found, waiting = NoRowsYet("no_rows_yet"), {}, {i["id"]: seen for i in items}
        elif self.how == "partly quiet":
            error, waiting = NoRowsYet("no_rows_yet"), {i["id"]: seen for i in half}
        else:
            stopped = self.how == "stopped"
            code = "warehouse_not_running" if stopped else "needs_grant"
            error = PermanentFailure(code) if stopped else NeedsGrant("GRANT it")
            failed = {i["id"]: code for i in half or items}
            found = found if half else {}
        error.found, error.waiting, error.failed = found, waiting, failed
        raise error


async def test_no_order_of_events_leads_to_a_step_without_its_press(
    case: Case, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    world = World(case, monkeypatch, lambda *_: "supports")
    logs = Logs(world, monkeypatch)
    await case.open()  # the settings
    steps: collections.Counter[str] = collections.Counter()
    opened: set[tuple[str, str]] = set()
    bulk: collections.Counter[str] = collections.Counter()
    told: collections.Counter[str] = collections.Counter()
    asleep: collections.Counter[str] = collections.Counter()
    unknown: collections.Counter[str] = collections.Counter()  # the newest commit
    for seed in range(SEEDS):
        roll = random.Random(seed)  # noqa: S311 - a test
        gone = random.Random(-1 - seed)  # noqa: S311 - so that the other changes stay as they were
        track, salt = TYPES[seed % len(TYPES)], seed
        # Logs that speak against one item while the search waits for others: seldom by chance
        speaks = seed in (3, 7)  # of delta_sharing: in a first check, and in a yearly one
        # Mostly good, so that the later stages are reached too
        good, of_logs = roll.choice((30, 1000)), roll.choice((4, 1000))

        def says(
            item: str, what: str, salt: int = salt, good: int = good, of_logs: int = of_logs,
            speaks: bool = speaks,
        ) -> str:
            if speaks:
                return "contradicts" if what.startswith("log") and item == SHARE else "supports"
            said = zlib.crc32(f"{salt}|{item}|{what}".encode()) % (
                of_logs if what.startswith("log") else good)
            return {0: "contradicts", 1: "not_found", 2: "unusable"}.get(said, "supports")

        world.says, logs.how, did = says, "partly quiet" if speaks else "work", []
        case.vid = await record.create_validation(
            case.db, partner_name="Acme", product_name=f"P{seed}", launched_by=OWNER)

        async def look(did: list[str] = did, seed: int = seed) -> None:
            now = await case.now()
            step = stage_and_next_step(now)[1]
            steps[step.code] += 1
            unknown[now.cycle["origin"]] += bool(compared.of_older_code(now))
            asleep[now.cycle["origin"]] += "check your logs" in step.text and bool(
                compared.answered_against(now))
            opened.add((now.cycle["checklist"] or "", now.cycle["origin"]))
            dates = [a["kind"] for a in now.alerts if a["kind"] in record._DATES]
            assert len(dates) < 2, f"seed {seed}: {did}, {dates}"
            told[now.cycle["origin"]] += len(dates)
            try:
                await world.offered()
            except AssertionError as error:
                raise AssertionError(f"seed {seed}: {did}\n{error}") from error

        async def change(
            what: str, roll: random.Random = roll, did: list[str] = did,
            gone: random.Random = gone,
        ) -> None:
            now, db, vid = await case.now(), case.db, case.vid
            did.append(what)
            world.no_head = "private_or_missing" if gone.random() < 0.3 else None  # (#552)
            with contextlib.suppress(record.RecordError):  # such as a change after a send
                if what == "show":
                    await _show(world)
                elif what == "upload":
                    kind = roll.choice(("demo", "clip", "diagram", "other"))
                    await world.upload(kind, f"f{roll.random()}")
                elif what in ("confirm the rest", "take back"):  # the two presses of #532
                    was, then = ("proposed", "confirmed") if what == "confirm the rest" else (
                        "confirmed", "proposed")
                    await record.answer_points(db, vid, state=then, owner=OWNER, point_ids=[
                        p["point_id"] for p in now.points if p["state"] == was])
                    bulk[what] += 1
                elif what == "remove demo":
                    for f in now.files:
                        if f["kind"] == "demo" and f["state"] != "removed":
                            await record.remove_file(db, vid, f["file_id"], owner=OWNER)
                elif what == "remove" and now.files:
                    fid = roll.choice(now.files)["file_id"]
                    await record.remove_file(db, vid, fid, owner=OWNER)
                elif what == "logs":
                    logs.how = roll.choice(Logs.HOW)
                    did[-1] = f"logs: {logs.how}"
                elif what == "agent":
                    await record.set_user_agent(
                        db, vid, roll.choice(("Acme", "Acme2")), owner=OWNER)
                elif what == "code":
                    await record.set_source(
                        db, vid, repo=roll.choice(("acme/a", "acme/b")), owner=OWNER)
                elif what == "words":
                    text = roll.choice(("It syncs", "It shares"))
                    await record.confirm_expectations(db, vid, text, owner=OWNER)
                elif what == "answer" and now.checklist and now.checklist.facts:
                    fact = roll.choice(now.checklist.facts).id
                    said = now.facts.get(fact)
                    await world.answer(not said["value"] if said else False, fact)
                elif what == "tell":
                    for r in now.results:
                        if r.status in ("open", "unclear"):
                            await record.add_claim(db, vid, r.item.id, "We do", owner=OWNER)
                elif what == "due":  # what is paused goes on now
                    await case.sql("UPDATE codaf.validation_work SET due_at = NOW()"
                                   " WHERE state = 'waiting' AND waiting_for = 'time'")
                elif what == "press":
                    await record.request_check(db, vid, owner=OWNER)
                elif what == "new check":
                    await record.open_resubmit(
                        db, vid, everything=roll.random() < 0.3, owner=OWNER)
                elif what == "ask" and now.cycle["last_sent"]:
                    await record.add_questions(
                        db, vid, [{"words": "Why?", "item_id": None}], owner=OWNER)
                elif what == "send" and now.can_send:
                    await record.mark_sent(db, now.cycle["cycle_id"], owner=OWNER)
                elif what == "ran out":  # after a send if there can be one; the runner tells it
                    if now.can_send:
                        await record.mark_sent(db, now.cycle["cycle_id"], owner=OWNER)
                    await case.sql("UPDATE codaf.validations SET valid_until = NOW()"
                                   " WHERE validation_id = %s", vid)
                    await world.settle()
                elif what == "yearly":
                    await case.sql("UPDATE codaf.validations SET next_check_at = NOW()"
                                   " WHERE validation_id = %s", vid)
                    await record.open_renewal(db, vid)
                else:
                    did.pop()

        await record.confirm_expectations(case.db, case.vid, "It syncs", owner=OWNER)
        await record.confirm_track(case.db, case.vid, track, owner=OWNER)
        if speaks or roll.random() < 0.7:
            await record.set_user_agent(case.db, case.vid, "Acme", owner=OWNER)
        await change("show")
        if seed // len(TYPES) % 2:  # half of them begin in a yearly check, whatever was sent
            cycle = (await case.now()).cycle["cycle_id"]
            await record.mark_sent(case.db, cycle, owner=OWNER)
            for what in ("yearly", "show") if speaks else ("logs", "yearly", "show"):
                await change(what)
                await look()
        for _ in range(10):
            await look()
            await change(roll.choice(
                ("logs",) * 3 + ("press",) * 2 + ("send",) * 4 + ("yearly",) * 3 + ("show",) * 3
                + ("confirm the rest",) * 2 + ("take back",) * 2
                + ("upload", "remove", "remove demo", "agent", "code", "words", "answer", "tell",
                   "due", "new check", "ask", "ran out", "ran out")))
            await look()
            if roll.random() < 0.8:
                await world.settle()
        # Chance never leads to a yearly check of code that spoke against an item and is gone (#552)
        if good == 30 and gone.random() < 0.4:
            did.append("known code, then a year in which nobody can look")
            world.no_head = None
            await record.open_resubmit(case.db, case.vid, owner=OWNER)
            await record.set_source(case.db, case.vid, repo="acme/c", owner=OWNER)
            await world.settle()
            await record.mark_sent(case.db, (await case.now()).cycle["cycle_id"], owner=OWNER)
            logs.how = gone.choice(("broken", "no warehouse", "slow", "no access"))
            for what in ("yearly", "show", "press", "due", "logs", "press"):
                await change(what)
                world.no_head = "private_or_missing"
                await look()
                await world.settle()
                await look()
    # Every partner type had a yearly check, and every kind of step that asks for something came up
    assert {ref.partition("@")[0] for ref, origin in opened if origin == "renewal"} == {*TYPES}
    assert told["first"] and told["renewal"], told
    assert asleep["first"] and asleep["renewal"], asleep
    assert unknown["renewal"], unknown
    assert min(bulk["confirm the rest"], bulk["take back"]) > 5, bulk
    assert {*steps} >= {
        "upload_demo", "upload_diagram", "wait_for_checks", "confirm_points", "answer_question",
        "answer_databricks", "fix_item", "check_again", "review_package", "wait_for_databricks",
    }, steps


SEEDS = 24
