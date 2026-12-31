"""Every item that counts is compared with every current piece of evidence that can prove it or
speak against it, whatever the order of answers, files and partner types (#377).

Real Postgres, the real runner and handlers. The readers are fakes whose answer depends only on the
item and on what they read, so the right end result can be worked out without any runner.
"""

from __future__ import annotations

import asyncio
import collections
import contextlib
import dataclasses
import hashlib
import json
import random
import re
import secrets
import zlib
from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import httpx
import httpx2
import openai
import pytest

from codaf.api.validations import _manifest_view, validation_view
from codaf.validation import (
    compared,
    demo,
    diagram,
    handlers,
    log_checks,
    record,
    repo_source,
    review,
    rewording,
    runner,
)
from codaf.validation.file_checks import CheckedFile
from codaf.validation.gateway import PermanentFailure, TemporaryFailure
from codaf.validation.log_checks import CHECKS
from codaf.validation.next_step import _asked_otherwise, _not_compared
from codaf.validation.package import build_manifest
from codaf.validation.status import FILE_SOURCES, Observation, _answers, evaluate, score
from test_validation_handlers_w9 import OWNER, Case, case, rig  # noqa: F401 - fixtures
from test_validation_review_w3 import _tree

PATTERNS, SETUP, FACT = (
    "delta_sharing.patterns", "delta_sharing.guided_setup", "embeds_sharing")
CLIPS = ("demo", "clip")
TYPO, NO_COMMIT = "acme/typo", "0" * 40  # code that nobody can read (#560)
Said = Callable[[str, str], str]


STEPS = {
    "describe_expectations", "upload_demo", "upload_diagram", "wait_for_files", "wait_for_demo",
    "confirm_track", "wait_for_checks", "check_again", "review_package",
    "send_package", "wait_for_databricks",
}


class World:
    """A validation whose readers answer with ``says(item, what is read)``. ``during`` runs while a
    reader is at work, which is when the owner can get in between."""

    def __init__(self, case: Case, monkeypatch: pytest.MonkeyPatch, says: Said) -> None:  # noqa: F811
        self.case, self.says, self.calls, self.reads = case, says, 0, 0
        self.names: dict[str, str] = {}  # path in the volume -> what is in it
        self.points = 1
        self.during: Callable[[str, str], Awaitable[None]] | None = None
        self.no_head: str | None = None  # why the newest commit cannot be looked up

        async def answer(item: Any, read: str, words: str = "") -> tuple[str, dict[str, Any]]:
            self.calls += not read.startswith("log ")  # calls of a model
            if self.during is not None:
                await self.during(item["id"], read)
            return self.says(item["id"], read), {"read": read, "words": words}

        async def opened(_: Any, file: Any, token: str) -> tuple[bytes, CheckedFile]:
            clip = file["name"].endswith(".mp4")
            return self.names[file["volume_path"]].encode(), (
                CheckedFile("video/mp4", 10.0, True) if clip else CheckedFile("image/png"))

        async def points(*_: Any, **__: Any) -> Any:
            self.reads += 1
            return [{"start_s": 1, "what": "It syncs", "evidence": ""}] * self.points, {}

        async def track(*_: Any, **__: Any) -> Any:
            return "delta_sharing", "It shares"

        async def head(source: str | Path) -> str:
            if self.no_head is not None or source == TYPO:
                raise repo_source.RepoSourceError(self.no_head or "private_or_missing")
            return _commit(source if isinstance(source, str) else source.read_text())

        @contextlib.asynccontextmanager
        async def tree(source: str, commit: str) -> AsyncIterator[str]:
            if commit == NO_COMMIT:
                raise repo_source.RepoSourceError("commit_not_found")
            yield commit

        async def logs(items: Any, *, user_agent: str | None, **_: Any) -> Any:
            found = {}
            for item in items:
                agent = user_agent if CHECKS[item["id"]].tables else None
                said, _none = await answer(item, f"log {agent}")
                found[item["id"]] = said, {"user_agent": agent, "read": f"log {agent}"}
            return found

        set_source = record.set_source
        # Each time that code was named by its commit: validation, commit, check, when
        self.named: list[tuple[str, str, int, Any]] = []

        async def named(db: Any, vid: str, *, commit_sha: str | None = None, **what: Any) -> bool:
            changed = await set_source(db, vid, commit_sha=commit_sha, **what)
            if changed and commit_sha is not None:
                self.named += await case.sql(
                    "SELECT validation_id, commit_sha, number, clock_timestamp() FROM"
                    " codaf.validation_cycles WHERE validation_id = %s ORDER BY number DESC"
                    " LIMIT 1", vid)
            return changed

        monkeypatch.setattr(record, "set_source", named)
        moments = compared.moments_that_count

        def of_the_clip(now: record.Snapshot, file_id: str | None = None) -> Any:
            """One without a clip (by hand, or of a clip that is gone) is asked with, but it is no
            evidence, so the fake answer does not depend on it."""
            own = [p for p in now.points if file_id is None or p["file_id"] == file_id]
            return moments(dataclasses.replace(now, points=own), file_id)

        monkeypatch.setattr(compared, "moments_that_count", of_the_clip)
        monkeypatch.setattr(handlers._Handlers, "_open", opened)
        monkeypatch.setattr(demo, "read_points", points)
        monkeypatch.setattr(demo, "propose_track", track)
        monkeypatch.setattr(demo, "match", lambda content, _s, item, words, points, **k: answer(
            item, _watched(content.decode(), [p["what"] for p in points]), words))
        monkeypatch.setattr(diagram, "read_diagram", lambda content, _m, item, words, **k: answer(
            item, content.decode(), words))
        monkeypatch.setattr(review, "review_item", lambda tree, item, words, **k: answer(
            item, tree, words))
        monkeypatch.setattr(repo_source, "resolve_head", head)
        monkeypatch.setattr(repo_source, "commit_tree", tree)
        monkeypatch.setattr(log_checks, "run_log_check", logs)

    async def upload(self, kind: str, what: str, name: str = "a") -> str:
        """``clip``: a clip uploaded as another file."""
        fid = f"{self.case.vid}-{len(self.names)}"
        path = f"/Volumes/main/pf/private/{fid}"
        self.names[path] = what
        await record.receive_file(
            self.case.db, self.case.vid, file_id=fid, kind="other" if kind == "clip" else kind,
            name=f"{name}.mp4" if kind in CLIPS else f"{name}.png", media_type=None,
            size_bytes=len(what),
            sha256=hashlib.sha256(what.encode()).hexdigest(), volume_path=path, owner=OWNER)
        return fid

    async def again(self, roll: random.Random) -> None:
        """Remove a file, and upload the same bytes under a new name, often as another kind."""
        file = roll.choice((await self.case.now()).files)
        if file["state"] != "removed":
            await record.remove_file(self.case.db, self.case.vid, file["file_id"], owner=OWNER)
        kinds = CLIPS if file["name"].endswith(".mp4") else ("other", "diagram")
        await self.upload(roll.choice(kinds), self.names[file["volume_path"]], "again")

    async def another_set(self, roll: random.Random) -> None:
        """Take back the moments of a demo, remove it, upload the same bytes, and answer its
        moments otherwise."""
        db, vid, now = self.case.db, self.case.vid, await self.case.now()
        file = roll.choice([f for f in now.files if f["name"].endswith(".mp4")])
        mine = [p["point_id"] for p in now.points
                if p["file_id"] == file["file_id"] and p["state"] == "confirmed"]
        with contextlib.suppress(record.RecordError):  # one with other words is not taken back
            await record.answer_points(db, vid, state="proposed", point_ids=mine, owner=OWNER)
        if file["state"] != "removed":
            await record.remove_file(db, vid, file["file_id"], owner=OWNER)
        fid = await self.upload("demo", self.names[file["volume_path"]], "another set")
        await self.settle()
        for p in (await self.case.now()).points:
            if p["file_id"] == fid:
                await record.update_point(
                    db, vid, p["point_id"], state=roll.choice(("confirmed", "dismissed")),
                    owner=OWNER)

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

    async def check(self, *, some_failed: bool = False) -> record.Snapshot:
        """The result is the one of comparing everything with everything, now, in one go.
        ``some_failed``: only that what is missing for that is what the package says is missing."""
        now = await self.case.now()
        assert now.checklist is not None
        await self.told(now)
        await self.known(now)
        # The runner's SQL guard and the rule over the snapshot say the same (#513)
        live = await self.case.sql(
            "SELECT w.work_id FROM codaf.validation_work w JOIN codaf.validation_cycles c"  # noqa: S608
            f" USING (cycle_id) WHERE c.cycle_id = %s AND {runner._LIVE}", now.cycle["cycle_id"])
        assert {i for i, in live} == {
            w["work_id"] for w in now.work if now.is_open and compared.goes_on(now, w["input"])}
        read: list[tuple[str, str, str, str | None]] = []  # source, subject, what is read, agent
        # A file that was here before keeps its first answer (#533). Also with other moments, but
        # only of a clip that was another file in between, or whose moments were read again
        ways = {sha: (kinds, times) for sha, kinds, times in await self.case.sql(
            "SELECT f.sha256, array_agg(DISTINCT f.kind), count(DISTINCT w.work_id)"
            " FROM codaf.validation_files f JOIN codaf.validation_cycles c USING (cycle_id)"
            " LEFT JOIN codaf.validation_work w ON w.kind = 'read_demo'"
            " AND w.input ->> 'file_id' = f.file_id WHERE c.validation_id = %s GROUP BY 1",
            self.case.vid)}
        same_moments = {f["file_id"] for f in now.files if ways[f["sha256"]] == (["demo"], 1)}

        def keeps(o: dict[str, Any], what: str | None) -> bool:
            return o["item_id"] in compared.compared(now, o["source"], o["subject"]) and (
                o["subject"] not in same_moments or o["evidence"]["read"] == what)

        first = {(o["item_id"], o["subject"]): o for o in now.observations
                 if o["observation"] != "unusable"}
        first = {key: o for key, o in first.items() if "from_file" in o["evidence"]}
        for f in now.files:
            if f["state"] == "checked" and f["kind"] != "repo_bundle":
                source = "demo" if f["name"].endswith(".mp4") else record.FILE_SOURCE[f["kind"]]
                what = self.names[f["volume_path"]]
                read.append((source, f["file_id"], _watched(what, [
                    p["detail"] or p["title"] for p in now.points
                    if p["state"] != "dismissed" and p["file_id"] == f["file_id"]
                ]) if source == "demo" else what, None))
        if now.cycle["repo"]:
            commit = _commit(now.cycle["repo"])
            read.append(("repo", commit, commit, None))
        product = now.validation["user_agent_product"]
        full = []
        for r in now.results:
            for source, subject, what, agent in read:
                if any(source in group for group in r.item.proof):
                    kept = first.get((r.item.id, subject))
                    if kept and not keeps(kept, what):
                        kept = None  # another moment since, or everything is asked again
                    full.append(Observation(
                        len(full), r.item.id, source, subject,
                        kept["observation"] if kept else self.says(r.item.id, what),
                        {"user_agent": agent}))
                elif kept := first.get((r.item.id, subject)):  # only what speaks against it
                    assert kept["observation"] == "contradicts"
                    full.append(Observation(
                        len(full), r.item.id, source, subject, "contradicts", {}))
            if r.item.id in CHECKS and any("log" in group for group in r.item.proof):
                agent = product if CHECKS[r.item.id].tables else None
                if product or not CHECKS[r.item.id].tables:
                    full.append(Observation(len(full), r.item.id, "log", "",
                                            self.says(r.item.id, f"log {agent}"),
                                            {"user_agent": agent}))
        reads = {(source, subject): what for source, subject, what, _ in read}
        # No answer yet, or the last one was about other moments
        last = {(o["item_id"], o["source"], "" if o["source"] == "log" else o["subject"],
                 o["evidence"].get("user_agent")): "what it was" if "from_file" in o["evidence"]
                and keeps(o, reads.get((o["source"], o["subject"])))
                else None if "from_file" in o["evidence"] else o["evidence"].get("read")
                for o in now.observations if o["observation"] != "unusable"
                # A search of the check before counts, and is made again
                and not (o["source"] == "log" and o["evidence"].get("from_check"))
                # Nor is a look at a commit an answer about the newest one, which is not known
                and not (o["source"] == "repo" and now.cycle["commit_sha"] is None)
                and not o["evidence"].get("ask_again")}
        due = {r.item.id for r in now.results if r.status != "not_applicable"}
        proof = {r.item.id: r.item.proof for r in now.results}
        missing = {
            (o.item_id, o.source, o.subject if o.source in FILE_SOURCES else None) for o in full
            if o.item_id in due and any(o.source in group for group in proof[o.item_id])
            and last.get(
                (o.item_id, o.source, o.subject, o.evidence.get("user_agent")), "nothing"
            ) not in ("what it was", reads.get(
                (o.source, o.subject), f"log {o.evidence.get('user_agent')}"))
        }
        said = {(m["item_id"], m["source"], m["file_id"]) for m in compared.not_compared(now)}
        assert said == missing
        if some_failed:
            return now
        right = evaluate(now.checklist.items, full, now.basis)
        counts = {r.item.id for r in right if r.status != "not_applicable"}
        seen = [Observation(o["observation_id"], o["item_id"], o["source"], o["subject"],
                            o["observation"], o["evidence"]) for o in now.observations]
        got, want = _answers(seen, now.basis), _answers(full, now.basis)
        assert {i: got.get(i) for i in counts} == {i: want.get(i) for i in counts}
        assert [(r.item.id, r.status) for r in now.results] == [
            (r.item.id, r.status) for r in right]
        assert now.score.shown == score(right).shown and now.comparison is None
        return now


    async def offered(self) -> None:
        """Whatever the step asks for, the page has it, and it does something (#531). What the
        page draws from these fields is held by ``frontend/src/validation/offers.test.tsx``."""
        now = await self.case.now()
        view = validation_view(now)
        step, state = view.next_step, {w["state"] for w in now.work}
        said = f"{view.stage}, {step.code}: {step.text} (note: {view.check_note})"
        # The three things, waits, confirming, the review and the send: never an item, an answer,
        # code or logs (#567)
        assert step.code in STEPS and (step.item_id, step.fact_id) == (None, None), said
        assert not re.search(r"\b(code|repository|logs|warehouse|prove)\b", step.text, re.I), said
        # One yes for all (#567): never to what something speaks against, or while a file is read
        against = {i.item_id for i in view.items if i.status in ("failed", "conflict")}
        listed = {line.item_id for line in view.unseen or ()}
        assert not listed & against and not (listed and compared.being_read(now)), said
        # A press on "Check again". None: something goes on or waits to
        would = record.check_would(now)
        if re.search("check again", step.text, re.IGNORECASE):  # the note takes the button's place
            assert view.check_note is None and now.is_open, said
            assert would is None and state & {"waiting", "ready", "running"} or would, said
        there = {
            "review_package": view.can_send, "send_package": view.can_send,
        }
        assert there.get(step.code, True), said
        if step.code.startswith("wait_for_") and now.is_open:
            assert state & {"ready", "running", "waiting"}, said

    def four_states(self, now: record.Snapshot) -> None:
        """Yes, no, not answered, removed (#532): one of a removed clip is not asked about."""
        for p in now.points:
            gone = record.clip_withdrawn(p, now.files)
            assert not (p["state"] == "proposed" and gone is not False), p

    async def known(self, now: record.Snapshot) -> None:
        """What is known to speak against an item of this checklist counts until there is a reason
        for the opposite: a look that was made after it (a copy of an answer is none), or a source
        that is gone. So a known failure never turns into "can send" by itself."""
        self.four_states(now)
        if now.checklist is None:
            return
        manifest, _ = build_manifest(now)
        mine = {i["id"] for i in manifest["items"]}
        shas = {f["sha256"] for f in now.files if f["state"] == "checked"}
        # A search for another User-Agent is no later look at this one's logs
        agent = now.basis.user_agent_product or ""
        looks = await self.case.sql(
            "SELECT o.item_id, CASE WHEN f.sha256 IS NULL THEN o.source ELSE 'file' END,"
            " COALESCE(f.sha256, CASE WHEN o.source = 'repo' THEN o.subject END, ''),"
            " max(o.observation_id) FROM codaf.validation_observations o"
            " JOIN codaf.validation_cycles c USING (cycle_id)"
            " LEFT JOIN codaf.validation_files f ON f.file_id = o.subject"
            " WHERE c.validation_id = %s AND NOT o.evidence ?| ARRAY['from_check', 'from_file']"
            " AND o.observation <> 'unusable' AND (o.source <> 'log' OR COALESCE("
            " o.evidence ->> 'user_agent', %s) = %s) GROUP BY 1, 2, 3",
            self.case.vid, agent, agent)
        newest = {(item, source, about): number for item, source, about, number in looks}
        # The same bytes speak against it now, as another kind of evidence (#533)
        still = {(i["id"], f["sha256"]) for i in manifest["items"] for e in i["evidence"]
                 for f in now.files if e["observation"] == "contradicts"
                 and f["file_id"] == e.get("file_id")}
        # A yearly check asks about each file again, so an upload in it brings nothing back
        ((yearly,),) = await self.case.sql(
            "SELECT COALESCE(max(number), 0) FROM codaf.validation_cycles"
            " WHERE validation_id = %s AND origin = 'renewal'", self.case.vid)
        for e in manifest["earlier_contradictions"]:
            for item in e["items"]:
                if item["id"] not in mine or e["why"] == compared._OTHER_AGENT:
                    continue
                if e["sha256"] and e["sha256"] not in shas or e["commit_sha"]:  # the code: below
                    continue
                about = e["sha256"] or ""
                (against,) = (await self.case.sql(
                    "SELECT max(o.observation_id) FROM codaf.validation_observations o"
                    " JOIN codaf.validation_cycles c USING (cycle_id)"
                    " LEFT JOIN codaf.validation_files f ON f.file_id = o.subject"
                    " WHERE c.validation_id = %s AND o.item_id = %s AND o.source = %s"
                    " AND o.observation = 'contradicts'"
                    " AND NOT o.evidence ?| ARRAY['from_check', 'from_file']"
                    " AND (%s = '' OR f.sha256 = %s OR o.subject = %s) AND (o.source <> 'log'"
                    " OR COALESCE(o.evidence ->> 'user_agent', %s) = %s)", self.case.vid,
                    item["id"], e["source"], about, about, about, agent, agent))[0]
                if against is None:
                    continue  # only under another User-Agent
                if (item["id"], e["sha256"]) in still or e["sha256"] and e["check"] < yearly:
                    continue
                kind = "file" if e["sha256"] else e["source"]
                assert newest[item["id"], kind, about] > against, (item["id"], e["why"])
        # The code (#560): this check's answer about the commit named now decides. Without one, the
        # last answer about this repository counts, and the last one about any code. The last code
        # is the one that was named last, also if its answers were there already. A yes is only
        # one of the check that has it
        read: dict[str, list[tuple[str, str]]] = {}
        for item, repo, said in await self.case.sql(
            "SELECT o.item_id, lower(w.input ->> 'repo'), o.observation"
            " FROM codaf.validation_observations o JOIN codaf.validation_work w USING (work_id)"
            " JOIN codaf.validation_cycles c ON c.cycle_id = o.cycle_id"
            " WHERE c.validation_id = %s AND o.source = 'repo' AND o.observation <> 'unusable'"
            " ORDER BY GREATEST((SELECT max(r.created_at)"
            " FROM codaf.validation_work r JOIN codaf.validation_cycles rc USING (cycle_id)"
            " WHERE rc.validation_id = c.validation_id AND r.kind = 'repo_review'"
            " AND r.input ->> 'commit_sha' = o.subject"
            " AND (o.observation = 'contradicts' OR rc.cycle_id = o.cycle_id)),"
            " (SELECT max(n.at) FROM unnest(%s::text[], %s::int[], %s::timestamptz[])"
            " AS n (sha, number, at) WHERE n.sha = o.subject"
            " AND (o.observation = 'contradicts' OR n.number = c.number))) NULLS FIRST,"
            " o.observed_at, o.observation_id", self.case.vid, *([
                n[i] for n in self.named if n[0] == self.case.vid] for i in (1, 2, 3))):
            read.setdefault(item, []).append((repo, said))
        against = set()
        for item, answers in read.items():
            exact = [o["observation"] for o in now.observations if o["item_id"] == item
                     and o["source"] == "repo" and o["subject"] == now.cycle["commit_sha"]
                     and o["observation"] != "unusable"]
            same = [said for repo, said in answers if repo == now.cycle["repo"]]
            if "contradicts" in (exact[-1:] or same[-1:] + [answers[-1][1]]):
                against.add(item)
        assert {o["item_id"] for o in compared.counting(now) if o["source"] == "repo"
                and o["observation"] == "contradicts"} == against & mine

    async def told(self, now: record.Snapshot) -> None:
        """Nothing that ever spoke against an item leaves the package without a word (#439): it is
        under the item, or among the earlier ones, and never in both."""
        manifest, _ = build_manifest(now)
        shas = {f["file_id"]: f["sha256"] for f in manifest["files"]}
        # A file that is here is never said to be gone, whatever it was called before (#509)
        assert not {f["sha256"] for f in manifest["withdrawn_files"]} & set(shas.values())
        for e in manifest["earlier_contradictions"]:
            assert e["sha256"] is None or (e["sha256"] in shas.values()) == (e["file_id"] in shas)
            assert e["why"] != "The file was removed." or e["sha256"] not in shas.values()
        still = {
            (i["id"], e["source"], e.get("commit_sha", manifest["commit_sha"])
             if e["source"] == "repo" else shas.get(e.get("file_id"), ""))
            for i in manifest["items"] for e in i["evidence"] if e["observation"] == "contradicts"
        }
        earlier = [
            (i["id"], e["source"], e["sha256"] or e["commit_sha"] or "")
            for e in manifest["earlier_contradictions"] for i in e["items"]
        ]
        # Each only once. The logs can have one of each: for the User-Agent before, and for this
        once = [key for key in earlier if key[1] != "log"]
        assert len(once) == len(set(once)) and not still.intersection(once)

        assert {
            (item, source, sha or commit if source in (*FILE_SOURCES, "repo") else "")
            for item, source, sha, commit in await self.case.sql(
                "SELECT DISTINCT o.item_id, o.source, f.sha256, o.subject"
                " FROM codaf.validation_observations o JOIN codaf.validation_cycles c"
                " USING (cycle_id) LEFT JOIN codaf.validation_files f ON f.file_id = o.subject"
                " WHERE c.validation_id = %s AND o.observation = 'contradicts'", self.case.vid)
        } == {*earlier, *still}


def _watched(clip: str, moments: list[str]) -> str:
    """What a clip's answer depends on."""
    return " | ".join([clip, *moments])


def _commit(source: str) -> str:
    return f"{zlib.crc32(source.encode()):040x}"


def _hashed(item: str, what: str) -> str:
    said = zlib.crc32(f"{item}|{what}".encode()) % 7
    return "contradicts" if said == 0 else "supports" if said < 5 else "not_found"


async def _small(before: str, after: str) -> Any:
    return "small"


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

    async def and_then(self: Any, *given: Any) -> Any:
        async for found in each(self, *given):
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
    assert (await world.check()).score.shown > 0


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


@pytest.mark.parametrize(("between", "named"), [
    ("nothing", False), ("a new check", False), ("another type", False), ("a new check", True)])
async def test_going_back_to_earlier_code_brings_back_what_spoke_against_an_item(
    case: Case, monkeypatch: pytest.MonkeyPatch, between: str, named: bool  # noqa: F811
) -> None:
    """In a later check too, and whether or not the new look at it can be made. ``named``: the
    commit itself is asked for."""
    item, first = "connected.jdbc.driver", _commit("acme/a")
    fixed = False
    world = World(case, monkeypatch, lambda i, what: (
        "contradicts" if (i, what) == (item, first) and not fixed else "supports"))

    async def code(repo: str) -> None:
        await record.set_source(
            case.db, case.vid, repo=repo, commit_sha=_commit(repo) if named else None, owner=OWNER)
        await world.settle()

    await case.open()
    await code("acme/a")
    assert _status(await world.check(), item) == "failed"
    await code("acme/b")
    assert _status(await world.check(), item) == "verified"
    if between == "a new check":
        await record.open_resubmit(case.db, case.vid, owner=OWNER)
    elif between == "another type":
        for track in ("built_on", "connected_isv"):
            await record.confirm_track(case.db, case.vid, track, owner=OWNER)
            await world.settle()
    await world.settle()

    async def fail(item: str, read: str) -> None:
        raise PermanentFailure("http_400")

    world.during = fail
    await code("acme/a")
    now = await case.now()
    await world.known(now)
    assert _status(now, item) == "failed"
    # Not what spoke for the others: an old yes proves nothing once a new look was due
    back = {o["item_id"] for o in now.observations if o["evidence"].get("ask_again")}
    assert back == (set() if between == "nothing" else {item})
    # It is asked again, and the new answer is the one that counts
    world.during, fixed = None, True
    await record.request_check(case.db, case.vid, owner=OWNER)
    await world.settle()
    assert _status(await case.now(), item) == ("failed" if between == "nothing" else "verified")


# --- What was never compared, and what was already answered ---------------------------------------


async def test_check_costs_nothing_when_nothing_changed(
    case: Case, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    world = World(case, monkeypatch, _hashed)
    await case.open("delta_sharing")
    await world.upload("demo", "good")
    await world.upload("clip", "bad")
    await world.settle()
    await world.confirm_points()
    await world.settle()

    async def check() -> int:
        before = world.calls
        await record.request_check(case.db, case.vid, owner=OWNER)
        await world.settle()
        await world.check()
        return world.calls - before

    before = await world.check()
    assert {r.status for r in before.results} & {"failed", "conflict"}
    note = validation_view(before).check_note
    assert note is not None and "only searches your logs again" in note
    assert [await check(), await check()] == [0, 0]
    # Confirmed again as it is, or a moment of one clip changed: only that clip is read again
    (point,) = (await case.now()).points
    before_calls = world.calls
    await record.update_point(
        case.db, case.vid, point["point_id"], state="confirmed", owner=OWNER)
    await world.settle()
    assert world.calls == before_calls
    await record.update_point(
        case.db, case.vid, point["point_id"], state="confirmed", detail="More", owner=OWNER)
    await world.settle()
    counts = sum(r.status != "not_applicable" and any("demo" in g for g in r.item.proof)
                 for r in (await world.check()).results)
    assert world.calls - before_calls == counts
    # Other words in the question: worth asking again, for what is not proven yet
    await record.confirm_expectations(case.db, case.vid, "Something else", owner=OWNER)
    now = await case.now()
    assert validation_view(now).check_note is None
    assert 0 < await check() <= 2 * counts
    assert await check() == 0


async def test_an_answer_that_cannot_be_used_is_asked_for_three_times_at_most(
    case: Case, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    world = World(case, monkeypatch, lambda item, what: (
        "unusable" if (item, what) == (PATTERNS, "bad") else "supports"))
    await case.open("delta_sharing")
    await world.upload("clip", "good")
    await world.upload("clip", "bad")
    await world.settle()
    asked = []
    for _ in range(4):
        before = world.calls
        await record.request_check(case.db, case.vid, owner=OWNER)
        await world.settle()
        asked.append(world.calls - before)
    assert asked == [1, 1, 0, 0]
    now = await world.check(some_failed=True)
    view = validation_view(now)
    assert (view.check_note or "").startswith("Nothing changed since the last check")
    (missing,) = view.not_compared or []
    assert missing.item_ids == [PATTERNS] and "no usable answer" in missing.why


@pytest.mark.parametrize("again", ["works", "fails"])
async def test_a_file_that_was_never_compared_does_not_go_out_without_a_word(
    case: Case, monkeypatch: pytest.MonkeyPatch, again: str  # noqa: F811
) -> None:
    world = World(case, monkeypatch, lambda *_: "supports")
    await case.open("delta_sharing")
    await world.upload("clip", "good")
    await world.settle()

    async def fail(item: str, what: str) -> None:
        raise PermanentFailure("http_400")

    await record.confirm_expectations(case.db, case.vid, "It shares", owner=OWNER)
    world.during = fail
    late = await world.upload("clip", "bad")
    await world.settle()
    now = await world.check(some_failed=True)
    assert _status(now, PATTERNS) == "verified"
    said = _not_compared(now)
    assert "You can check again" in said and "a.mp4" not in said
    world.during = None if again == "works" else fail
    await record.request_check(case.db, case.vid, owner=OWNER)
    await world.settle()
    now = await world.check(some_failed=True)
    assert not _not_compared(now)
    manifest, _ = build_manifest(now)
    listed = manifest["not_compared"]
    assert _manifest_view(manifest).not_compared == validation_view(now).not_compared
    if again == "works":
        assert listed == []
        return
    (one,) = listed
    assert (one["source"], one["file_id"]) == ("demo", late) and PATTERNS in one["item_ids"]
    assert one["why"] == "The check did not finish because of an error."


async def test_a_moment_changed_back_during_one_comparison_is_compared_as_it_is(
    case: Case, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    """One row answers the same item about one moment, another, and the first again."""
    world = World(case, monkeypatch, _hashed)
    await case.open("delta_sharing")
    await world.upload("demo", "good")
    await world.settle()
    (point,) = (await case.now()).points
    wording, reads = iter(("two", "one")), dict[str, list[str]]()

    async def edit(item: str, what: str) -> None:
        reads.setdefault(item, []).append(what.removeprefix("good | "))
        if item == next(iter(reads)) and (new := next(wording, None)):
            if new == "one":  # what is stored now is about another moment than the one there is
                assert item not in compared.compared(await case.now(), "demo", point["file_id"])
            await record.update_point(
                case.db, case.vid, point["point_id"], state="confirmed", detail=new, owner=OWNER)

    world.during = edit
    await record.update_point(
        case.db, case.vid, point["point_id"], state="confirmed", detail="one", owner=OWNER)
    await world.settle()
    assert next(iter(reads.values())) == ["one", "two", "one"]
    now = await world.check()
    # An answer from before is not enough: the last one is what counts
    assert PATTERNS in compared.compared(now, "demo", point["file_id"])
    back = [o for o in now.observations if o["item_id"] == next(iter(reads))]
    without = dataclasses.replace(
        now, observations=[o for o in now.observations if o is not back[-1]])
    assert next(iter(reads)) not in compared.compared(without, "demo", point["file_id"])
    # One for the moment as it was read, and this one
    assert len([w for w in (await case.now()).work if w["kind"] == "match_evidence"]) == 2


async def test_a_changed_question_makes_check_ask_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """If this fails, a reader sends its model something else now: raise ``READER_VERSION``, and
    then change both values here. It hashes the real requests, the words built in code and the
    tools of the code review included. The models are in ``asked_with`` themselves."""
    monkeypatch.setattr(secrets, "token_hex", lambda *_: "tag")
    sent: list[Any] = []

    def refuse(request: Any) -> Any:
        body = json.loads(request.content)
        sent.append({k: body[k] for k in ("messages", "tools") if k in body})
        kind = httpx if isinstance(request, httpx.Request) else httpx2
        return kind.Response(400, json={"error": {"message": "no"}})

    item = {"id": "i", "title": "The title", "question": "The question?"}
    given: Any = {"host": "https://x.example.com", "token": "t",
                  "transport": httpx.MockTransport(refuse)}
    moments = [{"start_s": 1, "what": "It syncs"}]
    readers = [
        demo.match(b"clip", 5.0, item, "The words", moments, **given),
        *(diagram.read_diagram(b"file", kind, item, "The words", **given)
          for kind in ("image/png", "application/pdf", "text/plain")),
        review.review_item(
            _tree(tmp_path, {"app.py": "A = 1\n"}), item, "The words", token="t",  # noqa: S106
            workspace_host="https://x.example.com", model="m",
            transport=httpx2.MockTransport(refuse)),
    ]
    for reader in readers:
        with pytest.raises((PermanentFailure, openai.BadRequestError)):
            await reader
    assert len(sent) == len(readers)
    digest = hashlib.sha256(json.dumps(sent, sort_keys=True).encode()).hexdigest()[:16]
    assert (compared.READER_VERSION, digest) == (2, "54b1c1ada62c3b5f")


async def test_what_an_answer_was_asked_with(
    case: Case, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    """Each thing in a question changes its own part, for the readers that are sent it."""
    await case.open("delta_sharing")
    fid = await case.upload("demo", "a.mp4", b"1", checked=True)
    await record.add_point(case.db, case.vid, title="In the clip", file_id=fid, owner=OWNER)

    async def parts() -> dict[str, list[str]]:
        now = await case.now()
        return {source: compared.asked_with(now, source, fid).split(":")
                for source in ("demo", "document", "repo")}

    async def changed(before: dict[str, list[str]]) -> dict[str, list[int]]:
        after = await parts()
        return {s: [n for n in range(3) if before[s][n] != after[s][n]] for s in before}

    before = await parts()
    await record.add_point(case.db, case.vid, title="By hand", owner=OWNER)
    assert await changed(before) == {"demo": [1], "document": [], "repo": []}
    before = await parts()
    await record.add_point(case.db, case.vid, title="More in the clip", file_id=fid, owner=OWNER)
    assert await changed(before) == {"demo": [0], "document": [], "repo": []}
    before = await parts()
    await record.confirm_expectations(case.db, case.vid, "New words", owner=OWNER)
    assert await changed(before) == {"demo": [1], "document": [1], "repo": [1]}
    # The model that is really used, also when nothing names one
    monkeypatch.delenv("CODAF_ORCHESTRATOR_MODEL", raising=False)
    before = await parts()
    monkeypatch.setattr(compared, "DEFAULT_MAIN_AGENT_MODEL", "another-default")
    assert await changed(before) == {"demo": [], "document": [], "repo": [2]}
    before = await parts()
    monkeypatch.setenv("CODAF_ORCHESTRATOR_MODEL", "chosen")
    assert await changed(before) == {"demo": [], "document": [], "repo": [2]}
    assert compared.review_model() == "chosen"
    before = await parts()
    monkeypatch.setattr(compared, "EVIDENCE_MODEL", "another")
    assert await changed(before) == {"demo": [2], "document": [2], "repo": []}


@pytest.mark.parametrize("again", ["works", "fails", "is unusable"])
@pytest.mark.parametrize("change", ["expectations", "a moment by hand"])
async def test_changed_words_ask_for_one_more_check(
    case: Case, monkeypatch: pytest.MonkeyPatch, change: str, again: str  # noqa: F811
) -> None:
    bad = False
    world = World(case, monkeypatch, lambda *_: "unusable" if bad else "supports")
    await case.open("delta_sharing")
    await world.upload("clip", "good")
    await world.settle()
    before, calls = await world.check(), world.calls
    assert _asked_otherwise(before) == ""

    async def reword(text: str) -> None:
        if change == "expectations":
            await record.confirm_expectations(case.db, case.vid, text, owner=OWNER)
        else:
            await record.add_point(case.db, case.vid, title=text, owner=OWNER)
        await world.settle()

    await reword("New words")
    now = await world.check()  # the answers still count, and nothing was asked by itself
    assert world.calls == calls
    assert [r.status for r in now.results] == [r.status for r in before.results]
    assert "You can check again" in _asked_otherwise(now)

    async def fail(item: str, what: str) -> None:
        raise PermanentFailure("http_400")

    world.during, bad = fail if again == "fails" else None, again == "is unusable"
    await record.request_check(case.db, case.vid, owner=OWNER)
    await world.settle()
    now = await case.now()
    assert _asked_otherwise(now) == ""  # once, whatever came of it
    assert [r.status for r in now.results] == [r.status for r in before.results]
    assert world.calls == calls + (1 if again == "fails" else calls)
    # The owner is not asked for anything because the app has a new reader
    with monkeypatch.context() as patch:
        patch.setattr(compared, "READER_VERSION", 99)
        assert _asked_otherwise(now) == "" and record.check_would(now) is not None
    await reword("Other words")
    assert _asked_otherwise(await case.now()) != ""


async def test_changed_words_are_not_asked_for_while_a_paused_comparison_will_ask(
    case: Case, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    world = World(case, monkeypatch, lambda *_: "supports")
    await case.open("delta_sharing")
    await world.upload("clip", "good")
    await world.settle()
    error: type[Exception] = TemporaryFailure

    async def fail(item: str, what: str) -> None:
        raise error("http_503")

    world.during = fail
    for words in ("New words", "Other words"):
        await record.confirm_expectations(case.db, case.vid, words, owner=OWNER)
        assert (_asked_otherwise(await case.now()) == "") is (words == "Other words")
        await record.request_check(case.db, case.vid, owner=OWNER)
        await world.settle()
    # The same row took on the newest words. It fails for good with those, so once was enough
    error = PermanentFailure
    await record.request_check(case.db, case.vid, owner=OWNER)
    await world.settle()
    now = await case.now()
    assert [w["state"] for w in now.work if w["kind"] == "match_evidence"] == ["done", "failed"]
    assert _asked_otherwise(now) == ""


async def test_the_package_stays_the_same_while_a_reader_pauses_and_tries_again(
    case: Case, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    """A short problem must not end an approval."""
    World(case, monkeypatch, _hashed)
    await case.open()
    await record.set_user_agent(case.db, case.vid, "Acme", owner=OWNER)
    await case.upload("other", "a.md", b"1", checked=True)
    await case.sql("UPDATE codaf.validation_cycles SET repo = 'acme/a', commit_sha = %s", "a" * 40)
    await record.request_check(case.db, case.vid, owner=OWNER)
    seen = set()
    for state, waits, error in (
        ("ready", None, None), ("running", None, None), ("waiting", "time", "http_503"),
        ("waiting", "time", None), ("waiting", "owner", "http_401"), ("ready", None, None),
    ):
        await case.sql(
            "UPDATE codaf.validation_work SET state = %s, waiting_for = %s, error_code = %s,"
            " due_at = CASE WHEN %s = 'time' THEN NOW() END,"
            " leader_epoch = CASE WHEN %s = 'running' THEN 1 END",
            state, waits, error, waits, state)
        now = await case.now()
        missing = compared.not_compared(now)
        assert {m["source"] for m in missing} == {"document", "repo", "log"}
        assert all(m["row"]["state"] == state for m in missing)
        seen.add(build_manifest(now)[1])
    assert len(seen) == 1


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
            observation="supports",
            evidence={"asked_with": compared.asked_with(await case.now(), "document", fid)})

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
        world.points = roll.choice((0, 1, 2))
        case.vid = await record.create_validation(
            case.db, partner_name="Acme", product_name=f"P{seed}", launched_by=OWNER)
        did: list[str] = []
        small = roll.random() < 0.5
        gone = random.Random(-1 - seed)  # noqa: S311 - so that the other changes stay as they were

        async def change(
            when: str = "between", what: str | None = None, roll: random.Random = roll,
            did: list[str] = did, small: bool = small, gone: random.Random = gone,
        ) -> None:
            now = await case.now()
            what = what or roll.choice(
                ("answer",) * 6 + ("upload",) * 3 + ("moment",) * 2
                + ("type",) * 3 + ("again",) * 2 + (
                    "remove", "code", "logs", "points", "check", "words", "new check", "yearly",
                    "points at once", "another set") + ("taken back",) * 3)
            did.append(what)
            with contextlib.suppress(record.RecordError):  # such as an answer before a type
                if what == "answer" and now.checklist and now.checklist.facts:
                    fact = roll.choice(now.checklist.facts).id
                    said = now.facts.get(fact)
                    await world.answer(not said["value"] if said else False, fact)
                elif what == "upload" and len(now.files) < 4:
                    await world.upload(
                        roll.choice(("demo", "clip", "diagram", "other")), f"f{roll.random()}")
                elif what == "again" and now.files:
                    await world.again(roll)
                elif what == "another set" and when == "between" and any(  # it lets readers end
                    f["name"].endswith(".mp4") for f in now.files
                ):
                    await world.another_set(roll)
                elif what == "remove" and now.files:
                    fid = roll.choice(now.files)["file_id"]
                    await record.remove_file(case.db, case.vid, fid, owner=OWNER)
                elif what == "type":
                    await record.confirm_track(case.db, case.vid, roll.choice(
                        ("delta_sharing",) * 3 + ("built_on",) * 3 + ("connected_isv",)),
                        owner=OWNER)
                elif what == "code":
                    repo, nobody = roll.choice(("acme/a", "acme/b")), gone.random()
                    await record.set_source(
                        case.db, case.vid, repo=TYPO if nobody < 0.2 else repo,
                        commit_sha=NO_COMMIT if nobody > 0.8 else
                        _commit(repo) if 0.2 < nobody < 0.4 else None, owner=OWNER)
                elif what == "logs":
                    await record.set_user_agent(
                        case.db, case.vid, roll.choice(("Acme", "Acme2")), owner=OWNER)
                elif what == "points":
                    await world.confirm_points()
                elif what in ("points at once", "taken back"):
                    was, then = ("proposed", "confirmed") if what == "points at once" else (
                        "confirmed", "proposed")
                    await record.answer_points(
                        case.db, case.vid, state=then, owner=OWNER,
                        point_ids=[p["point_id"] for p in now.points if p["state"] == was])
                elif what == "words":
                    await record.confirm_expectations(
                        case.db, case.vid, roll.choice(("It syncs", "It shares")), owner=OWNER)
                    if small:  # the same verdict for a whole validation (#514)
                        await rewording.judge_saved(
                            case.db.connection, case.vid, owner=OWNER, ask=_small)
                elif what == "yearly":
                    await case.sql("UPDATE codaf.validations SET next_check_at = NOW()"
                                   " WHERE validation_id = %s", case.vid)
                    await record.open_renewal(case.db, case.vid)
                elif what == "new check":
                    await record.open_resubmit(
                        case.db, case.vid, everything=roll.random() < 0.3, owner=OWNER)
                elif what == "check":
                    await record.request_check(case.db, case.vid, owner=OWNER)
                elif what == "moment" and not now.points:
                    await record.add_point(case.db, case.vid, title="by hand", owner=OWNER)
                elif what == "moment":  # few words, so that one is changed back too
                    await record.update_point(
                        case.db, case.vid, roll.choice(now.points)["point_id"],
                        state=roll.choice(("confirmed", "confirmed", "dismissed")),
                        detail=roll.choice(("one", "two")), owner=OWNER)
                else:
                    return
                done[f"{what}, {when}"] += 1

        async def between(
            item: str, what: str, roll: random.Random = roll, busy: asyncio.Lock = busy,
            change: Any = change,
        ) -> None:
            if roll.random() < 0.2 and not busy.locked():
                async with busy:
                    await change("during")
            if roll.random() < 0.03:
                done["failed"] += 1
                raise PermanentFailure("http_400")

        await record.confirm_track(
            case.db, case.vid, roll.choice(("delta_sharing", "built_on")), owner=OWNER)
        await world.upload("demo", f"first {seed}")
        world.during = between
        try:
            for _ in range(6):
                world.no_head = "private_or_missing" if gone.random() < 0.3 else None
                await change()
                await world.known(await case.now())  # also before anything was looked at again
                await world.offered()
                if roll.random() < 0.6:
                    await world.settle()
                    await world.known(await case.now())
                    await world.offered()
            # Chance seldom goes back to code that is gone by then (#552)
            first, second = gone.sample(("acme/a", "acme/b"), 2)
            last = gone.choice((
                (first, None, "private_or_missing"), (TYPO, None, None), (second, NO_COMMIT, None)))
            back = [(first, None, None), (second, None, None), last]
            if gone.random() < 0.5:
                # Its answers are there already, so naming its commit asks for no look
                back.insert(2, (first, gone.choice((None, _commit(first))), None))
            for repo, commit, world.no_head in back if gone.random() < 0.4 else ():
                did.append(f"{repo} {commit}" if commit else repo)
                await record.set_source(
                    case.db, case.vid, repo=repo, commit_sha=commit, owner=OWNER)
                await world.settle()
                await change()
                await world.settle()
                now = await case.now()
                await world.known(now)
                await world.offered()
                done["older code counts"] += bool(compared.of_older_code(now))
            # Seldom one after the other above, and each order can leave a point without a state
            await world.settle()
            steps = ("points at once", "remove", "taken back", "another set",
                     *(("words",) if small else ()))
            for what in roll.sample(steps, len(steps)):
                await change(what=what)
                world.four_states(await case.now())
                await world.offered()
                await world.settle()
                await world.offered()
        except AssertionError as error:
            raise AssertionError(f"seed {seed}: {did}\n{error}") from error
        await world.settle()
        if seed % 2:  # with the others the result is the same (#567)
            await world.confirm_points()
            await world.settle()
        world.during = world.no_head = None
        cycle = (await case.now()).cycle
        if TYPO == cycle["repo"] or NO_COMMIT == cycle["commit_sha"]:  # a mistake is put right
            done["a mistake"] += 1
            await record.set_source(case.db, case.vid, owner=OWNER, repo=(
                "acme/a" if cycle["repo"] == TYPO else cycle["repo"]))
            await world.settle()
        try:
            now = await world.check(some_failed=True)
            missed = compared.not_compared(now)
            done["missed at the end"] += bool(missed)
            # It asks for one more try of what failed once, and no more after that
            assert (not _not_compared(now)) == all(m["tries"] >= 2 for m in missed)
            if small and now.is_open:
                said = now.validation["expectations"]
                await record.confirm_expectations(
                    case.db, case.vid, "It shares" if said == "It syncs" else "It syncs",
                    owner=OWNER)
                await rewording.judge_saved(
                    case.db.connection, case.vid, owner=OWNER, ask=_small)
            for _ in range(2):  # a demo that could not be read is read first
                await record.request_check(case.db, case.vid, owner=OWNER)
                await world.settle()
            now = await world.check()
            before = world.calls
            # The moments that are still open count already: a yes to them asks nobody (#567)
            done["open at the end"] += any(p["state"] == "proposed" for p in now.points)
            await world.confirm_points()
            await world.settle()
            assert world.calls == before
            # Check also asked again what was answered before the words changed
            due = {r.item.id for r in now.results if r.status != "not_applicable"}
            newest = {(o["item_id"], o["subject"]): o["evidence"]["words"]
                      for o in now.observations if o["source"] in (*FILE_SOURCES, "repo")
                      and o["item_id"] in due and o["subject"] in (
                          *now.basis.checked_files, now.basis.commit_sha)}
            # A finding of a kind of evidence that cannot prove the item is not asked about again
            asked = {r.item.id: {s for group in r.item.proof for s in group} for r in now.results}
            sources = {o["subject"]: o["source"] for o in now.observations}
            old = {key for key, words in newest.items()
                   if words != (now.validation["expectations"] or "")
                   and sources[key[1]] in asked[key[0]]}
            assert small or not old
            done["kept after a small change"] += bool(old)
            # Only what is settled was kept: nothing that speaks against an item, or is still open
            assert {_status(now, item) for item, _ in old} <= {"verified", "partly"}
            assert not {(o["item_id"], o["subject"]) for o in compared.counting(now)
                        if o["observation"] == "contradicts"} & old
            assert (record.check_would(now) or set()) <= {"log_check"}
            await record.request_check(case.db, case.vid, owner=OWNER)
            await world.settle()
            await world.check()
            assert world.calls == before
        except AssertionError as error:
            raise AssertionError(f"seed {seed}: {did}\n{error}") from error
    # Whether a seed ends with a moment still open depends on when its readers end. So one end
    # has them open for certain: a yes to them asks nobody, because they count already (#567)
    world.during = world.no_head = None
    world.points = 2
    case.vid = await record.create_validation(
        case.db, partner_name="Acme", product_name="Open", launched_by=OWNER)
    await record.confirm_track(case.db, case.vid, "built_on", owner=OWNER)
    await world.upload("demo", "open at the end")
    await world.settle()
    now = await world.check()
    assert [p["state"] for p in now.points] == ["proposed", "proposed"]
    done["open at the end"] += 1
    before = world.calls
    await world.confirm_points()
    await world.settle()
    assert world.calls == before
    assert len(done) == 37 and min(done.values()) >= 1, done  # each change, at both times


async def test_no_order_clears_a_finding_by_uploading_the_same_bytes_again(
    case: Case, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    """The reader is fickle (#533): asked once more about the same bytes, it takes back what it
    said against an item. No change of words or moments here, and nothing is asked again on
    purpose: those may ask once more. The moments of a clip that is gone are words in every later
    check, and going back to a type asks again for other words. So there is no change of the type
    where there are moments."""
    asked: collections.Counter[tuple[str, str]] = collections.Counter()

    def says(item: str, what: str) -> str:
        key = item, what.split(" | ")[0]
        asked[key] += 1
        first = zlib.crc32("|".join(key).encode()) % 3 == 0 and asked[key] == 1
        return "contradicts" if first else "supports"

    world = World(case, monkeypatch, says)
    await case.open()
    found = came_back = 0
    for seed in range(SEEDS // 2):
        roll, did = random.Random(seed), list[str]()  # noqa: S311 - a test
        asked.clear()
        world.points = seed % 2
        case.vid = await record.create_validation(
            case.db, partner_name="Acme", product_name=f"F{seed}", launched_by=OWNER)
        await record.confirm_track(case.db, case.vid, "delta_sharing", owner=OWNER)

        async def holds(did: list[str] = did, seed: int = seed) -> None:
            nonlocal found, came_back
            now = await case.now()
            here = {f["file_id"]: f["sha256"] for f in now.files if f["state"] == "checked"}
            against = {(o["item_id"], here[o["subject"]]) for o in compared.counting(now)
                       if o["observation"] == "contradicts" and o["subject"] in here}
            known = {(item, sha) for item, sha in await case.sql(
                "SELECT o.item_id, f.sha256 FROM codaf.validation_observations o"
                " JOIN codaf.validation_files f ON f.file_id = o.subject"
                " JOIN codaf.validation_cycles c ON c.cycle_id = f.cycle_id"
                " WHERE c.validation_id = %s AND o.observation = 'contradicts'", case.vid)}
            items = {r.item.id for r in now.results}
            assert against == {(i, sha) for i, sha in known
                               if i in items and sha in here.values()}, f"seed {seed}: {did}"
            found += len(against)
            came_back += sum("from_file" in o["evidence"] for o in now.observations)

        for _ in range(8):
            broken = roll.random() < 0.25  # then no reader gives an answer until the next step
            what = roll.choice(("upload", "again", "again", "remove", "check", "new check", "type",
                                "answer"))
            did.append(f"{what}, broken" if broken else what)
            world.during = AsyncMock(
                side_effect=PermanentFailure("http_400")) if broken else None
            now = await case.now()
            with contextlib.suppress(record.RecordError):
                if what == "upload":
                    await world.upload(roll.choice((*CLIPS, "other", "diagram")), f"f{len(did)}")
                elif what == "again" and now.files:
                    await world.again(roll)
                elif what == "remove" and now.files:
                    await record.remove_file(
                        case.db, case.vid, roll.choice(now.files)["file_id"], owner=OWNER)
                elif what == "check":
                    await record.request_check(case.db, case.vid, owner=OWNER)
                elif what == "new check":
                    await record.open_resubmit(case.db, case.vid, owner=OWNER)
                elif what == "type" and not world.points:
                    await record.confirm_track(case.db, case.vid, roll.choice(
                        ("delta_sharing", "built_on")), owner=OWNER)
                elif what == "answer" and now.checklist and now.checklist.facts:
                    await world.answer(
                        roll.random() < 0.5, roll.choice(now.checklist.facts).id)
            await world.settle()
            await world.confirm_points()
            await world.settle()
            await holds()
    assert found and came_back


SEEDS = 40
