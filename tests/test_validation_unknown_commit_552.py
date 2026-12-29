"""Going back to code without a commit, when its newest one cannot be looked up (#552).

Then the check does not know which commit it is about. What was last found against an item in that
code still counts: otherwise the partner sends a package that does not name a problem that everybody
knew. It holds no send (#567).
"""

from __future__ import annotations

import hashlib
from typing import Any

import pytest

from codaf.api.validations import validation_view
from codaf.validation import compared, package, record
from codaf.validation.checklist import load_ref
from codaf.validation.package import build_manifest
from test_validation_handlers_w9 import OWNER, Case, case, rig  # noqa: F401 - fixtures
from test_validation_order_w9 import World, _commit, _status

DRIVER = "connected.jdbc.driver"
TITLE = next(i.title for i in load_ref("connected_isv@1")[0].items if i.id == DRIVER)


class Partner(World):
    """Everything is shown by files and logs. Only ``bad`` commits speak against the driver."""

    def __init__(self, case: Case, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
        self.bad = {_commit("acme/a"), _commit("bundle a")}
        super().__init__(case, monkeypatch, lambda item, read: (
            "contradicts" if item == DRIVER and read in self.bad else "supports"))

    async def start(self) -> None:
        await self.case.open()
        await record.confirm_expectations(self.case.db, self.case.vid, "It syncs", owner=OWNER)
        await record.set_user_agent(self.case.db, self.case.vid, "Acme", owner=OWNER)
        await self.answer(True, "uses_jdbc")
        self.files = {what: await self.upload(kind, what) for kind, what in (
            ("demo", "a demo"), ("diagram", "a diagram"), ("other", "a document"),
            ("repo_bundle", "bundle a"))}
        await self.settle()
        await self.confirm_points()
        await self.settle()

    async def code(self, what: str) -> None:
        file = next((f["file_id"] for f in (await self.case.now()).files
                     if f["sha256"] == hashlib.sha256(what.encode()).hexdigest()), None)
        await record.set_source(
            self.case.db, self.case.vid, **({"file_id": file} if file else {"repo": what}),
            owner=OWNER)
        await self.settle()

    async def again(self) -> None:
        await record.request_check(self.case.db, self.case.vid, owner=OWNER)
        await self.settle()

    async def between(self, what: str) -> None:
        if what == "a new check":
            await record.open_resubmit(self.case.db, self.case.vid, owner=OWNER)
        elif what == "other types":
            for track in ("built_on", "connected_isv"):
                await record.confirm_track(self.case.db, self.case.vid, track, owner=OWNER)
                await self.settle()
        await self.settle()

    async def send(self, *, problem: bool = False) -> None:
        """Approve what is on screen and send it, as the owner's two presses do. ``problem``: if
        what the code said about the driver is the first thing in it."""
        manifest, sha256 = build_manifest(await self.case.now())
        first = (package.summary_of(manifest) or [])[0]
        assert first["title"] == "To go through with the partner"
        against = [line for line in first["lines"]
                   if line["parts"][0]["text"].startswith("Something speaks against")]
        assert (TITLE in str(against)) is problem
        await package.approve(self.case.db, self.case.vid, sha256, owner=OWNER)

        async def read(path: str, **_: Any) -> Any:
            yield self.names[path].encode()

        async def write(path: str, content: Any, *, size: int) -> None:
            assert len(content.read()) == size

        await package.send(
            self.case.db, self.case.vid, sha256, read_private=read, write_outbox=write,
            owner=OWNER)


@pytest.fixture
async def partner(case: Case, monkeypatch: pytest.MonkeyPatch) -> Partner:  # noqa: F811
    world = Partner(case, monkeypatch)
    await world.start()
    return world


@pytest.mark.parametrize("between", ["nothing", "a new check", "other types"])
@pytest.mark.parametrize("code", ["acme/a", "bundle a"])
async def test_a_known_problem_is_named_when_the_newest_commit_cannot_be_looked_up(
    partner: Partner, code: str, between: str
) -> None:
    await partner.code(code)
    assert _status(await partner.case.now(), DRIVER) == "conflict"
    await partner.code("acme/b")
    assert (await partner.case.now()).can_send
    await partner.between(between)
    partner.no_head = "private_or_missing"
    await partner.code(code)
    await partner.again()
    now = await partner.case.now()
    assert now.cycle["commit_sha"] is None
    assert _status(now, DRIVER) == "conflict"
    await partner.send(problem=True)


@pytest.mark.parametrize("between", ["nothing", "a new check", "other types"])
async def test_only_what_spoke_against_an_item_comes_back(partner: Partner, between: str) -> None:
    """What the code showed may be gone in the commit that nobody could look up."""
    await partner.code("acme/a")
    await partner.code("acme/b")
    await partner.between(between)
    partner.no_head = "private_or_missing"
    await partner.code("ACME/A")  # GitHub takes it for the same repository
    now = await partner.case.now()
    assert now.basis.commit_sha == _commit("acme/a")
    assert [(o["item_id"], o["observation"]) for o in compared.counting(now)
            if o["source"] == "repo"] == [(DRIVER, "contradicts")]


@pytest.mark.parametrize("cleared_in", ["the same check", "a later check"])
@pytest.mark.parametrize("between", ["nothing", "a new check", "other types"])
async def test_a_problem_that_a_later_look_at_the_same_commit_cleared_does_not_come_back(
    partner: Partner, between: str, cleared_in: str
) -> None:
    await partner.code("acme/a")
    if cleared_in == "a later check":
        await partner.between("a new check")
    bad, partner.bad = partner.bad, set()
    # Another description is a reason to ask about the same commit again
    await record.confirm_expectations(partner.case.db, partner.case.vid, "Other", owner=OWNER)
    await partner.again()
    assert _status(await partner.case.now(), DRIVER) == "verified"
    await partner.code("acme/b")
    await partner.between(between)
    partner.bad, partner.no_head = bad, "private_or_missing"
    await partner.code("acme/a")
    await partner.again()
    now = await partner.case.now()
    assert _status(now, DRIVER) == "verified"
    assert now.can_send


@pytest.mark.parametrize("why", ["private_or_missing", "no_head"])
async def test_the_partner_waits_for_the_look_up_and_is_held_no_longer(
    partner: Partner, why: str
) -> None:
    await partner.code("acme/a")
    await partner.code("acme/b")
    await partner.between("a new check")
    partner.no_head = why
    await record.set_source(partner.case.db, partner.case.vid, repo="acme/a", owner=OWNER)

    async def step() -> Any:
        await partner.offered()  # and the page has what it asks for
        return validation_view(await partner.case.now()).next_step

    assert "still_checking" in (await partner.case.now()).stops
    assert (await step()).code == "wait_for_checks"
    await partner.settle()
    once = await step()
    assert once.code == "review_package" and "You can check again" in once.text
    await partner.again()
    assert "check again" not in (await step()).text
    await partner.send(problem=True)


async def test_the_newest_commit_decides_once_it_can_be_looked_up(partner: Partner) -> None:
    await partner.code("acme/a")
    await partner.code("acme/b")
    await partner.between("a new check")
    partner.no_head = "private_or_missing"
    await partner.code("acme/a")
    assert _status(await partner.case.now(), DRIVER) == "conflict"
    partner.no_head, partner.bad = None, set()
    await partner.again()
    assert _status(await partner.check(), DRIVER) == "verified"
    await partner.send()


async def test_a_bundle_is_a_file_to_remove(partner: Partner) -> None:
    await partner.code("bundle a")
    await partner.code("acme/b")
    partner.no_head = "no_head"
    await partner.code("bundle a")
    await partner.again()
    assert _status(await partner.case.now(), DRIVER) == "conflict"
    await record.remove_file(
        partner.case.db, partner.case.vid, partner.files["bundle a"], owner=OWNER)
    await partner.send()


async def test_code_named_while_the_partner_type_was_another_one(partner: Partner) -> None:
    """The items of the other type are not those that the problem is about."""
    await partner.code("acme/a")
    await partner.code("acme/b")
    partner.no_head = "private_or_missing"
    await record.confirm_track(partner.case.db, partner.case.vid, "built_on", owner=OWNER)
    await partner.code("acme/a")
    await record.confirm_track(partner.case.db, partner.case.vid, "connected_isv", owner=OWNER)
    await partner.settle()
    assert _status(await partner.case.now(), DRIVER) == "conflict"


@pytest.mark.parametrize("between", ["nothing", "a new check"])
@pytest.mark.parametrize(
    ("order", "status"), [("bad, good", "verified"), ("good, bad", "conflict")])
async def test_the_last_commit_that_was_read_is_the_one_that_stands(
    partner: Partner, order: str, status: str, between: str
) -> None:
    commits = {"bad": _commit("acme/a"), "good": "c" * 40}
    for which in order.split(", "):
        await record.set_source(partner.case.db, partner.case.vid, repo="acme/a",
                                commit_sha=commits[which], owner=OWNER)
        await partner.settle()
    await partner.code("acme/b")
    await partner.between(between)
    partner.no_head = "private_or_missing"
    await partner.code("acme/a")
    await partner.again()
    assert _status(await partner.case.now(), DRIVER) == status


async def test_the_yearly_check_keeps_what_last_years_code_said_against_an_item(
    partner: Partner,
) -> None:
    """Last year the partner sent with a no: the item did not apply. This year it does."""
    await partner.code("acme/a")
    await partner.answer(False, "uses_jdbc")
    assert _status(await partner.case.now(), DRIVER) == "not_applicable"
    await partner.send(problem=True)

    partner.no_head, calls = "private_or_missing", partner.calls
    await partner.case.sql("UPDATE codaf.validations SET next_check_at = NOW()")
    await record.open_renewal(partner.case.db, partner.case.vid)
    await partner.settle()
    now = await partner.case.now()
    # The date alone asks no model and reads no code (#531), and brings no yes from last year
    assert now.cycle["origin"] == "renewal" and partner.calls == calls
    assert not [w for w in now.work if w["kind"] == "repo_review"]
    assert {o["observation"] for o in compared.counting(now) if o["source"] == "repo"} <= {
        "contradicts"}

    for kind, what in (("demo", "a new demo"), ("diagram", "a new diagram"),
                       ("other", "a new document")):
        await partner.upload(kind, what)
    await partner.settle()
    await partner.confirm_points()
    await partner.answer(True, "uses_jdbc")
    await partner.settle()
    await partner.again()
    now = await partner.case.now()
    assert now.cycle["commit_sha"] is None and _status(now, DRIVER) == "conflict"
    await partner.offered()
    await partner.send(problem=True)


@pytest.mark.parametrize("removed", ["before a new check", "after a new check", "in one check"])
async def test_a_bundle_whose_bytes_come_back_while_its_look_up_fails(
    partner: Partner, removed: str
) -> None:
    """The same bytes hold the same commit, so an upload is no new try (#533), and the problem is
    there before the look-up works. The reader is fickle: asked again, it would take it back."""
    db, vid = partner.case.db, partner.case.vid
    await partner.code("bundle a")
    assert _status(await partner.case.now(), DRIVER) == "conflict"
    if removed == "after a new check":
        partner.no_head = "no_head"
        await partner.between("a new check")
    (bundle,) = [f for f in (await partner.case.now()).files if f["kind"] == "repo_bundle"]
    await record.remove_file(db, vid, bundle["file_id"], owner=OWNER)
    if removed == "before a new check":
        await partner.between("a new check")
    assert _status(await partner.case.now(), DRIVER) == "verified"

    partner.no_head, partner.bad = "no_head", set()
    back = await partner.upload("repo_bundle", "bundle a")
    await record.set_source(db, vid, file_id=back, owner=OWNER)
    await partner.settle()
    await partner.again()
    now = await partner.case.now()
    assert now.cycle["commit_sha"] is None and _status(now, DRIVER) == "conflict"
    # A yes counts only where the new check had brought it along before the file was removed
    assert {o["observation"] for o in compared.counting(now) if o["source"] == "repo"} == {
        "contradicts", *(["supports"] if removed == "after a new check" else [])}
    await partner.offered()
    assert now.can_send

    partner.no_head = None
    await partner.again()
    now = await partner.case.now()
    assert now.cycle["commit_sha"] == _commit("bundle a") and _status(now, DRIVER) == "conflict"
    await record.remove_file(db, vid, back, owner=OWNER)
    await partner.send()
