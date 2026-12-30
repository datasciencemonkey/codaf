"""The runner's handlers on real Postgres (#377), with a fake workspace behind HTTP: what each
reader's outcome does to the record. What the readers themselves decide is tested with them."""

from __future__ import annotations

import asyncio
import hashlib
import json
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import httpx2
import openai
import psycopg
import pytest

from codaf.validation import demo, handlers, log_checks, record, repo_source, review
from codaf.validation.gateway import (
    AccessDenied,
    AuthExpired,
    PermanentFailure,
    TemporaryFailure,
    storable,
)
from codaf.validation.log_checks import CHECKS
from codaf.validation.repo_source import RepoSourceError
from codaf.validation.runner import Work, WorkEnded
from test_validation_file_checks_w7 import (  # noqa: F401 - bundles is a fixture
    SECRETS,
    bundles,
    mp4,
    mvhd,
    pdf,
    png,
    track,
)
from test_validation_log_checks_w8 import Workspace as LogWorkspace
from test_validation_runner_w9 import OWNER, Rig, rig  # noqa: F401 - rig is a fixture

HOST = "https://workspace.example.com"
PRIVATE = "/Volumes/main/pf/private"
CLIP = mp4(track(b"vide"), track(b"soun"), header=mvhd(10_000))  # ten seconds, with sound
MOMENT = {"start": "0:01", "end": "0:02", "what": "It syncs", "on_screen": "Sync\u202e done"}
SUPPORTS = {"answer": "supports", "moments": [MOMENT]}
SQL, API = "connected.telemetry.sql", "connected.telemetry.api"


class Fake:
    """The workspace: volume files, SQL, and a model whose answers a test gives as a function."""

    def __init__(self) -> None:
        self.files: dict[str, bytes] = {}
        self.sql = LogWorkspace()
        self.volume_status = 200
        self.asked: list[str] = []
        self.tokens: set[str] = set()
        self.model: Callable[[str], Any] = lambda prompt: SUPPORTS

    async def __call__(self, request: httpx.Request) -> httpx.Response:
        self.tokens.add(request.headers["authorization"].removeprefix("Bearer "))
        path = request.url.path
        if path.startswith("/api/2.0/fs/files"):
            content = self.files[path.removeprefix("/api/2.0/fs/files")]
            return httpx.Response(self.volume_status, content=content)
        if path.startswith("/api/2.0/sql"):
            return self.sql(request)
        body = json.loads(request.content)
        parts = body["messages"][-1]["content"]
        if "max_tokens" in body:  # the second count, of the text alone
            return self._reply("", 1000)
        self.asked.append(parts[0]["text"])
        answer = self.model(parts[0]["text"])
        if asyncio.iscoroutine(answer):
            answer = await answer
        if isinstance(answer, Exception):
            raise answer
        if isinstance(answer, httpx.Response):
            return answer
        return self._reply(json.dumps(answer), 1000 + 10 * 105)

    @staticmethod
    def _reply(text: str, tokens: int) -> httpx.Response:
        return httpx.Response(200, json={
            "choices": [{"message": {"content": text}}], "usage": {"prompt_tokens": tokens}})


class Case:
    """One validation, and a runner with the real handlers."""

    def __init__(self, rig: Rig) -> None:  # noqa: F811
        self.rig, self.fake, self.vid, self.passes = rig, Fake(), "", 0
        self.db = rig.pool

    async def open(self, track_id: str | None = "connected_isv") -> None:
        await record.put_settings(
            self.db, private_volume=PRIVATE, outbox_volume="/Volumes/main/pf/outbox",
            warehouse_id="0123456789abcdef", updated_by=OWNER)
        self.vid = await record.create_validation(
            self.db, partner_name="Acme", product_name="Sync", launched_by=OWNER)
        if track_id:
            await record.confirm_track(self.db, self.vid, track_id, owner=OWNER)

    async def upload(self, kind: str, name: str, content: bytes, *, checked: bool = False) -> str:
        fid = f"f{len(self.fake.files)}"
        path = f"{PRIVATE}/validations/{self.vid}/{fid}"
        self.fake.files[path] = content
        await record.receive_file(
            self.db, self.vid, file_id=fid, kind=kind, name=name, media_type="text/lies",
            size_bytes=len(content), sha256=hashlib.sha256(content).hexdigest(),
            volume_path=path, owner=OWNER)
        if checked:
            await self.sql("UPDATE codaf.validation_files SET state = 'checked',"
                           " checked_at = NOW() WHERE file_id = %s", fid)
            await self.sql("DELETE FROM codaf.validation_work")
        return fid

    async def work(self, kind: str, *items: str, **given: Any) -> str:
        """Leave one row of this kind as the only work there is."""
        await self.sql("DELETE FROM codaf.validation_work")
        now = await self.now()
        await self.rig.work(
            "w1", kind, cycle_id=now.cycle["cycle_id"],
            input=json.dumps({"target": "t", "item_ids": items, **given}))
        return "w1"

    async def sql(self, query: str, *args: Any) -> list[Any]:
        cur = await self.rig.conn.execute(query, args)  # type: ignore[arg-type]
        return await cur.fetchall() if cur.description else []

    async def now(self) -> record.Snapshot:
        return await record.get_validation(self.db, self.vid, owner=OWNER)

    async def run(self) -> None:
        """Make one more pass, and wait until it is over."""
        self.passes += 1
        if not self.rig.runners:
            self.rig.make(**handlers.make_handlers(
                self.db, host=HOST, transport=httpx.MockTransport(self.fake)))
            await self.rig.runners[0].start()
        else:
            self.rig.runners[0].kick("test")
        await self.rig.settled(self.passes)

    async def answers(self) -> list[tuple[str, str, str, str]]:
        return [(o["item_id"], o["source"], o["subject"], o["observation"])
                for o in (await self.now()).observations]

    async def needs(self) -> Any:
        return (await self.sql("SELECT input -> 'needs' FROM codaf.validation_work"))[0][0]


@pytest.fixture
def case(rig: Rig) -> Case:  # noqa: F811
    return Case(rig)


# --- From an upload to answers ------------------------------------------------------------------


async def test_a_demo_goes_from_upload_to_answers(case: Case) -> None:
    await case.open(None)
    fid = await case.upload("demo", "demo.mp4", CLIP)

    def model(prompt: str) -> Any:
        if prompt.startswith("This is a recorded product demo. List"):
            return [{"start": "0:03", "what": "Writes a\u0000 table", "evidence": "orders"}]
        if prompt.startswith("Choose the partner type"):
            assert "Writes a table" in prompt and "It syncs data" in prompt
            return {"track": "connected_isv", "reason": "It connects."}
        assert "It syncs data" in prompt
        assert '{"start": "0:03", "what": "Writes a table"}' in prompt
        return SUPPORTS

    case.fake.model = model
    await case.run()
    now = await case.now()
    (file,), (point,) = now.files, now.points
    # Both from the content: the upload said another type, and nothing said a length
    assert (file["state"], file["media_type"], file["duration_s"]) == ("checked", "video/mp4", 10)
    assert (point["title"], point["start_s"], point["state"]) == ("Writes a table", 3, "proposed")
    assert await record.clip_has_sound(case.db, fid) is True
    (read,) = [w for w in now.work if w["kind"] == "read_demo"]
    assert (read["state"], read["input"]["sound_read"]) == ("done", True)

    await record.confirm_expectations(case.db, case.vid, "It syncs data", owner=OWNER)
    await record.update_point(
        case.db, case.vid, point["point_id"], state="confirmed", owner=OWNER)
    await case.run()
    said = (await case.now()).validation
    assert (said["proposed_track"], said["track"]) == ("connected_isv", None)

    await record.confirm_track(case.db, case.vid, "connected_isv", owner=OWNER)
    await case.run()
    now = await case.now()
    assert {w["state"] for w in now.work} == {"done"}
    (wanted,) = [w["input"]["item_ids"] for w in now.work if w["kind"] == "match_evidence"]
    assert sorted(await case.answers()) == [(i, "demo", fid, "supports") for i in sorted(wanted)]
    seen = now.observations[0]["evidence"]
    assert seen["sound_read"] is True and seen["moments"][0]["on_screen"] == "Sync done"
    assert case.fake.tokens == {"token-1"}


@pytest.mark.parametrize(
    ("kind", "name", "content", "source"),
    [
        ("diagram", "a.png", png(), "diagram"),
        ("other", "a.pdf", pdf(), "document"),
        ("other", "clip.mp4", CLIP, "demo"),  # what a file is picks its reader
    ],
)
async def test_the_file_itself_picks_the_reader(
    case: Case, kind: str, name: str, content: bytes, source: str
) -> None:
    await case.open()
    fid = await case.upload(kind, name, content, checked=True)
    await case.work("read_diagram", SQL, file_id=fid)
    case.fake.model = lambda prompt: (
        SUPPORTS if source == "demo"
        else {"answer": "supports", "labels": ["Acme\u0007 Sync"], "page": None})
    await case.run()
    assert await case.answers() == [(SQL, source, fid, "supports")]


@pytest.mark.parametrize("state", ["received", "rejected", "removed"])
async def test_a_file_that_did_not_pass_its_check_is_never_opened(case: Case, state: str) -> None:
    await case.open()
    fid = await case.upload("demo", "demo.mp4", CLIP)
    await case.sql("UPDATE codaf.validation_files SET state = %s, reject_code = 'x'", state)
    now = await case.now()
    work = Work("w1", "match_evidence", now.cycle["cycle_id"], case.vid, OWNER,
                {"file_id": fid, "item_ids": [SQL]}, 0, 0)
    ready = handlers.make_handlers(
        case.db, host=HOST, transport=httpx.MockTransport(case.fake))
    for kind in ("match_evidence", "read_demo", "read_diagram"):
        with pytest.raises(WorkEnded):
            await ready[kind](work, "token-1", None)  # type: ignore[arg-type]
    assert case.fake.tokens == set()  # nothing was asked of the volume or the model


async def test_a_demo_is_compared_with_its_own_moments_but_for_those_left_out(case: Case) -> None:
    await case.open()
    fid, other = [
        await case.upload("demo", f"{n}.mp4", CLIP + b"\0\0\0\x08free" * n, checked=True)
        for n in range(2)]
    for n, (file_id, state) in enumerate(
        ((fid, "confirmed"), (None, "confirmed"), (other, "confirmed"), (fid, "proposed"),
         (fid, "dismissed"))):
        await case.rig.insert(
            "validation_points", point_id=f"p{n}", cycle_id=(await case.now()).cycle["cycle_id"],
            title=f"Point {n}", source="demo", file_id=file_id, state=state,
            team_id="default", launched_by=OWNER)
    await case.work("match_evidence", SQL, file_id=fid)
    await case.run()
    (asked,) = case.fake.asked
    assert [n for n in range(5) if f"Point {n}" in asked] == [0, 1, 3]


async def test_points_that_cannot_be_stored_are_dropped(
    case: Case, monkeypatch: pytest.MonkeyPatch
) -> None:
    await case.open()
    fid = await case.upload("demo", "demo.mp4", CLIP, checked=True)
    await case.work("read_demo", file_id=fid)
    times = [-1, float("nan"), float("inf"), 10.01, None, "2", True, 0, 10]

    async def read(*_: Any, **given: Any) -> Any:
        assert given["has_sound"] is True
        return [*({"start_s": t, "what": f"at {t}", "evidence": "\ud800x"} for t in times),
                {"start_s": 1, "what": " \u200b "}], {}

    monkeypatch.setattr(demo, "read_points", read)
    await case.run()
    now = await case.now()
    assert [(p["title"], p["evidence_text"]) for p in now.points] == [("at 0", "x"), ("at 10", "x")]
    assert "sound_read" not in now.work[0]["input"]


@pytest.mark.parametrize(
    ("kind", "name", "content", "stored", "code"),
    [
        ("other", "client.py", b"print()", None, "type_not_allowed"),
        ("demo", "demo.mp4", CLIP, b"another file", "file_changed"),
        ("demo", "demo.mp4", CLIP, b"x" * 24_000_001, "file_changed"),
        ("repo_bundle", "code.bundle", b"not git", None, None),
        ("other", "notes.md", SECRETS["databricks_pat"].encode(), None, "secret_databricks_pat"),
    ],
    ids=["refused", "changed", "grown", "bundle", "secret"],
)
async def test_a_refused_file_is_rejected_and_is_no_longer_the_source(
    case: Case, kind: str, name: str, content: bytes, stored: bytes | None, code: str | None
) -> None:
    await case.open()
    fid = await case.upload(kind, name, content)
    if kind == "repo_bundle":
        await record.set_source(case.db, case.vid, file_id=fid, owner=OWNER)
    if stored is not None:
        case.fake.files = dict.fromkeys(case.fake.files, stored)
    await case.run()
    now = await case.now()
    assert now.files[0]["state"] == "rejected" and now.cycle["source_file_id"] is None
    assert code is None or now.files[0]["reject_code"] == code
    assert [w["state"] for w in now.work] == ["done"] and case.fake.asked == []


async def test_a_file_changed_after_its_check_is_never_read(case: Case) -> None:
    await case.open()
    fid = await case.upload("demo", "demo.mp4", CLIP, checked=True)
    case.fake.files = dict.fromkeys(case.fake.files, CLIP[:-1] + b"!")
    await case.work("match_evidence", SQL, file_id=fid)
    await case.run()
    row = await case.rig.row()
    assert (row["state"], row["error_code"]) == ("failed", "file_changed")
    assert case.fake.asked == []


def clip(seconds: float, brand: bytes = b"isom") -> bytes:
    return mp4(track(b"vide"), header=mvhd(round(seconds * 1000)), brand=brand)


async def test_all_clips_together_are_at_most_fifteen_minutes(case: Case) -> None:
    await case.open()

    async def add(kind: str, seconds: float, brand: bytes = b"isom") -> tuple[str, str | None]:
        fid = await case.upload(kind, "a.mp4", clip(seconds, brand))
        await case.run()
        (file,) = [f for f in (await case.now()).files if f["file_id"] == fid]
        assert file["duration_s"] == seconds  # also of a refused one, for the page to show
        return file["state"], file["reject_code"]

    refused = ("rejected", "demos_too_long")
    assert await add("demo", 901) == refused
    # A whole second is what counts: exports are often a little longer than they say
    assert await add("demo", 900.9) == ("checked", None)
    assert (await case.now()).demo_seconds_left == 0
    await record.remove_file(case.db, case.vid, "f1", owner=OWNER)
    assert (await case.now()).demo_seconds_left == 900
    # A clip sent as another file is watched like a demo, so it counts like one
    assert await add("other", 600) == ("checked", None)
    assert (await case.now()).demo_seconds_left == 300
    assert await add("demo", 301) == refused
    assert await add("other", 301, b"mp42") == refused
    assert await add("demo", 300) == ("checked", None)
    await record.remove_file(case.db, case.vid, "f2", owner=OWNER)
    assert await add("demo", 301) == ("checked", None)


async def test_two_clips_checked_at_once_cannot_pass_the_limit_together(case: Case) -> None:
    await case.open()
    ids = [await case.upload("demo", f"{n}.mp4", clip(500 + n)) for n in range(4)]
    kept = await asyncio.gather(*(
        record.mark_file_checked(case.db, fid, media_type="video/mp4", duration_s=500 + n)
        for n, fid in enumerate(ids)))
    assert sum(kept) == 1
    assert sorted(f["state"] for f in (await case.now()).files) == ["checked", *["rejected"] * 3]


async def test_a_validation_over_the_limit_goes_on_as_before(case: Case) -> None:
    """What was accepted under another limit is still read, compared and copied to a new check."""
    await case.open()
    fid = await case.upload("demo", "long.mp4", clip(1200), checked=True)
    await case.sql("UPDATE codaf.validation_files SET media_type = 'video/mp4', duration_s = 1200")
    await case.work("match_evidence", SQL, file_id=fid)
    real = case.fake._reply
    case.fake._reply = lambda text, tokens: real(text, tokens + 1200 * 73)  # type: ignore[method-assign]
    await case.run()
    assert await case.answers() == [(SQL, "demo", fid, "supports")]
    now = await case.now()
    assert (now.demo_seconds_left, now.files[0]["state"]) == (0, "checked")
    await record.open_resubmit(case.db, case.vid, owner=OWNER)
    assert [f["state"] for f in (await case.now()).files] == ["checked"]


async def test_files_are_opened_one_at_a_time(
    case: Case, monkeypatch: pytest.MonkeyPatch
) -> None:
    await case.open()
    for n in range(3):
        await case.upload("other", f"{n}.md", b"text %d" % n)
    real, lock, now, most = handlers.check_file, threading.Lock(), 0, 0

    def slow(*args: Any, **kwargs: Any) -> Any:
        nonlocal now, most
        assert threading.current_thread() is not threading.main_thread()
        with lock:
            now += 1
            most = max(most, now)
        time.sleep(0.05)
        with lock:
            now -= 1
        return real(*args, **kwargs)

    monkeypatch.setattr(handlers, "check_file", slow)
    await case.run()
    assert most == 1 and {f["state"] for f in (await case.now()).files} == {"checked"}


async def test_a_check_that_was_given_up_still_keeps_the_next_one_waiting() -> None:
    free, ran = threading.Event(), []

    def slow() -> Any:
        ran.append("slow")
        free.wait(10)

    first = asyncio.create_task(handlers._alone(slow))
    while not ran:
        await asyncio.sleep(0.01)
    skipped = asyncio.create_task(handlers._alone(lambda: ran.append("skipped")))
    last = asyncio.create_task(handlers._alone(lambda: ran.append("last")))
    await asyncio.sleep(0.05)
    first.cancel()
    skipped.cancel()
    await asyncio.sleep(0.05)
    assert ran == ["slow"]  # its thread is still busy
    free.set()
    await last
    assert ran == ["slow", "last"]


def test_a_running_check_does_not_hold_up_the_end_of_the_process() -> None:
    code = (
        "import asyncio, time\n"
        "from codaf.validation import handlers\n"
        "async def main():\n"
        "    t = asyncio.create_task(handlers._alone(lambda: time.sleep(60)))\n"
        "    await asyncio.sleep(0.2)\n"
        "    t.cancel()\n"
        "asyncio.run(main())\n"
    )
    done = subprocess.run(  # noqa: S603 - this test's own code
        [sys.executable, "-c", code], cwd=Path(handlers.__file__).parents[2], timeout=40,
        capture_output=True, text=True)
    assert (done.returncode, done.stderr) == (0, "")


# --- When a call fails --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("answer", "state", "waiting_for", "code"),
    [
        (httpx.Response(401), "waiting", "owner", "http_401"),
        (httpx.Response(403), "failed", None, "needs_grant"),
        (httpx.Response(429), "waiting", "time", "http_429"),
        (httpx.Response(400), "failed", None, "http_400"),
        (httpx.ConnectError("secret"), "waiting", "time", "connection"),
    ],
    ids=["401", "403", "429", "400", "cut"],
)
async def test_a_failed_model_call_keeps_the_answers_before_it(
    case: Case, answer: Any, state: str, waiting_for: str | None, code: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    await case.open()
    fid = await case.upload("demo", "demo.mp4", CLIP, checked=True)
    await case.work("match_evidence", SQL, API, file_id=fid)
    case.fake.model = lambda prompt: SUPPORTS if len(case.fake.asked) == 1 else answer
    await case.run()
    row = await case.rig.row()
    assert (row["state"], row["waiting_for"], row["error_code"]) == (state, waiting_for, code)
    assert len(await case.answers()) == 1
    assert case.rig.bearer.has_valid() == (code != "http_401")
    needs = await case.needs()
    assert (needs is not None) == (code == "needs_grant")
    if needs:
        assert "system.ai.gemini-4-argon" in needs["statement"]
        assert needs["statement"] not in caplog.text
    assert "secret" not in caplog.text and "token-1" not in caplog.text
    if state == "waiting":  # the same row asks only what is left
        case.fake.model = lambda prompt: SUPPORTS
        await case.rig.make_due()
        if waiting_for == "owner":
            case.rig.bearer.update("token-1")  # an old tab
            await asyncio.sleep(0.05)
            assert case.rig.passes == case.passes
            case.passes += 1
            case.rig.bearer.update("token-2")
            await case.rig.settled(case.passes)
        else:
            await case.run()
        assert (await case.rig.row())["state"] == "done"
        assert len(await case.answers()) == 2 and len(case.fake.asked) == 3


async def test_times_after_the_end_twice_spoil_one_item_and_not_the_next(case: Case) -> None:
    await case.open()
    fid = await case.upload("demo", "demo.mp4", CLIP, checked=True)
    await case.work("match_evidence", SQL, API, file_id=fid)
    late = {"answer": "supports", "moments": [MOMENT, {**MOMENT, "start": "1:10", "end": "1:11"}]}
    case.fake.model = lambda prompt: late if len(case.fake.asked) <= 2 else SUPPORTS
    await case.run()
    assert [a[3] for a in await case.answers()] == ["unusable", "supports"]
    assert len(case.fake.asked) == 3 and (await case.rig.row())["state"] == "done"


async def test_a_demo_read_with_wrong_times_stores_none_and_check_reads_it_again(
    case: Case,
) -> None:
    await case.open()
    await case.upload("demo", "demo.mp4", CLIP)
    point = {"start": "0:03", "what": "Writes a table", "evidence": "orders"}
    case.fake.model = lambda prompt: [point, {**point, "start": "1:10"}]
    await case.run()
    now = await case.now()
    (read,) = [w for w in now.work if w["kind"] == "read_demo"]
    assert (read["state"], read["error_code"], now.points) == ("failed", "invalid_reply", [])
    assert len(case.fake.asked) == 2
    case.fake.model = lambda prompt: [point]
    await record.request_check(case.db, case.vid, owner=OWNER)
    await case.run()
    assert [p["start_s"] for p in (await case.now()).points] == [3]


async def test_a_volume_the_owner_may_not_read_says_what_to_ask_for(case: Case) -> None:
    await case.open()
    await case.upload("demo", "demo.mp4", CLIP)
    case.fake.volume_status = 403
    await case.run()
    assert (await case.now()).work[0]["error_code"] == "needs_grant"
    assert (await case.needs())["statement"] == f"Ask an admin for READ VOLUME on {PRIVATE}."
    assert (await case.now()).files[0]["state"] == "received"  # Check tries it again


async def test_a_killed_app_asks_only_about_the_item_it_was_on(case: Case) -> None:
    await case.open()
    fid = await case.upload("demo", "demo.mp4", CLIP, checked=True)
    await case.work("match_evidence", SQL, API, file_id=fid)
    inside = asyncio.Event()

    async def hang() -> None:
        inside.set()
        await asyncio.Event().wait()

    case.fake.model = lambda prompt: SUPPORTS if len(case.fake.asked) == 1 else hang()
    made = case.rig.make(**handlers.make_handlers(
        case.db, host=HOST, transport=httpx.MockTransport(case.fake)))

    async def killed(_: Any) -> None:
        return None

    made._hand_back = killed  # type: ignore[method-assign]
    await made.start()
    await inside.wait()
    await made.stop()
    assert (await case.rig.row())["state"] == "running" and len(await case.answers()) == 1
    case.fake.model = lambda prompt: SUPPORTS
    case.rig.runners.clear()
    case.passes = 1
    await case.run()
    row = await case.rig.row()
    assert (row["state"], row["attempt"]) == ("done", 0)
    assert len(await case.answers()) == 2 and len(case.fake.asked) == 3


async def test_nothing_is_read_or_stored_for_a_cycle_that_was_sent(case: Case) -> None:
    await case.open()
    fid = await case.upload("demo", "demo.mp4", CLIP, checked=True)
    await case.work("read_demo", file_id=fid)

    async def send() -> Any:
        await case.sql("UPDATE codaf.validation_cycles SET sent_at = NOW()")
        return [{"start": "0:03", "what": "Writes a table", "evidence": "orders"}]

    case.fake.model = lambda prompt: send()
    await case.run()
    assert (await case.rig.row())["state"] == "cancelled" and (await case.now()).points == []


async def test_a_row_of_an_older_cycle_never_sees_the_newer_one(case: Case) -> None:
    await case.open()
    old = (await case.now()).cycle["cycle_id"]
    await record.open_resubmit(case.db, case.vid, owner=OWNER)
    work = Work("w1", "log_check", old, case.vid, OWNER, {"item_ids": [SQL]}, 0, 0)
    with pytest.raises(WorkEnded):
        await handlers.make_handlers(case.db, host=HOST)["log_check"](work, "token-1", None)  # type: ignore[arg-type]


async def test_a_track_chosen_meanwhile_makes_a_proposal_out_of_date(case: Case) -> None:
    await case.open(None)
    await case.work("propose_track")

    async def choose() -> Any:
        await case.sql("UPDATE codaf.validations SET track = 'mcpm', track_confirmed_at = NOW()")
        return {"track": "built_on", "reason": "Because."}

    case.fake.model = lambda prompt: choose()
    await case.run()
    assert (await case.rig.row())["state"] == "done"
    assert (await case.now()).validation["proposed_track"] is None


# --- Logs ---------------------------------------------------------------------------------------


async def test_logs_store_what_was_found_then_wait_and_end_as_not_found(case: Case) -> None:
    await case.open()
    await case.sql("UPDATE codaf.validations SET user_agent_product = 'Acme_Sync'")
    await case.work("log_check", SQL, API, user_agent="Acme_Sync")
    case.fake.sql.answers = {CHECKS[SQL].sql: [3, 3, 0]}
    await case.run()
    row = await case.rig.row()
    assert (row["state"], row["waiting_for"], row["minutes"], row["polls"]) == (
        "waiting", "time", 60, 1)
    ((item, source, window, said),) = await case.answers()
    assert (item, source, said) == (SQL, "log", "supports") and "/" in window
    # A day later the window has another name; what was found is still not asked again
    await case.sql("UPDATE codaf.validation_observations SET subject = '2026-01-01/2026-01-15'")
    await case.sql("UPDATE codaf.validation_work SET polls = 24")
    await case.rig.make_due()
    await case.run()
    assert (await case.rig.row())["state"] == "done"
    assert [(a[0], a[3]) for a in await case.answers()] == [(SQL, "supports"), (API, "not_found")]
    assert [s["statement"] for s in case.fake.sql.statements()].count(CHECKS[SQL].sql) == 1


@pytest.mark.parametrize("polls", [0, 24])
async def test_an_item_that_cannot_be_answered_does_not_end_the_wait_of_another(
    case: Case, polls: int
) -> None:
    await case.open()
    await case.work("log_check", SQL, API, user_agent="Acme_Sync")
    await case.sql("UPDATE codaf.validation_work SET polls = %s", polls)
    failed = {"state": "FAILED", "error": {"message": "secret", "error_code": "BAD_REQUEST"}}
    case.fake.sql.answers = {CHECKS[SQL].sql: failed}
    await case.run()
    row = await case.rig.row()
    if polls:
        assert (row["state"], row["error_code"]) == ("failed", "statement_failed")
        assert [(a[0], a[3]) for a in await case.answers()] == [(API, "not_found")]
    else:
        assert (row["state"], row["polls"]) == ("waiting", 1) and await case.answers() == []
        assert (await case.now()).work[0]["input"]["failed_items"] == {SQL: "statement_failed"}
        # Once it can be answered, it no longer counts as failed
        case.fake.sql.answers = {}
        await case.rig.make_due()
        await case.run()
        assert (await case.now()).work[0]["input"]["failed_items"] == {}


@pytest.mark.parametrize("first", ["one failed, one has no rows", "a temporary error"])
async def test_an_item_that_failed_and_was_answered_later_no_longer_counts_as_failed(
    case: Case, first: str
) -> None:
    await case.open()
    await case.work("log_check", SQL, API, user_agent="Acme_Sync")
    code = "TEMPORARILY_UNAVAILABLE" if first == "a temporary error" else "BAD_REQUEST"
    failed = {"state": "FAILED", "error": {"message": "secret", "error_code": code}}
    case.fake.sql.answers = {CHECKS[SQL].sql: failed}
    if first == "a temporary error":
        case.fake.sql.answers[CHECKS[API].sql] = [3, 3, 0]
    await case.run()
    now = await case.now()
    assert now.work[0]["state"] == "waiting" and set(now.work[0]["input"]["failed_items"]) == {SQL}

    case.fake.sql.answers = {CHECKS[i].sql: [3, 3, 0] for i in (SQL, API)}
    await case.rig.make_due()
    await case.run()
    now = await case.now()
    assert (now.work[0]["state"], now.work[0]["input"]["failed_items"]) == ("done", {})
    assert sorted((a[0], a[3]) for a in await case.answers()) == [
        (i, "supports") for i in sorted((SQL, API))]


@pytest.mark.parametrize("answered", [True, False])
async def test_check_searches_again_for_an_item_that_failed_while_another_waits(
    case: Case, answered: bool
) -> None:
    """Such as once an admin gave access. The owner need not wait for the hourly look."""
    await case.open()
    await record.set_user_agent(case.db, case.vid, "Acme_Sync", owner=OWNER)
    await case.work("log_check", SQL, API, user_agent="Acme_Sync")
    failed = {"state": "FAILED", "error": {"message": "secret", "error_code": "BAD_REQUEST"}}
    case.fake.sql.answers = {CHECKS[SQL].sql: failed}
    await case.run()
    before = await case.rig.row()
    assert (before["state"], before["error_code"], before["polls"]) == ("waiting", None, 1)
    if answered:
        case.fake.sql.answers = {CHECKS[SQL].sql: [3, 3, 0]}
    for _ in range(3):
        await record.request_check(case.db, case.vid, owner=OWNER)
        await case.sql("DELETE FROM codaf.validation_work WHERE work_id <> 'w1'")
        await case.run()
    row = await case.rig.row()
    # Its own looks are not used up, and once nothing failed, it keeps its hour again
    assert (row["state"], row["polls"]) == ("waiting", 1)
    assert [a[0] for a in await case.answers()] == ([SQL] if answered else [])
    asked = [s["statement"] for s in case.fake.sql.statements()]
    assert asked.count(CHECKS[SQL].sql) == (2 if answered else 4)


async def test_a_missing_grant_keeps_its_statement_for_the_screen_only(
    case: Case, caplog: pytest.LogCaptureFixture
) -> None:
    await case.open()
    await case.work("log_check", SQL, API, user_agent="Acme_Sync")
    case.fake.sql.answers = {
        CHECKS[SQL].sql: {"state": "FAILED", "sql_state": "42501", "error": {"message": "no"}},
        CHECKS[API].sql: [1, 1, 0],
    }
    await case.run()
    row = await case.rig.row()
    assert (row["state"], row["error_code"]) == ("failed", "needs_grant")
    assert [a[0] for a in await case.answers()] == [API]
    needs = await case.needs()
    assert needs["code"] == "needs_grant" and f"TO `{OWNER}`;" in needs["statement"]
    assert OWNER not in caplog.text and case.rig.bearer.has_valid()


async def test_sharing_items_count_whatever_the_user_agent(case: Case) -> None:
    await case.open("delta_sharing")
    await case.sql("UPDATE codaf.validations SET user_agent_product = 'Acme_Sync'")
    item = "delta_sharing.recipient"
    await case.work("log_check", item, user_agent=None)
    case.fake.sql.answers = {CHECKS[item].sql: [1, 1, 0]}
    await case.run()
    now = await case.now()
    assert (await case.rig.row())["state"] == "done"
    assert {r.item.id: r.status for r in now.results}[item] == "verified"


# --- Code ---------------------------------------------------------------------------------------


async def test_a_bundle_is_reviewed_at_the_commit_that_was_stored_first(
    case: Case, bundles: dict[str, bytes],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    await case.open()
    fid = await case.upload("repo_bundle", "code.bundle", bundles["whole"], checked=True)
    await record.set_source(case.db, case.vid, file_id=fid, owner=OWNER)
    commits = []

    async def reviewed(tree: Any, item: Any, expectations: str, **given: Any) -> Any:
        commits.append((await case.now()).cycle["commit_sha"])
        assert (tree.root / "client.py").read_text() == "print(2)"
        assert (given["token"], given["workspace_host"]) == ("token-1", HOST)
        return "supports", {"reasoning": "a\x00b\x1b[31m", "citations": [
            {"path": "client.py", "line": 1, "text": "\tprint(2)"}], "not_read": ["a\u202eb"]}

    monkeypatch.setattr(review, "review_item", reviewed)
    await case.run()
    now = await case.now()
    commit = now.cycle["commit_sha"]
    assert commit and set(commits) == {commit}
    assert {(a[1], a[2], a[3]) for a in await case.answers()} == {("repo", commit, "supports")}
    seen = now.observations[0]["evidence"]
    assert (seen["reasoning"], seen["not_read"]) == ("ab[31m", ["ab"])
    assert seen["citations"][0]["text"] == "\tprint(2)"  # its indentation is part of the line
    assert list(tmp_path.iterdir()) == []  # neither the bundle nor the code stays


async def test_a_review_of_a_source_that_changed_stores_nothing(
    case: Case, monkeypatch: pytest.MonkeyPatch
) -> None:
    await case.open()
    await record.set_source(case.db, case.vid, repo="acme/new", owner=OWNER)
    await case.work("repo_review", SQL, repo="acme/old", file_id=None, commit_sha=None)

    async def head(source: str) -> str:
        assert source == "acme/old"
        return "c" * 40

    monkeypatch.setattr(repo_source, "resolve_head", head)
    monkeypatch.setattr(repo_source, "commit_tree", None)  # reading it would fail the row
    await case.run()
    assert (await case.rig.row())["state"] == "done"
    assert await case.answers() == [] and (await case.now()).cycle["commit_sha"] is None


async def test_a_model_the_reviewer_may_not_use_is_named(
    case: Case, bundles: dict[str, bytes], monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    await case.open()
    fid = await case.upload("repo_bundle", "code.bundle", bundles["whole"], checked=True)
    await record.set_source(case.db, case.vid, file_id=fid, owner=OWNER)

    async def refused(*_: Any, **__: Any) -> Any:
        raise openai.PermissionDeniedError("secret", response=_openai(403), body=None)

    monkeypatch.setattr(review, "review_item", refused)
    await case.run()
    assert (await case.now()).work[0]["error_code"] == "needs_grant"
    assert review.DEFAULT_MAIN_AGENT_MODEL in (await case.needs())["statement"]


def _openai(status: int) -> Any:
    return httpx2.Response(status, request=httpx2.Request("POST", HOST))


@pytest.mark.parametrize(
    ("error", "kind", "code"),
    [
        (openai.AuthenticationError("x", response=_openai(401), body=None),
         AuthExpired, "http_401"),
        (openai.RateLimitError("x", response=_openai(429), body=None),
         TemporaryFailure, "http_429"),
        (openai.BadRequestError("x", response=_openai(400), body=None),
         PermanentFailure, "http_400"),
        (openai.APITimeoutError(request=_openai(200).request), TemporaryFailure, "timeout"),
        (openai.APIConnectionError(request=_openai(200).request), TemporaryFailure, "connection"),
        (openai.APIResponseValidationError(_openai(200), None), TemporaryFailure,
         "unreadable_reply"),
        (httpx.ReadTimeout("x"), TemporaryFailure, "timeout"),
        (RepoSourceError("timed_out"), TemporaryFailure, "timed_out"),
        (RepoSourceError("private_or_missing"), PermanentFailure, "private_or_missing"),
        (PermanentFailure("http_403"), AccessDenied, "needs_grant"),
    ],
    ids=lambda value: type(value).__name__ if isinstance(value, Exception) else None,
)
def test_every_library_error_becomes_one_the_runner_knows(
    error: Exception, kind: type[Exception], code: str
) -> None:
    known = handlers._known(error)
    assert type(known) is kind and known.code == code  # type: ignore[attr-defined]


def test_an_error_nobody_knows_is_not_hidden() -> None:
    for error in (KeyError("x"), psycopg.OperationalError("x")):
        assert handlers._known(error) is error


def test_the_two_error_sets_are_one() -> None:
    assert log_checks.AuthExpired is AuthExpired
    assert issubclass(log_checks.NeedsGrant, AccessDenied)


def test_stored_text_keeps_its_tabs_and_lines_but_nothing_hidden() -> None:
    assert storable({"a": ["\tx\r\n\0y", ("\u202ez",)], "n": 1.5, "b": None}) == {
        "a": ["\tx\ny", ["z"]], "n": 1.5, "b": None}


# --- An answer that rules items out while their file is compared --------------------------------


@pytest.mark.parametrize(
    ("track_id", "calls_before", "calls_now"), [("delta_sharing", 7, 5), ("connected_isv", 29, 4)]
)
async def test_an_item_ruled_out_meanwhile_is_not_compared_until_it_counts_again(
    case: Case, track_id: str, calls_before: int, calls_now: int
) -> None:
    await case.open(track_id)
    fid = await case.upload("demo", "demo.mp4", CLIP, checked=True)
    now = await case.now()
    assert now.checklist is not None
    facts = [f.id for f in now.checklist.facts]
    checked = [i for i in now.checklist.items if any("demo" in g for g in i.proof)]
    checked.sort(key=lambda i: bool(i.applies_when))
    items, kept = [i.id for i in checked], [i.id for i in checked if not i.applies_when]
    assert (len(items), len(kept)) == (calls_before, calls_now)
    await case.work("match_evidence", *items, file_id=fid)

    async def say(value: bool) -> None:
        for fact in facts:
            await record.set_fact(case.db, case.vid, fact, value, "Tables only", owner=OWNER)

    async def model() -> Any:
        if len(case.fake.asked) == 1:
            await say(False)
        return {"answer": "not_found", "moments": []}  # so that every item stays unsettled

    case.fake.model = lambda prompt: model()
    await case.run()
    first = {a[0] for a in await case.answers()}
    # One more when the item it was at was one of them
    assert len(case.fake.asked) == len(first) == len(first | set(kept)) <= calls_now + 1
    assert (await case.now()).work[0]["state"] == "done"

    # The owner takes the answers back: those items, and only those, are compared after all
    await say(True)
    assert (await case.now()).comparison is not None
    await case.run()
    assert sorted(a[0] for a in await case.answers()) == sorted(items)
    assert len(case.fake.asked) == calls_before
    await say(False)
    await say(True)
    await case.run()
    assert len(case.fake.asked) == calls_before  # each has its answer, so none is asked again


async def test_another_partner_type_stops_the_comparison_with_the_old_checklist(
    case: Case,
) -> None:
    await case.open(None)
    fid = await case.upload("demo", "demo.mp4", CLIP, checked=True)
    await record.confirm_track(case.db, case.vid, "connected_isv", owner=OWNER)
    totals = []

    async def model() -> Any:
        if len(case.fake.asked) == 1:  # while the first item is being compared
            await record.confirm_track(case.db, case.vid, "built_on", owner=OWNER)
            totals.append((await case.now()).comparison)
        return SUPPORTS

    case.fake.model = lambda prompt: model()
    await case.run()
    now = await case.now()
    old, new = sorted(now.work, key=lambda w: w["created_at"])
    assert (old["state"], new["state"]) == ("cancelled", "done")
    assert len(old["input"]["item_ids"]) == 29
    wanted = new["input"]["item_ids"]
    assert totals == [(0, len(wanted))]  # the old one no longer counts
    # One call was under way. Its answer is about the wrong checklist, so it is not stored
    assert len(case.fake.asked) == 1 + len(wanted)
    assert {o["work_id"] for o in now.observations} == {new["work_id"]}
    assert sorted(await case.answers()) == [(i, "demo", fid, "supports") for i in sorted(wanted)]


async def test_an_answer_for_another_checklist_is_refused_when_it_is_stored(case: Case) -> None:
    await case.open()
    refused: list[str] = []

    async def do(work: Work, token: str, store: Any) -> None:
        await record.confirm_track(case.db, case.vid, "built_on", owner=OWNER)
        try:
            await store.observe(SQL, "log", "2026-12-01/2026-12-14", "supports", {})
        except WorkEnded:
            refused.append(work.work_id)
            raise

    await case.work("log_check", SQL, checklist=(await case.now()).cycle["checklist"])
    await case.rig.make(log_check=do).start()
    await case.rig.settled(1)
    assert refused == ["w1"] and await case.answers() == []


async def test_progress_counts_each_answer_and_costs_no_write_of_its_own(case: Case) -> None:
    await case.open("delta_sharing")
    fid = await case.upload("demo", "demo.mp4", CLIP, checked=True)
    now = await case.now()
    assert now.checklist is not None and now.comparison is None
    items = [i.id for i in now.checklist.items if any("demo" in g for g in i.proof)][:3]
    await case.work("match_evidence", *items, file_id=fid)
    seen, changes = [], []

    async def model() -> Any:
        seen.append((await case.now()).comparison)
        changes.append(len(case.rig.changes))
        if len(seen) == 3:
            return httpx.Response(503)
        return SUPPORTS

    case.fake.model = lambda prompt: model()
    await case.run()
    assert seen == [(0, 3), (1, 3), (2, 3)]
    # The pages are told once for each answer: the one that stores it
    assert [b - a for a, b in zip(changes, changes[1:], strict=False)] == [1, 1]
    now = await case.now()
    assert now.comparison == (2, 3)  # paused, not over
    assert record.tries_again_at(now.work[0]) is not None
    await case.sql("UPDATE codaf.validation_work SET due_at = NOW()")
    await case.run()
    assert (await case.now()).comparison is None and len(await case.answers()) == 3
