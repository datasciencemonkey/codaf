"""Going back to code without a commit, when its newest one cannot be looked up (#552).

Then the check does not know which commit it is about. What was last found against an item in that
code still counts: otherwise the partner sends a package with a problem that everybody knew.
"""

from __future__ import annotations

import hashlib
import re
from typing import Any

import pytest

from codaf.api.validations import validation_view
from codaf.validation import compared, package, record
from codaf.validation.package import build_manifest
from test_validation_handlers_w9 import OWNER, Case, case, rig  # noqa: F401 - fixtures
from test_validation_order_w9 import World, _commit, _status

DRIVER = "connected.jdbc.driver"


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

    async def send(self) -> None:
        """Approve what is on screen and send it, as the owner's two presses do."""
        sha256 = build_manifest(await self.case.now())[1]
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
async def test_a_known_problem_is_not_sent_when_the_newest_commit_cannot_be_looked_up(
    partner: Partner, code: str, between: str
) -> None:
    await partner.code(code)
    assert _status(await partner.case.now(), DRIVER) == "conflict"
    await partner.code("acme/b")
    assert (await partner.case.now()).can_send
    await partner.between(between)
    partner.no_head = "private_or_missing"
    await partner.code(code)
    await partner.again()  # the app asks for one more try, and after that it goes on
    now = await partner.case.now()
    assert now.cycle["commit_sha"] is None
    with pytest.raises(record.RecordError, match="cannot_send"):
        await partner.send()
    assert _status(now, DRIVER) == "conflict"
