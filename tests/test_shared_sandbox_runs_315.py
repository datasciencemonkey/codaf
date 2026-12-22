"""TDD (#315): "Prefer same Sandbox when available": runs share one reusable Sandbox.

A run joins the owner's reusable Sandbox while it is available (ready and running, fewer than 4
active runs counting open chats, at least 240 minutes before its 24 h cap, not being created or
restarted, not drifted while it has runs), each run as its own worker; otherwise it gets a
Sandbox of its own. It never waits. A joining run resets nothing, gets skills of its own and
still needs the hardening in place. Ending a run kills only its processes, unless it was the
last one in the Sandbox.

Real embedded Postgres + ``InMemorySandboxClient`` and the #139 / #290 rigs (no live Sandboxes).
"""

from __future__ import annotations

import asyncio
import dataclasses
import hashlib
import io
import json
import tarfile
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import psycopg
import pytest
from tests.fake_sandbox import ExecCall, InMemorySandboxClient
from tests.test_reusable_sandbox_hardening_290 import ReuseImage, _shared
from tests.test_reusable_sandbox_runs_290 import BOX, HARDENING, _reuse, _ReusePrepare
from tests.test_worker_bootstrap_preparer_140 import _preparer, _setup
from tests.test_worker_open_chat_313 import WSID, _chat, _Publisher, _tick

from codaf.db.leader import WORKER_ADVISORY_LOCK_KEY, PostgresLeaderLease
from codaf.execution import omni, reusable
from codaf.execution.reusable import Hardening
from codaf.execution.sandbox import WORK_ROOT as WORK
from codaf.execution.sandbox import SandboxDispatcher, SandboxTarget
from codaf.interfaces.credentials import BrokerCredentialProvider
from codaf.interfaces.sandbox import ExecResult, SandboxClientError
from codaf.interfaces.worker import (
    CLAUDE_SKILLS_PLUGIN_DIR,
    REQUIRED_PREFLIGHT_CHECKS,
    HardeningFailedError,
    PreflightCheck,
    PreparedWorker,
    WorkerAttempt,
    run_skills_plugin_dir,
)
from codaf.protocols import FakeCredentialBroker
from codaf.worker import chats
from codaf.worker import loop as loop_mod
from codaf.worker.loop import FactoryWorker
from test_worker_sandbox_dispatch_139 import (
    AGENT_BINARIES,
    HOST,
    OWNER,
    _Folder,
    _no_sleep,
    _run,
    _seed,
    _settle,
)


@dataclass
class JoinImage(ReuseImage):
    """The #290 image, plus the per-run skills install of a joining run."""

    def __call__(self, call: ExecCall) -> ExecResult | None:
        if "pf-run-skills" not in call.argv:
            return super().__call__(call)
        argv = call.argv
        digest, staged, plugin, *names = argv[argv.index("pf-run-skills") + 1 :]
        data, _mode = self.client._live(call.sandbox_id).files[staged]
        assert hashlib.sha256(data).hexdigest() == digest
        with tarfile.open(fileobj=io.BytesIO(data)) as tar:
            files = {m.name: tar.extractfile(m).read() for m in tar.getmembers() if m.isfile()}
        assert {n.split("/")[0] for n in files} == set(names)
        out = [f"DIR {plugin}/skills"]
        for rel, content in sorted(files.items()):
            self.skills[f"{plugin}/skills/{rel}"] = content
            out.append(f"{hashlib.sha256(content).hexdigest()}  {rel}")
        return ExecResult(0, "\n".join(out) + "\n", "")


async def _hardened():  # type: ignore[no-untyped-def]
    client, _image, run = await _setup()
    image = JoinImage(client=client, sandbox_id=run.sandbox_id)
    client._handlers = [image]
    prep = _preparer()
    hardening = await prep.harden(client, _shared(run))
    image.skills.clear()
    client.exec_calls.clear()
    return client, image, run, prep, hardening


async def test_a_joining_run_resets_nothing_and_gets_skills_of_its_own() -> None:
    client, image, run, prep, hardening = await _hardened()
    worker = await prep.prepare_reused(client, run, hardening, join=True)
    tags = [next((a for a in c.argv if a.startswith("pf-")), "") for c in client.exec_calls]
    assert image.resets == []  # no kill -1, no user-site clear, no skill dirs emptied
    assert "pf-skills" not in tags and "pf-user" not in tags  # nothing shared changes
    plugin = run_skills_plugin_dir(run.run_id)
    assert worker.skills_plugin_dir == plugin
    assert image.skills and all(k.startswith(f"{plugin}/skills/") for k in image.skills)
    assert tags.index("pf-verify") < tags.index("pf-probe") < tags.index("pf-run-skills")


async def test_a_joining_run_still_needs_the_hardening_in_place() -> None:
    client, image, run, prep, hardening = await _hardened()
    image.tamper = "content:/opt/partyfact/guard.json"
    with pytest.raises(HardeningFailedError):
        await prep.prepare_reused(client, run, hardening, join=True)
    assert image.resets == [] and image.skills == {}


# --- the worker: who joins, who gets a Sandbox of its own, and how each ends ---------------


class _JoinPrepare(_ReusePrepare):
    """The #290 stand-in, knowing a joining run (``join``): it records each prepare."""

    async def prepare_reused(self, client: Any, attempt: WorkerAttempt, hardening: Hardening,
                             *, join: bool = False) -> PreparedWorker:
        self.calls.append(f"{'join' if join else 'prepare'}:{attempt.run_id}")
        if self.block is not None:
            await self.block.wait()
        checks = tuple(PreflightCheck(n, True) for n in REQUIRED_PREFLIGHT_CHECKS)
        plugin = run_skills_plugin_dir(attempt.run_id) if join else CLAUDE_SKILLS_PLUGIN_DIR
        return PreparedWorker(attempt, checks, AGENT_BINARIES[attempt.harness],
                              skills_plugin_dir=plugin)


class _Sessions:
    def __init__(self) -> None:
        self.opened: list[dict[str, Any]] = []

    async def host_online(self, host_id: str) -> bool:
        return True

    async def open_session(self, **kwargs: Any) -> str:
        self.opened.append(kwargs)
        return str(2191518998662205 + len(self.opened))


class _Workers:
    """The shared Sandbox's side: each launch opens its run's chat and lives (its own pid) until
    the app's close.json for that run arrives."""

    def __init__(self, client: InMemorySandboxClient, folder: _Folder) -> None:
        self.client = client
        self.folder = folder
        self.work: dict[str, str] = {}  # pid -> work dir

    def __call__(self, call: ExecCall) -> ExecResult | None:
        if "pf-ug-poll" in call.argv:  # a hardening again runs `ug upgrade` first
            return ExecResult(0, "0\n", "")
        if "pf-launch" in call.argv:
            run_folder, repo = call.argv[10], call.argv[11]
            self.folder.files[f"{run_folder}/result.json"] = json.dumps({
                "status": "ok", "exit_code": 0, "chat": "open", "bundle_sha256": "a" * 64,
            }).encode()
            self.folder.files[f"{run_folder}/result.bundle"] = b"BUNDLE"
            pid = str(5000 + len(self.work))
            self.work[pid] = repo.removesuffix("/repo")
            return ExecResult(0, pid + "\n", "")
        if call.argv[:2] == ("kill", "-0"):
            box = self.client._sandboxes.get(call.sandbox_id)
            work = self.work.get(call.argv[2], "")
            closed = box is None or f"{work}/bundle/close.json" in box.files
            return ExecResult(1 if closed else 0, "", "")
        return None


class _Rig:
    def __init__(self) -> None:
        self.broker = FakeCredentialBroker(remaining_ttl_seconds=50_000)
        self.provider = BrokerCredentialProvider(self.broker)
        self.client = InMemorySandboxClient(credential_provider=self.provider)
        self.folder = _Folder()
        self.client.add_exec_handler(_Workers(self.client, self.folder))
        self.prepare = _JoinPrepare()
        self.sessions = _Sessions()
        self.dispatcher = SandboxDispatcher(
            client=self.client, credentials=self.provider, prepare_worker=self.prepare,
            run_folder_reader=self.folder, workspace_host=HOST, owner_workspace_user=OWNER,
            poll_interval_seconds=0, sleep=_no_sleep, worker_mode="omni", workspace_id=WSID,
            omni_sessions=self.sessions,  # type: ignore[arg-type]
        )

    async def worker(self, pg_dsn: str, db: psycopg.AsyncConnection, tmp_path: Any
                     ) -> FactoryWorker:
        worker = FactoryWorker(
            conn=db, lease=PostgresLeaderLease(pg_dsn), broker=self.broker,
            runs_root=tmp_path / "runs", target_resolver=self.dispatcher,
            publisher=_Publisher(),  # type: ignore[arg-type]
        )
        await worker.start_leader(WORKER_ADVISORY_LOCK_KEY)
        return worker

    def ends(self) -> list[tuple[str, ...]]:
        """How each run ended in the Sandbox: ``("end",)`` reset it all, else the run alone."""
        out: list[tuple[str, ...]] = []
        for c in self.client.exec_calls:
            if "pf-reset" in c.argv:
                out.append((c.argv[-1],))
            elif c.argv[:4] == ("/usr/bin/python3", "-I", "-c", reusable.RUN_END_PY):
                out.append(("run", c.argv[4]))
        return out


@pytest.fixture(autouse=True)
def _fast(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(chats, "CHAT_POLL_SECONDS", 0.0)
    monkeypatch.setattr(chats, "CLOSE_POLL_SECONDS", 0.0)
    monkeypatch.setattr(chats, "CLOSE_WAIT_SECONDS", 2.0)


async def _chatting(rig: _Rig, worker: FactoryWorker, db: psycopg.AsyncConnection,
                    run_id: str, issue: int) -> None:
    """``run_id`` is queued, dispatched, and its first task ends with the chat open."""
    await _seed(db, run_id=run_id, issue=issue)
    await _tick(worker)
    await _settle(worker)
    await _tick(worker)
    assert (await _chat(db, run_id))["state"] == "open"


async def test_runs_share_the_owners_sandbox_each_as_its_own_worker(
    pg_dsn: str, db_conn: psycopg.AsyncConnection, tmp_path: Any
) -> None:
    rig = _Rig()
    await _reuse(db_conn, rig)  # type: ignore[arg-type]
    worker = await rig.worker(pg_dsn, db_conn, tmp_path)
    try:
        await _chatting(rig, worker, db_conn, "run_a", 7)
        await _chatting(rig, worker, db_conn, "run_b", 8)  # while run_a's chat is open
    finally:
        await worker.stop()
    assert [(await _run(db_conn, r))[2] for r in ("run_a", "run_b")] == [BOX, BOX]
    # The first prepared it on its own (the reset); the second joined: no reset, its own skills
    assert rig.prepare.calls == ["check", "prepare:run_a", "check", "join:run_b"]
    a, b = rig.sessions.opened
    assert "plugin_dir" not in a and b["plugin_dir"] == run_skills_plugin_dir("run_b")
    assert (a["workspace"], b["workspace"]) == (f"{WORK}/run_a/repo", f"{WORK}/run_b/repo")
    hosts = [json.loads(rig.client._sandboxes[BOX].files[f"{WORK}/{r}/bundle/manifest.json"][0])
             ["omni"] for r in ("run_a", "run_b")]
    assert hosts[0]["host_id"] != hosts[1]["host_id"]
    assert hosts[0]["host_name"] != hosts[1]["host_name"]
    # #332: each run's session args (its own skills), which its --resume is stored with
    assert [h["launch_args"] for h in hosts] == [
        omni.launch_args(), omni.launch_args(run_skills_plugin_dir("run_b"))]
    assert worker.holds() == {} and rig.ends() == []  # never held; the chats stay open


async def test_closing_a_run_ends_only_its_worker_until_it_is_the_last_one(
    pg_dsn: str, db_conn: psycopg.AsyncConnection, tmp_path: Any
) -> None:
    rig = _Rig()
    await _reuse(db_conn, rig)  # type: ignore[arg-type]
    worker = await rig.worker(pg_dsn, db_conn, tmp_path)
    try:
        await _chatting(rig, worker, db_conn, "run_a", 7)
        await _chatting(rig, worker, db_conn, "run_b", 8)
        for run_id in ("run_a", "run_b"):
            await chats.request_close(db_conn, [run_id], chats.OWNER_CLOSED)
            await _tick(worker)
            await _tick(worker)
            assert (await _chat(db_conn, run_id))["state"] == "closed"
    finally:
        await worker.stop()
    assert rig.ends() == [("run", "run_a"), ("end",)]
    assert rig.client.deleted_reusable == [] and BOX in rig.client._sandboxes


@pytest.mark.parametrize(
    "why", ["full", "near_its_cap", "restarted", "drifted", "being_created", "being_prepared",
            "being_reset"],
)
async def test_a_run_gets_a_sandbox_of_its_own_when_the_shared_one_is_not_available(
    why: str, pg_dsn: str, db_conn: psycopg.AsyncConnection, tmp_path: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rig = _Rig()
    await _reuse(db_conn, rig)  # type: ignore[arg-type]
    worker = await rig.worker(pg_dsn, db_conn, tmp_path)
    box = rig.client._sandboxes[BOX]
    try:
        if why == "being_prepared":  # the first run in it is still resetting it
            rig.prepare.block = asyncio.Event()
            await _seed(db_conn, run_id="run_a", issue=7)
            await _files(db_conn, 7, "a/**")
            await _tick(worker)
            await asyncio.sleep(0)
        else:
            await _chatting(rig, worker, db_conn, "run_a", 7)
        if why == "full":  # 3 more runs at work in it (other files): 4 with run_a's chat
            for n in range(3):
                await _seed(db_conn, run_id=f"run_x{n}", issue=20 + n)
                await _files(db_conn, 20 + n, f"x{n}/**")
            await db_conn.execute("UPDATE codaf.runs SET state = 'running', sandbox_id = %s "
                                  "WHERE run_id LIKE 'run_x%%'", (BOX,))
        elif why == "near_its_cap":  # started 21 h ago: 3 h left, less than a run's 4 h
            started = (datetime.now(UTC) - timedelta(hours=21)).isoformat()
            box.info = dataclasses.replace(box.info, updated_at=started)
            await _hardened_on(db_conn, started)
        elif why == "restarted":  # the platform's update_time moved since its hardening
            box.info = dataclasses.replace(box.info, updated_at="t99")
        elif why == "drifted":  # a redeploy changed the hooks: hardened again once empty
            monkeypatch.setattr(SandboxTarget, "box_drifted", lambda self, b: True)
        elif why == "being_created":
            await db_conn.execute("UPDATE codaf.reusable_sandboxes SET status = 'creating'")
        elif why == "being_reset":  # a run's end holds its lock (one exec) past the wait
            monkeypatch.setattr(loop_mod, "LOCK_WAIT_SECONDS", 0.01)
            await worker._boxes.lock(BOX).acquire()
        await _seed(db_conn, run_id="run_b", issue=8)
        await _files(db_conn, 8, "b/**")  # the Gate holds overlapping runs; this is not that
        t = await _tick(worker)
    finally:
        if rig.prepare.block is not None:
            rig.prepare.block.set()
        await worker.stop()
    assert "run_b" in t["dispatched_runs"]  # never held "waiting for Sandbox"
    assert (await _run(db_conn, "run_b"))[3] == "pf-run-run_b"
    assert "join:run_b" not in rig.prepare.calls and "prepare:run_b" not in rig.prepare.calls


@pytest.mark.parametrize("how", ["finishing", "cancelling"])
async def test_a_run_still_ending_in_it_keeps_the_next_from_resetting_it(
    how: str, pg_dsn: str, db_conn: psycopg.AsyncConnection, tmp_path: Any
) -> None:
    """Its state may read ended while its worker is still alive: the next run joins instead of
    taking the Sandbox (whose reset would end that worker)."""
    rig = _Rig()
    await _reuse(db_conn, rig)  # type: ignore[arg-type]
    worker = await rig.worker(pg_dsn, db_conn, tmp_path)
    ending = worker._boxes.finishing if how == "finishing" else worker._cancelling_boxes
    ending["run_x"] = BOX
    try:
        await _seed(db_conn, run_id="run_b", issue=8)
        await _tick(worker)
        await _settle(worker)
    finally:
        await worker.stop()
    assert "join:run_b" in rig.prepare.calls and "prepare:run_b" not in rig.prepare.calls


async def _files(db: psycopg.AsyncConnection, issue: int, path: str) -> None:
    await db.execute("UPDATE codaf.tickets SET paths = %s, approved_paths = %s "
                     "WHERE issue_number = %s", ([path], [path], issue))


async def _hardened_on(db: psycopg.AsyncConnection, updated_at: str) -> None:
    hardening = dataclasses.replace(HARDENING, platform_updated_at=updated_at)
    await db.execute("UPDATE codaf.reusable_sandboxes SET hardening = %s::jsonb",
                     (hardening.to_json(),))


async def test_a_restart_ends_only_the_cut_off_runs_where_a_chat_is_still_open(
    pg_dsn: str, db_conn: psycopg.AsyncConnection, tmp_path: Any
) -> None:
    rig = _Rig()
    await _reuse(db_conn, rig)  # type: ignore[arg-type]
    worker = await rig.worker(pg_dsn, db_conn, tmp_path)
    await _chatting(rig, worker, db_conn, "run_a", 7)
    rig.prepare.block = asyncio.Event()
    await _seed(db_conn, run_id="run_b", issue=8)
    await _tick(worker)  # run_b joins, then the app dies mid-prepare
    for active in worker._active.values():
        active.task.cancel()
    worker._active.clear()
    await worker._lease.release()
    new = await rig.worker(pg_dsn, db_conn, tmp_path)
    try:
        assert (await _run(db_conn, "run_b"))[0] == "failed"
        assert rig.ends() == [("run", "run_b")]  # run_a's open chat goes on
    finally:
        rig.prepare.block.set()
        await new.stop()


async def test_a_join_that_cannot_confirm_the_guardrails_closes_the_chats_and_stops_joins(
    pg_dsn: str, db_conn: psycopg.AsyncConnection, tmp_path: Any
) -> None:
    """The platform says nothing changed, but the check does not find the box intact (another
    boot, or sudo back): the runs in it are in an unhardened Sandbox. Their chats close, no run
    joins it again, and the next run into it once it is empty hardens it again."""
    rig = _Rig()
    await _reuse(db_conn, rig)  # type: ignore[arg-type]
    worker = await rig.worker(pg_dsn, db_conn, tmp_path)
    try:
        await _chatting(rig, worker, db_conn, "run_a", 7)
        rig.prepare.state = "restarted"
        await _seed(db_conn, run_id="run_b", issue=8)
        await _files(db_conn, 8, "b/**")
        await _tick(worker)
        await _settle(worker)
        await _tick(worker)
        assert (await _run(db_conn, "run_b"))[0] == "needs_human"  # it found it so and stopped
        chat = await _chat(db_conn, "run_a")
        assert (chat["state"], chat["close_reason"]) == ("closed", chats.SANDBOX_UNCONFIRMED)
        assert BOX in worker._boxes.suspect  # no run joins it while one is still in it
        box = await reusable.get_box_by_id(db_conn, BOX)
        assert box is not None
        target = rig.dispatcher("sandbox", {"config": {"repo": "acme/connector"}})
        worker._boxes.finishing["run_x"] = BOX
        assert await worker._boxes.place(db_conn, box, target, 0) is None
        worker._boxes.finishing.clear()
        await _seed(db_conn, run_id="run_c", issue=9)
        await _files(db_conn, 9, "c/**")
        await _tick(worker)
        await _settle(worker)
        await _tick(worker)
    finally:
        await worker.stop()
    # Empty now: the next run takes it and hardens it again
    assert (await _run(db_conn, "run_c"))[2] == BOX
    assert rig.prepare.calls[-3:] == ["check", "harden:abcdef0123456789", "prepare:run_c"]
    assert BOX not in worker._boxes.suspect


@pytest.mark.parametrize("how", ["api_hiccup", "drifted_meanwhile", "its_own_skills_fail"])
async def test_a_join_that_fails_for_another_reason_leaves_the_chats_open(
    how: str, pg_dsn: str, db_conn: psycopg.AsyncConnection, tmp_path: Any,
) -> None:
    """Only a check that finds the guardrails unconfirmed closes the others' chats: not a
    Sandbox API hiccup, a redeploy between the dispatch and the check (open chats keep the
    guardrails they started with), or the joining run's own prepare."""
    rig = _Rig()
    await _reuse(db_conn, rig)  # type: ignore[arg-type]
    worker = await rig.worker(pg_dsn, db_conn, tmp_path)
    try:
        await _chatting(rig, worker, db_conn, "run_a", 7)
        if how == "drifted_meanwhile":
            rig.prepare.state = "drifted"
        elif how == "api_hiccup":
            async def hiccup(*_a: Any, **_k: Any) -> str:
                try:
                    raise SandboxClientError("exec timed out")
                except SandboxClientError as exc:
                    raise HardeningFailedError("att-x", (), "exec timed out") from exc

            rig.prepare.check_reused = hiccup  # type: ignore[method-assign]
        else:
            async def broken(*_a: Any, **_k: Any) -> PreparedWorker:
                raise HardeningFailedError("att-x", (), "skills do not match")

            rig.prepare.prepare_reused = broken  # type: ignore[method-assign]
        await _seed(db_conn, run_id="run_b", issue=8)
        await _files(db_conn, 8, "b/**")
        await _tick(worker)
        await _settle(worker)
        await _tick(worker)
        assert (await _run(db_conn, "run_b"))[0] in {"failed", "needs_human"}
        assert (await _chat(db_conn, "run_a"))["state"] == "open"
        assert BOX not in worker._boxes.suspect
    finally:
        await worker.stop()


async def test_a_run_in_a_sandbox_found_unconfirmed_opens_no_chat(
    pg_dsn: str, db_conn: psycopg.AsyncConnection, tmp_path: Any
) -> None:
    """A run still on its first task when another run's join found the guardrails unconfirmed
    publishes as usual, but its chat does not open there; it ends alone."""
    rig = _Rig()
    await _reuse(db_conn, rig)  # type: ignore[arg-type]
    worker = await rig.worker(pg_dsn, db_conn, tmp_path)
    try:
        await _chatting(rig, worker, db_conn, "run_a", 7)
        rig.prepare.block = asyncio.Event()
        await _seed(db_conn, run_id="run_b", issue=8)
        await _files(db_conn, 8, "b/**")
        await _tick(worker)  # run_b joins and is still preparing
        worker._boxes.suspect.add(BOX)
        rig.prepare.block.set()
        await _settle(worker)
        await _tick(worker)
        assert (await _run(db_conn, "run_b"))[0] == "in_review"
        cur = await db_conn.execute("SELECT 1 FROM codaf.run_chats WHERE run_id = 'run_b'")
        assert await cur.fetchone() is None
        assert ("run", "run_b") in rig.ends()
    finally:
        await worker.stop()
