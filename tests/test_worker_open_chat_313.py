"""TDD (#313): the worker keeps an omni run's chat open after its first publish.

Real embedded Postgres + ``InMemorySandboxClient`` (the #139 rigs) with an omni dispatcher. The
Sandbox side is scripted: the launch leaves a ``result.json`` that opens the chat while the
launcher stays alive, and the run folder gets the wrapper's later updates. The publisher is a
fake that records each push; ``test_open_chat_push_313.py`` covers the real one.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any

import psycopg
import pytest
from tests.fake_sandbox import ExecCall, InMemorySandboxClient

from codaf.db.leader import WORKER_ADVISORY_LOCK_KEY, PostgresLeaderLease
from codaf.execution import reusable
from codaf.execution.sandbox import SandboxDispatcher
from codaf.interfaces.credentials import BrokerCredentialProvider
from codaf.interfaces.sandbox import ExecResult, SandboxSpec, SandboxState
from codaf.protocols import FakeCredentialBroker
from codaf.publisher.github_publisher import ChatPushState, PublishOutcome, PushOutcome
from codaf.publisher.matters import Matter
from codaf.worker import chats
from codaf.worker.loop import FactoryWorker
from test_worker_sandbox_dispatch_139 import (
    HOST,
    OWNER,
    _Folder,
    _no_sleep,
    _Prepare,
    _run,
    _seed,
    _settle,
)

WSID = "7474645105283837"
SESSION = "2191518998662205"
PR = "https://github.com/acme/connector/pull/7"
PUSHED, WORKER_HEAD = "c" * 40, "d" * 40


class _Sessions:
    async def host_online(self, host_id: str) -> bool:
        return True

    async def open_session(self, *, host_id: str, workspace: str, title: str) -> str:
        return SESSION


class _Publisher:
    """The first publish opens PR 7; each chat push answers ``answer`` (default: pushed)."""

    def __init__(self) -> None:
        self.connected = True
        self.pushes: list[dict[str, Any]] = []
        self.answer: Any = None

    def github_connected(self) -> bool:
        return self.connected

    async def publish_run(self, **kwargs: Any) -> PublishOutcome:
        return PublishOutcome(
            "in_review", 7, PR, commit_sha=PUSHED, worker_head=WORKER_HEAD,
            matters=(Matter("dependency", "Changes dependencies: uv.lock"),),
        )

    async def push_update(self, **kwargs: Any) -> PushOutcome:
        self.pushes.append({**kwargs, "bundle": kwargs["bundle_path"].read_bytes()})
        if self.answer is not None:
            return self.answer
        state: ChatPushState = kwargs["state"]
        return PushOutcome("pushed", state=state._replace(
            pushed_head="e" * 40, pushed_worker_head="f" * 40))


class _Box:
    """The Sandbox side: the launch writes a result that opens the chat; the launcher stays up
    until the app's close.json arrives (or ``dead``)."""

    def __init__(self, client: InMemorySandboxClient, folder: _Folder) -> None:
        self.client = client
        self.folder = folder
        self.dead = False
        self.run_folder = ""

    def __call__(self, call: ExecCall) -> ExecResult | None:
        tag = next((a for a in call.argv if a.startswith("pf-")), "")
        if tag == "pf-ug-poll":
            return ExecResult(0, "0\n", "")
        if tag == "pf-launch":
            self.run_folder = call.argv[10]
            self.folder.files[f"{self.run_folder}/result.json"] = json.dumps({
                "status": "ok", "exit_code": 0, "chat": "open", "bundle_sha256": "a" * 64,
                "update_summary": {"done": "Added retries.", "you": "Set GENIE_RETRIES."},
            }).encode()
            self.folder.files[f"{self.run_folder}/result.bundle"] = b"BUNDLE"
            return ExecResult(0, "4242\n", "")
        if call.argv[:2] == ("kill", "-0"):
            files = self.client._sandboxes.get(call.sandbox_id)
            closing = files is not None and any(p.endswith("/bundle/close.json")
                                                for p in files.files)
            return ExecResult(1 if self.dead or closing else 0, "", "")
        return None

    def update(self, seq: int, *, done: str = "More retries.") -> None:
        self.folder.files[f"{self.run_folder}/chat/update-{seq}.bundle"] = b"B%d" % seq
        self.folder.files[f"{self.run_folder}/chat/update.json"] = json.dumps({
            "seq": seq, "status": "ok", "bundle": f"update-{seq}.bundle",
            "bundle_sha256": f"{seq}".rjust(64, "0"), "summary": {"done": done, "you": None},
        }).encode()


class _Rig:
    def __init__(self) -> None:
        self.broker = FakeCredentialBroker(remaining_ttl_seconds=50_000)
        self.provider = BrokerCredentialProvider(self.broker)
        self.client = InMemorySandboxClient(credential_provider=self.provider)
        self.folder = _Folder()
        self.box = _Box(self.client, self.folder)
        self.client.add_exec_handler(self.box)
        self.publisher = _Publisher()
        self.dispatcher = SandboxDispatcher(
            client=self.client, credentials=self.provider, prepare_worker=_Prepare(),
            run_folder_reader=self.folder, workspace_host=HOST, owner_workspace_user=OWNER,
            poll_interval_seconds=0, sleep=_no_sleep, worker_mode="omni", workspace_id=WSID,
            omni_sessions=_Sessions(),  # type: ignore[arg-type]
        )

    async def worker(self, pg_dsn: str, db: psycopg.AsyncConnection, tmp_path: Any
                     ) -> FactoryWorker:
        worker = FactoryWorker(
            conn=db, lease=PostgresLeaderLease(pg_dsn), broker=self.broker,
            runs_root=tmp_path / "runs", target_resolver=self.dispatcher,
            publisher=self.publisher,  # type: ignore[arg-type]
        )
        await worker.start_leader(WORKER_ADVISORY_LOCK_KEY)
        return worker


@pytest.fixture(autouse=True)
def _fast(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(chats, "CHAT_POLL_SECONDS", 0.0)
    monkeypatch.setattr(chats, "CLOSE_POLL_SECONDS", 0.0)
    monkeypatch.setattr(chats, "CLOSE_WAIT_SECONDS", 2.0)


async def _chat(db: psycopg.AsyncConnection, run_id: str = "run_s1") -> dict[str, Any]:
    cur = await db.execute("SELECT * FROM codaf.run_chats WHERE run_id = %s", (run_id,))
    row = await cur.fetchone()
    assert row is not None and cur.description is not None
    return dict(zip([d.name for d in cur.description], row, strict=True))


async def _events(db: psycopg.AsyncConnection, kind: str, run_id: str = "run_s1") -> list[Any]:
    cur = await db.execute(
        "SELECT data FROM codaf.events WHERE run_id = %s AND type = %s ORDER BY event_id",
        (run_id, kind),
    )
    return [r[0] for r in await cur.fetchall()]


async def _tick(worker: FactoryWorker) -> dict[str, Any]:
    """One worker tick, then its chats' polls and closes (they run in the background)."""
    out = await worker.tick()
    await worker._chats.settle()
    return out


async def _shipped_with_chat(rig: _Rig, worker: FactoryWorker,
                             db: psycopg.AsyncConnection) -> None:
    await _seed(db)
    assert (await _tick(worker))["dispatched_runs"] == ["run_s1"]
    await _settle(worker)
    await _tick(worker)


async def test_the_chat_opens_after_the_first_publish_and_each_update_reaches_the_pr(
    pg_dsn: str, db_conn: psycopg.AsyncConnection, tmp_path: Any
) -> None:
    rig = _Rig()
    worker = await rig.worker(pg_dsn, db_conn, tmp_path)
    try:
        await _shipped_with_chat(rig, worker, db_conn)
        assert (await _run(db_conn))[0] == "in_review"
        [box] = rig.client.list_all()  # kept for the chat
        chat = await _chat(db_conn)
        assert (chat["state"], chat["sandbox_id"], chat["worker_pid"]) == (
            "open", box.sandbox_id, "4242")
        assert (chat["pr_number"], chat["pushed_head"], chat["pushed_worker_head"]) == (
            7, PUSHED, WORKER_HEAD)
        cur = await db_conn.execute("SELECT ended_at FROM codaf.sandbox_attempts")
        assert (await cur.fetchone()) == (None,)  # the attempt goes on as the chat
        [first] = await _events(db_conn, "pr_updated")
        assert first["pr"] == {"number": 7, "url": PR}
        assert (first["update"]["done"], first["update"]["you"]) == (
            "Added retries.", "Set GENIE_RETRIES.")
        assert first["update"]["matters"] == [
            {"kind": "dependency", "text": "Changes dependencies: uv.lock"}]

        rig.box.update(1)
        await _tick(worker)
        [push] = rig.publisher.pushes
        assert push["state"].pushed_head == PUSHED and push["branch"] == "codaf/7-run_s1"
        assert push["expected_bundle_sha256"] == "1".rjust(64, "0")
        assert push["bundle"] == b"B1" and not push["bundle_path"].exists()  # removed after
        chat = await _chat(db_conn)
        assert (chat["seq"], chat["pushed_head"], chat["last_push_at"] is not None) == (
            1, "e" * 40, True)
        later = (await _events(db_conn, "pr_updated"))[-1]
        assert later["update"]["done"] == "More retries."
        await _tick(worker)
        assert len(rig.publisher.pushes) == 1  # the same update is pushed once
        # The seq is agent-written: a forged huge one never freezes the updates after it
        rig.box.update(999_999_999)
        await _tick(worker)
        rig.box.update(2)
        await _tick(worker)
        assert [p["expected_bundle_sha256"][-9:] for p in rig.publisher.pushes] == [
            "000000001", "999999999", "000000002"]
    finally:
        await worker.stop()


async def test_restarts_leave_open_chats_running_and_the_new_leader_re_attaches(
    pg_dsn: str, db_conn: psycopg.AsyncConnection, tmp_path: Any
) -> None:
    rig = _Rig()
    old = await rig.worker(pg_dsn, db_conn, tmp_path)
    await _shipped_with_chat(rig, old, db_conn)
    await old.stop()
    assert len(rig.client.list_all()) == 1  # a redeploy's stop() leaves the chat's Sandbox
    new = await rig.worker(pg_dsn, db_conn, tmp_path)
    try:
        assert (await _run(db_conn))[0] == "in_review"  # never failed as app_restarted
        assert (await _chat(db_conn))["state"] == "open"
        rig.box.update(1)
        t = await _tick(new)
        assert t["reaped_sandboxes"] == [] and len(rig.client.list_all()) == 1
        assert len(rig.publisher.pushes) == 1 and (await _chat(db_conn))["seq"] == 1
    finally:
        await new.stop()


async def test_close_stops_the_worker_makes_the_final_push_then_deletes_its_sandbox(
    pg_dsn: str, db_conn: psycopg.AsyncConnection, tmp_path: Any
) -> None:
    rig = _Rig()
    worker = await rig.worker(pg_dsn, db_conn, tmp_path)
    try:
        await _shipped_with_chat(rig, worker, db_conn)
        [box] = rig.client.list_all()
        rig.box.update(1)  # the last finished reply, not pushed yet
        assert await chats.request_close(db_conn, ["run_s1"], chats.OWNER_CLOSED) == ["run_s1"]
        assert "run_s1" in await chats.open_chat_runs_in(db_conn, box.sandbox_id)
        worker._chats._start_close("run_s1")  # as the next tick does
        assert "run_s1" in worker.busy_run_ids()  # a delete waits for the close
        await _tick(worker)
        await worker._chats.settle()
        assert len(rig.publisher.pushes) == 1  # the final push
        assert rig.client.list_all() == []  # its own Sandbox, deleted
        chat = await _chat(db_conn)
        assert (chat["state"], chat["close_reason"]) == ("closed", chats.OWNER_CLOSED)
        assert await _events(db_conn, "chat_closed") == [{"reason": chats.OWNER_CLOSED}]
        cur = await db_conn.execute("SELECT deleted_at, ended_at FROM codaf.sandbox_attempts")
        assert all(v is not None for v in await cur.fetchone() or (None,))
        cur = await db_conn.execute("SELECT ended_at FROM codaf.runs WHERE run_id = 'run_s1'")
        assert (await cur.fetchone())[0] is not None  # left as when the PR opened
    finally:
        await worker.stop()


async def test_a_close_while_github_is_disconnected_pushes_the_last_reply_once_it_reconnects(
    pg_dsn: str, db_conn: psycopg.AsyncConnection, tmp_path: Any
) -> None:
    rig = _Rig()
    worker = await rig.worker(pg_dsn, db_conn, tmp_path)
    try:
        await _shipped_with_chat(rig, worker, db_conn)
        rig.publisher.connected = False  # as after every redeploy, until the owner reconnects
        rig.box.update(1)
        await chats.request_close(db_conn, ["run_s1"], chats.OWNER_CLOSED)
        await _tick(worker)
        chat = await _chat(db_conn)
        assert (chat["state"], chat["final_push_pending"]) == ("closed", True)
        assert chat["push_held_reason"] == "Reconnect GitHub to update the PR"
        assert rig.client.list_all() == [] and rig.publisher.pushes == []

        rig.publisher.connected = True
        await _tick(worker)  # from the run folder: the Sandbox is gone
        chat = await _chat(db_conn)
        assert len(rig.publisher.pushes) == 1 and chat["final_push_pending"] is False
        assert (chat["seq"], chat["push_held_reason"]) == (1, None)
        await _tick(worker)
        assert len(rig.publisher.pushes) == 1
    finally:
        await worker.stop()


@pytest.mark.parametrize("why", ["cap", "sandbox_stopped", "worker_died"])
async def test_a_chat_closes_by_itself_with_the_reason_on_the_run(
    pg_dsn: str, db_conn: psycopg.AsyncConnection, tmp_path: Any, why: str
) -> None:
    rig = _Rig()
    worker = await rig.worker(pg_dsn, db_conn, tmp_path)
    try:
        await _shipped_with_chat(rig, worker, db_conn)
        [box] = rig.client.list_all()
        if why == "cap":
            await db_conn.execute("UPDATE codaf.run_chats SET closes_at = %s",
                                  (datetime.now(UTC) - timedelta(seconds=1),))
        elif why == "sandbox_stopped":
            rig.client.set_state(box.sandbox_id, SandboxState.STOPPED)
        else:
            rig.box.dead = True
        await _tick(worker)
        await worker._chats.settle()
        expected = {"cap": chats.CAP_REACHED, "sandbox_stopped": chats.SANDBOX_STOPPED,
                    "worker_died": chats.WORKER_STOPPED}[why]
        chat = await _chat(db_conn)
        assert (chat["state"], chat["close_reason"]) == ("closed", expected)
        assert rig.client.list_all() == []
    finally:
        await worker.stop()


async def test_pushes_wait_while_github_is_disconnected_and_stop_after_a_closed_pr(
    pg_dsn: str, db_conn: psycopg.AsyncConnection, tmp_path: Any
) -> None:
    rig = _Rig()
    worker = await rig.worker(pg_dsn, db_conn, tmp_path)
    try:
        await _shipped_with_chat(rig, worker, db_conn)
        rig.publisher.connected = False
        rig.box.update(1)
        await _tick(worker)
        chat = await _chat(db_conn)
        assert rig.publisher.pushes == []
        assert (chat["seq"], chat["push_held_reason"]) == (0, "Reconnect GitHub to update the PR")
        rig.publisher.connected = True
        rig.publisher.answer = PushOutcome("stopped", ("The PR was closed without merging.",))
        await _tick(worker)
        chat = await _chat(db_conn)
        assert (chat["seq"], chat["pushes_stopped"]) == (1, True)
        assert chat["push_held_reason"] == "The PR was closed without merging."
        rig.box.update(2)
        await _tick(worker)
        assert len(rig.publisher.pushes) == 1  # pushes stopped for good
    finally:
        await worker.stop()


async def _limits(db: psycopg.AsyncConnection) -> None:
    """One run at a time, $10 a day (after ``_seed``, which saves the factory's defaults)."""
    await db.execute(
        "UPDATE codaf.factories"
        " SET config = config || '{\"max_concurrency\": 1, \"daily_spend_cap_usd\": 10}'::jsonb"
    )


async def test_open_chats_count_toward_spend_not_concurrency_and_an_overlap_only_warns(
    pg_dsn: str, db_conn: psycopg.AsyncConnection, tmp_path: Any
) -> None:
    rig = _Rig()
    worker = await rig.worker(pg_dsn, db_conn, tmp_path)
    try:
        await _shipped_with_chat(rig, worker, db_conn)
        await db_conn.execute(  # the chat's run started yesterday
            "UPDATE codaf.runs SET started_at = NOW() - INTERVAL '1 day' WHERE run_id = 'run_s1'"
        )
        await _seed(db_conn, run_id="run_s2", issue=8)  # the same ** paths as the chat
        await _limits(db_conn)
        t = await _tick(worker)
        assert t["dispatched_runs"] == ["run_s2"]  # the open chat holds no concurrency slot
        [warning] = await _events(db_conn, "gate_warning", "run_s2")
        assert warning["check"] == "file_overlap" and "run_s1" in warning["text"]
        await _settle(worker)
        await _tick(worker)  # run_s2 ships and opens its chat too

        await db_conn.execute("UPDATE codaf.runs SET usd_spent = 10 WHERE run_id = 'run_s1'")
        await _seed(db_conn, run_id="run_s3", issue=9)
        await _limits(db_conn)
        await _tick(worker)
        assert (await _run(db_conn, "run_s3"))[0] == "queued"
        assert worker.holds()["run_s3"].check == "spend_cap"  # yesterday's chat counts today
    finally:
        await worker.stop()


async def test_a_reusable_sandbox_with_an_open_chat_sends_the_next_run_to_a_new_one(
    pg_dsn: str, db_conn: psycopg.AsyncConnection, tmp_path: Any
) -> None:
    rig = _Rig()
    worker = await rig.worker(pg_dsn, db_conn, tmp_path)
    try:
        await _shipped_with_chat(rig, worker, db_conn)
        # The chat runs in the owner's reusable Sandbox, which the setting picks
        box = "pf-box-0123456789"
        await rig.client.create(SandboxSpec(name=box, idle_timeout_seconds=0,
                                            persistence_enabled=True, sandbox_id=box))
        await db_conn.execute(
            """
            INSERT INTO codaf.reusable_sandboxes
              (sandbox_id, owner_user, team_id, launched_by, status)
            VALUES (%s, %s, 't1', %s, 'ready')
            """,
            (box, OWNER, OWNER),
        )
        await db_conn.execute("UPDATE codaf.run_chats SET sandbox_id = %s, reusable = TRUE",
                              (box,))
        await reusable.set_setting(db_conn, owner=OWNER, team_id="t1",
                                   mode=reusable.MODE_REUSE, sandbox_id=box)
        await _seed(db_conn, run_id="run_s2", issue=8)
        t = await _tick(worker)
        assert t["dispatched_runs"] == ["run_s2"]  # never held "waiting for Sandbox"
        _state, _summary, sandbox_id, _name = await _run(db_conn, "run_s2")
        assert sandbox_id not in (None, box)  # nor reset in the chat's Sandbox
    finally:
        await worker.stop()
