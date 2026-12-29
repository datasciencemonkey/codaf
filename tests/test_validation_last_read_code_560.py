"""One rule for what the code said (#560).

What the last code that was read said against an item counts until the code named now has been read
and compared with it. It does not matter what that code is called, or why it could not be read.
"""

from __future__ import annotations

from typing import Any

import pytest

from codaf.api.validations import validation_view
from codaf.validation import compared, record
from codaf.validation.gateway import AccessDenied, PermanentFailure
from codaf.validation.package import build_manifest, pages_of
from test_validation_handlers_w9 import OWNER, case, rig  # noqa: F401 - fixtures
from test_validation_order_w9 import NO_COMMIT, TYPO, _commit, _status
from test_validation_unknown_commit_552 import (  # noqa: F401 - a fixture
    DRIVER,
    TITLE,
    Partner,
    partner,
)

NOBODY_CAN_READ: dict[str, dict[str, Any]] = {
    "another name": {"repo": TYPO},
    "no such commit": {"repo": "acme/a", "commit_sha": NO_COMMIT},
    "no such commit of other code": {"repo": "acme/b", "commit_sha": NO_COMMIT},
}


async def _name(partner: Partner, **code: Any) -> None:  # noqa: F811
    await record.set_source(partner.case.db, partner.case.vid, **code, owner=OWNER)
    await partner.settle()


async def _refused(partner: Partner) -> record.Snapshot:  # noqa: F811
    """The item is in conflict, however often the owner checks again, and nothing can be sent."""
    await partner.again()
    await partner.offered()
    now = await partner.case.now()
    with pytest.raises(record.RecordError, match="cannot_send"):
        await partner.send()
    assert _status(now, DRIVER) == "conflict"
    # Nothing that an older code showed counts with it
    assert {(o["item_id"], o["observation"]) for o in compared.counting(now)
            if o["source"] == "repo"} == {(DRIVER, "contradicts")}
    return now


@pytest.mark.parametrize("between", ["nothing", "a new check", "other types"])
@pytest.mark.parametrize("code", NOBODY_CAN_READ)
async def test_code_that_nobody_can_read_clears_nothing(
    partner: Partner, code: str, between: str  # noqa: F811
) -> None:
    await partner.code("acme/a")
    before = partner.calls
    await _name(partner, **NOBODY_CAN_READ[code])
    partner.no_head = "private_or_missing"  # a new check looks for the newest commit
    await partner.between(between)
    partner.no_head = None
    if between != "nothing":
        await _name(partner, **NOBODY_CAN_READ[code])
    await _refused(partner)
    if between == "nothing":
        assert partner.calls == before  # no model is asked for it
    # Other code that was read clears it
    await partner.code("acme/b")
    assert _status(await partner.case.now(), DRIVER) == "verified"
    await partner.send()


async def test_in_the_yearly_check(partner: Partner) -> None:  # noqa: F811
    await partner.code("acme/a")
    await partner.answer(False, "uses_jdbc")
    await partner.send()
    await partner.case.sql("UPDATE codaf.validations SET next_check_at = NOW()")
    await record.open_renewal(partner.case.db, partner.case.vid)
    await partner.settle()
    for kind, what in (("demo", "a new demo"), ("diagram", "a new diagram"),
                       ("other", "a new document")):
        await partner.upload(kind, what)
    await _name(partner, repo=TYPO)
    await partner.confirm_points()
    await partner.answer(True, "uses_jdbc")
    await partner.settle()
    await _refused(partner)


@pytest.mark.parametrize("why", ["another name", "no such commit"])
async def test_a_mistake_in_the_name_is_put_right_by_correcting_it(
    partner: Partner, why: str  # noqa: F811
) -> None:
    await partner.code("acme/b")
    await _name(partner, **NOBODY_CAN_READ[why])
    await partner.again()
    # Nothing was known against the item, so nothing is held against a mistake
    assert (await partner.case.now()).can_send
    await partner.code("acme/a")
    await _name(partner, **NOBODY_CAN_READ[why])
    await partner.offered()
    await _name(partner, repo="acme/b")
    await partner.send()


@pytest.mark.parametrize("between", ["nothing", "a new check"])
async def test_going_back_to_good_code_that_is_gone_clears_nothing(
    partner: Partner, between: str  # noqa: F811
) -> None:
    """That it was good once says nothing about what the partner has now."""
    await partner.code("acme/b")
    await partner.code("acme/a")
    await partner.between(between)
    partner.no_head = "private_or_missing"
    await partner.code("acme/b")
    await _refused(partner)
    partner.no_head = None
    await partner.again()
    await partner.send()


@pytest.mark.parametrize("between", ["nothing", "a new check", "other types"])
@pytest.mark.parametrize("then", ["nothing", "a new check"])
async def test_code_that_the_partner_went_back_to_is_the_last_one(
    partner: Partner, then: str, between: str  # noqa: F811
) -> None:
    """Its answers are there already, so going back may ask no model again."""
    for code in ("acme/a", "acme/b"):
        await partner.code(code)
    await partner.between(between)
    await partner.code("acme/a")
    assert _status(await partner.case.now(), DRIVER) == "conflict"
    await partner.between(then)
    await _name(partner, repo=TYPO)
    await _refused(partner)


@pytest.mark.parametrize("back_to", ["acme/a", "acme/b"])
async def test_code_that_the_partner_went_back_to_but_could_not_be_read_in_this_check(
    partner: Partner, back_to: str  # noqa: F811
) -> None:
    """What the last check knew about it is still a problem, but no yes for this one."""
    other = "acme/b" if back_to == "acme/a" else "acme/a"
    for code in (back_to, other):
        await partner.code(code)
    await partner.between("a new check")

    async def stops(item: str, read: str) -> None:
        raise PermanentFailure("http_400")

    partner.during = stops
    await partner.code(back_to)
    partner.during = None
    assert _status(await partner.case.now(), DRIVER) == "conflict"
    await _name(partner, repo=TYPO)
    await _refused(partner)


async def test_code_that_was_read_for_some_items_only(
    partner: Partner, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    """The rule is about each item: the review stopped before it came to this one."""
    await partner.code("acme/a")

    async def stops(item: str, read: str) -> None:
        if read == _commit("acme/b") and item == DRIVER:
            raise PermanentFailure("http_400")

    partner.during = stops
    await partner.code("acme/b")
    now = await partner.case.now()
    answered = {o["item_id"] for o in now.observations if o["subject"] == _commit("acme/b")}
    assert answered and DRIVER not in answered
    assert _status(now, DRIVER) == "conflict"
    # What it did read counts, a yes too
    assert {o["item_id"] for o in compared.counting(now) if o["source"] == "repo"
            and o["observation"] == "supports"} == answered
    partner.during = None
    await partner.again()
    await partner.send()


async def test_an_answer_that_cannot_be_used_is_no_reading(partner: Partner) -> None:  # noqa: F811
    """The newest look at the code gave nothing, in this check and in the one before."""
    says, unusable = partner.says, {_commit("acme/b")}
    partner.says = lambda item, read: "unusable" if read in unusable else says(item, read)
    await partner.code("acme/a")
    await partner.code("acme/b")
    assert _status(await partner.case.now(), DRIVER) == "conflict"
    await partner.between("other types")
    await _name(partner, repo=TYPO)
    await _refused(partner)


@pytest.mark.parametrize("between", ["nothing", "a new check"])
async def test_a_bundle_and_a_repository_in_turn(
    partner: Partner, between: str  # noqa: F811
) -> None:
    await partner.code("bundle a")
    await partner.between(between)
    await _name(partner, repo=TYPO)
    await _refused(partner)
    # It is still a file to remove, and then it says nothing any more
    step = validation_view(await partner.case.now()).next_step
    assert step.code == "fix_item" and step.text.startswith("A file you uploaded speaks against")
    (bundle,) = [f for f in (await partner.case.now()).files if f["kind"] == "repo_bundle"]
    await record.remove_file(partner.case.db, partner.case.vid, bundle["file_id"], owner=OWNER)
    await partner.send()


@pytest.mark.parametrize("then", ["cannot be read", "is removed"])
async def test_a_bundle_does_not_clear_what_a_repository_said(
    partner: Partner, then: str  # noqa: F811
) -> None:
    await partner.code("acme/a")
    partner.no_head = "no_head"
    await partner.code("bundle a")
    once = (await _step(partner)).text
    assert "Check again" in once and "public" not in once  # no repository is named
    if then == "is removed":
        await record.remove_file(
            partner.case.db, partner.case.vid, partner.files["bundle a"], owner=OWNER)
    await _refused(partner)
    step = validation_view(await partner.case.now()).next_step
    assert (step.code, step.item_id) == ("fix_item", DRIVER)
    assert "Your code spoke against" in step.text and "latest code" not in step.text
    assert "point to the public repository" in step.text.lower()
    partner.no_head = None
    await partner.code("acme/b")
    await partner.send()


# --- What the partner and Databricks read ---------------------------------------------------------


async def _step(partner: Partner) -> Any:  # noqa: F811
    await partner.offered()
    return validation_view(await partner.case.now()).next_step


async def test_a_wrong_name_is_asked_for_at_once(partner: Partner) -> None:  # noqa: F811
    await partner.code("acme/a")
    await _name(partner, repo=TYPO)
    step = await _step(partner)
    assert (step.code, step.item_id) == ("fix_item", DRIVER)  # it has the field for the name
    assert TITLE in step.text and "could not be read" in step.text and "name" in step.text
    assert TYPO not in step.text  # the agent reads the step, and the name is the partner's


async def test_a_time_out_is_no_reason_to_make_the_repository_public(
    partner: Partner,  # noqa: F811
) -> None:
    await partner.code("acme/a")
    await partner.code("acme/b")
    partner.no_head = "timed_out"
    await partner.code("acme/a")
    waits = await _step(partner)
    assert (waits.who, waits.code) == ("app", "wait_for_checks")
    assert "could not be read" in waits.text and "again by itself" in waits.text
    await partner.case.sql("UPDATE codaf.validation_work SET state = 'failed', due_at = NULL,"
                           " waiting_for = NULL WHERE kind = 'repo_review'"
                           " AND state = 'waiting'")
    once = await _step(partner)
    assert once.code == "check_again" and "could not be read" in once.text
    await partner.case.sql(
        "INSERT INTO codaf.validation_work (work_id, cycle_id, team_id, launched_by, kind, state,"
        " error_code, input) SELECT 'second', cycle_id, team_id, launched_by, kind, 'failed',"
        " error_code, input FROM codaf.validation_work WHERE error_code = 'timed_out'")
    twice = await _step(partner)
    assert twice.code == "fix_item" and "could not be read" in twice.text
    assert not any("public" in s.text.partition("If it is gone")[0] for s in (waits, once, twice))


async def test_two_reviews_without_access_say_that_the_code_was_not_read(
    partner: Partner,  # noqa: F811
) -> None:
    await partner.code("acme/a")

    async def refused(item: str, read: str) -> None:
        raise AccessDenied("needs_grant")

    partner.during = refused
    await partner.code("acme/b")
    assert "Ask an admin" in (await _step(partner)).text
    await partner.again()
    twice = await _step(partner)
    assert twice.code == "fix_item" and "could not be read" in twice.text
    assert "admin" in twice.text


async def test_the_package_says_which_code_a_finding_is_from(
    partner: Partner,  # noqa: F811
) -> None:
    await partner.code("acme/a")
    await partner.between("a new check")
    await _name(partner, repo=TYPO)
    manifest, _ = build_manifest(await partner.case.now())
    (said,) = [e for i in manifest["items"] if i["id"] == DRIVER for e in i["evidence"]
               if e["source"] == "repo"]
    assert (said["commit_sha"], said["from_check"]) == (_commit("acme/a"), 1)
    assert manifest["commit_sha"] is None
    assert {m["why"] for m in manifest["not_compared"] if m["source"] == "repo"} == {
        "The code could not be read."}
    pages = pages_of(manifest)
    assert pages is not None
    for page in pages.values():
        assert f"commit {_commit('acme/a')}" in page
    assert not [e for e in manifest["earlier_contradictions"] if e["source"] == "repo"]
    assert "acme" not in str({k: v for k, v in manifest.items() if k != "partner_name"})
