"""Nothing is approved or sent while the logs are really being searched (#502).

Real Postgres, the real runner and the log handler. The search itself is a fake that stops where a
test wants it. When it says that a warehouse took its query: ``test_validation_log_checks_w8``.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any

import pytest

from codaf.api.validations import stage_and_next_step
from codaf.validation import compared, log_checks, package, record, runner
from codaf.validation.gateway import TemporaryFailure
from codaf.validation.package import build_manifest
from test_validation_handlers_w9 import OWNER, Case, case, rig  # noqa: F401 - fixtures
from test_validation_order_w9 import World
from test_validation_yearly_531 import Logs, _send, _show


class Slow:
    """A search that waits before it has a warehouse, and again once a query runs."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, then: Callable[..., Any]) -> None:
        self.asked, self.took, self.look, self.end = (asyncio.Event() for _ in range(4))
        self.then = then
        monkeypatch.setattr(log_checks, "run_log_check", self.search)

    async def search(
        self, items: Any, *, has_warehouse: Callable[[], Awaitable[None]], **more: Any
    ) -> Any:
        self.asked.set()
        await self.look.wait()
        await has_warehouse()
        self.took.set()
        await self.end.wait()
        return await self.then(items, **more)


async def _ready(
    case: Case, monkeypatch: pytest.MonkeyPatch, check: str  # noqa: F811
) -> tuple[World, Callable[..., Any]]:
    """It can be sent, and no warehouse was there to search the logs. Also a search that works."""
    world = World(case, monkeypatch, lambda *_: "supports")
    works = log_checks.run_log_check
    await case.open("delta_sharing")
    await record.confirm_expectations(case.db, case.vid, "It shares", owner=OWNER)
    await record.set_user_agent(case.db, case.vid, "Acme", owner=OWNER)
    Logs(world, monkeypatch).how = "no warehouse"
    await _show(world)
    if check == "a new check":
        await _send(case)
        await record.open_resubmit(case.db, case.vid, owner=OWNER)
        await world.settle()
    # As after a temporary failure, which this fake does not raise
    await case.sql("UPDATE codaf.validation_work SET state = 'waiting', waiting_for = 'time',"
                   " due_at = NOW() + INTERVAL '15 minutes' WHERE kind = 'log_check'"
                   " AND state = 'failed'")
    now = await case.now()
    assert (now.can_send, stage_and_next_step(now)[1].code) == (True, "review_package")
    return world, works


@pytest.mark.parametrize("check", ["the first check", "a new check"])
@pytest.mark.parametrize("ends", ["with an answer", "without a warehouse", "never"])
async def test_nothing_is_sent_while_a_warehouse_searches_and_that_ends_by_itself(
    case: Case, monkeypatch: pytest.MonkeyPatch, check: str, ends: str  # noqa: F811
) -> None:
    world, works = await _ready(case, monkeypatch, check)

    async def stopped(*_: Any, **__: Any) -> Any:
        raise TemporaryFailure("warehouse_not_running")

    slow = Slow(monkeypatch, works if ends == "with an answer" else stopped)
    if ends == "never":
        monkeypatch.setattr(runner, "HANDLER_SECONDS", 2.0)
        monkeypatch.setattr(runner, "LIMIT_GRACE_SECONDS", 0.01)
    named = build_manifest(await case.now())[1]
    await record.request_check(case.db, case.vid, owner=OWNER)
    case.rig.runners[0].kick("test")
    await slow.asked.wait()
    now = await case.now()  # it only asks whether there is a warehouse, which takes a second
    assert (now.can_send, stage_and_next_step(now)[1].code) == (True, "review_package")
    slow.look.set()
    await slow.took.wait()
    now = await case.now()
    assert (now.can_send, now.stops) == (False, ["still_checking"])
    assert stage_and_next_step(now)[1].code == "wait_for_checks"
    await world.offered()
    with pytest.raises(package.CannotSend):
        await package.approve(case.db, case.vid, named, owner=OWNER)
    if ends != "never":
        slow.end.set()
    else:
        await world.settle()
        monkeypatch.setattr(runner, "HANDLER_SECONDS", 0.2)
    await world.settle()
    for _ in runner.RETRY_SECONDS:  # its pauses, which nobody has to press for
        await case.sql("UPDATE codaf.validation_work SET due_at = NOW() WHERE state = 'waiting'")
        await world.settle()
    now = await case.now()
    assert compared.searching(now) == [] and now.can_send, now.stops
    whys = {n["why"] for n in build_manifest(now)[0]["not_compared"] if n["source"] == "log"}
    assert whys == {
        "with an answer": set(), "without a warehouse": {compared.LOGS_NOT_SEARCHED},
        "never": {"The service that reads it could not be reached."}}[ends]
    await package.approve(case.db, case.vid, build_manifest(now)[1], owner=OWNER)


async def test_a_new_try_forgets_that_the_one_before_had_a_warehouse(
    case: Case, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    await _ready(case, monkeypatch, "the first check")
    await case.sql("""UPDATE codaf.validation_work SET input = input || '{"has_warehouse": true}'"""
                   " WHERE kind = 'log_check'")
    assert (await case.now()).can_send  # it waits, so nothing is searched
    slow = Slow(monkeypatch, lambda *_, **__: None)
    await record.request_check(case.db, case.vid, owner=OWNER)
    case.rig.runners[0].kick("test")
    await slow.asked.wait()
    assert (await case.now()).can_send


async def test_logs_that_were_not_searched_are_told_apart_in_the_package(
    case: Case, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    """The page for Databricks can tell it from the source and these words: no other reason has
    them."""
    await _ready(case, monkeypatch, "the first check")
    left = [n for n in build_manifest(await case.now())[0]["not_compared"]
            if n["source"] == "log"]
    assert left and {n["why"] for n in left} == {"No SQL warehouse was running."}
    assert {code for code, why in compared._WHY.items() if why == compared.LOGS_NOT_SEARCHED} == {
        *compared.NO_WAREHOUSE}


async def test_the_first_search_of_a_check_holds_too(
    case: Case, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    """Nothing is known of a warehouse yet, and the package would say that nothing was found."""
    await _ready(case, monkeypatch, "the first check")
    await case.sql("UPDATE codaf.validation_work SET state = 'running', leader_epoch = 1,"
                   " error_code = NULL, waiting_for = NULL, due_at = NULL"
                   " WHERE kind = 'log_check'")
    assert (await case.now()).stops == ["still_checking"]
