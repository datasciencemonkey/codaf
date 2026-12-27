"""TDD (#314): Message the worker, the app's side of the run's Omni session and its transcript.

``OmniSessions`` posts the owner's message to the run's own session (the wrapper's
``message_event`` shape) and reads its status, on the owner's secure-code credential. Omnigent
cannot say whether a message arrived or what the worker answered (#311), so both are read from
the run's Claude transcript in the Sandbox (``messaging.TRANSCRIPT_PY``).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

import httpx
import psycopg
import pytest
from tests.fake_sandbox import ExecCall

from codaf.app import create_main_app
from codaf.config import load_settings
from codaf.execution import omni
from codaf.execution.codaf_wrapper import message_event
from codaf.interfaces.credentials import BrokerCredentialProvider
from codaf.interfaces.sandbox import ExecResult
from codaf.protocols import FakeCredentialBroker
from codaf.worker import chats, messaging
from codaf.worker.loop import FactoryWorker
from test_worker_open_chat_313 import OWNER, _events, _Rig, _Sessions, _shipped_with_chat

WSID = "7474645105283837"
HOST_ID = "b9d76fce1826407faecdf7bf1d797dfd"
SESSION = "2191518998669678"
WS = "https://example.cloud.databricks.com"


def _sessions(answer: int, seen: list[httpx.Request], state: str = "RUNNING") -> omni.OmniSessions:
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(answer, json={"queued": True, "pending_id": "pending_" + "0" * 32})

    provider = BrokerCredentialProvider(FakeCredentialBroker(token="owner-token", state=state))
    return omni.OmniSessions(WS, WSID, provider, transport=httpx.MockTransport(handler))


@pytest.mark.parametrize(
    ("answer", "kind"),
    [(202, None), (403, "signed_out"), (404, "gone"), (503, "unreachable"), (409, "refused")],
)
async def test_a_message_goes_to_the_runs_own_session_as_the_owner(
    answer: int, kind: str | None
) -> None:
    seen: list[httpx.Request] = []
    sessions = _sessions(answer, seen)
    if kind is None:
        await sessions.post_message(HOST_ID, SESSION, "Add a retry too")
    else:
        with pytest.raises(omni.OmniCallError) as failed:
            await sessions.post_message(HOST_ID, SESSION, "Add a retry too")
        assert (failed.value.kind, failed.value.status) == (kind, answer)
    [request] = seen
    assert (request.method, request.url.path) == (
        "POST", f"/api/2.0/omnigent/v1/sessions/{SESSION}/events")
    assert request.headers["Authorization"] == "Bearer owner-token"
    assert request.headers["X-Databricks-Org-Id"] == WSID
    assert request.headers["X-Databricks-Omnigent-Slice-Key"] == HOST_ID
    assert json.loads(request.content) == message_event("Add a retry too")


async def test_nothing_is_sent_for_an_id_that_is_not_plain_or_while_signed_out() -> None:
    seen: list[httpx.Request] = []
    sessions = _sessions(202, seen)
    for host_id, session_id in ((HOST_ID, SESSION + "\n"), (HOST_ID, "../1"), ("x" * 32, SESSION)):
        with pytest.raises(omni.OmniCallError) as refused:
            await sessions.post_message(host_id, session_id, "hi")
        assert refused.value.kind == "invalid"
        with pytest.raises(omni.OmniCallError):
            await sessions.session_status(host_id, session_id)
    with pytest.raises(omni.OmniCallError) as signed_out:
        await _sessions(202, seen, state="EXPIRED").post_message(HOST_ID, SESSION, "hi")
    assert signed_out.value.kind == "signed_out"
    assert seen == []


def _record(kind: str, at: str, **fields: object) -> dict[str, object]:
    return {"type": kind, "timestamp": at, **fields}


def _user(at: str, content: object) -> dict[str, object]:
    return _record("user", at, message={"role": "user", "content": content})


def _assistant(at: str, text: str) -> dict[str, object]:
    return _record("assistant", at, message={"content": [{"type": "text", "text": text}]})


def _transcript(project: Path, name: str, records: list[dict[str, object]], mtime: int) -> None:
    path = project / name
    path.write_text("\n".join(json.dumps(r) for r in records) + "\nnot json\n")
    os.utime(path, (mtime, mtime))


def _read(projects: Path, messages: list[tuple[str, float, str]]) -> messaging.TranscriptRead:
    argv = messaging.transcript_argv(REPO, messages, projects_root=str(projects))
    assert argv[0] == "/usr/bin/python3" and argv[1:3] == ["-I", "-S"]
    done = subprocess.run([sys.executable, *argv[1:]], capture_output=True, text=True,  # noqa: S603
                          check=True, timeout=30)
    read = messaging.read_transcript_output(done.stdout)
    assert read is not None
    return read


REPO = "/home/sandbox-agent/.partyfact/run-a/repo"


def test_the_transcript_says_which_messages_arrived_once_each_and_the_latest_reply(
    tmp_path: Path,
) -> None:
    project = tmp_path / "-home-sandbox-agent--partyfact-run-a-repo"
    project.mkdir()
    t = 1_790_000_000.0
    iso = lambda s: datetime.fromtimestamp(t + s, UTC).isoformat().replace("+00:00", "Z")  # noqa: E731
    # The first runner's transcript (a relaunch starts another): the task, then a reply
    _transcript(project, "a.jsonl", [
        _user(iso(0), "Here is your task: add a retry"),
        _assistant(iso(5), "Working on it"),
    ], mtime=int(t) + 10)
    _transcript(project, "b.jsonl", [
        # taken mid-turn, as typed: a queued command
        _record("attachment", iso(61), attachment={
            "type": "queued_command", "commandMode": "prompt", "prompt": "Add a  retry\ntoo"}),
        _record("attachment", iso(62), attachment={
            "type": "queued_command", "commandMode": "bash", "prompt": "yes"}),
        _user(iso(63), [{"type": "tool_result", "content": "yes"}]),
        _record("user", iso(64), isMeta=True, message={"role": "user", "content": "yes"}),
        _user(iso(121), [{"type": "text", "text": "yes"}]),  # taken while idle
        _assistant(iso(130), "Done: \x07retries\x00 added.\n\n" + "x" * 400),
    ], mtime=int(t) + 200)
    (project / "c.jsonl").symlink_to(project / "a.jsonl")  # never followed

    read = _read(tmp_path, [
        ("a" * 32, t + 60, "Add a retry too"),
        ("b" * 32, t + 120, "yes"),
        ("c" * 32, t + 125, "yes"),  # the same text again: one prompt answers one message
        ("d" * 32, t + 100, "Here is your task: add a retry"),  # only an earlier prompt
    ])

    assert read.delivered == frozenset({"a" * 32, "b" * 32})
    assert read.reply is not None
    assert read.reply.text.startswith("Done: retries added. xxx")
    assert len(read.reply.text) == messaging.REPLY_MAX_CHARS and read.reply.text.endswith("…")
    assert read.reply.at == datetime.fromtimestamp(t + 130, UTC)
    assert _read(tmp_path / "none", [("a" * 32, t, "hi")]) == messaging.TranscriptRead(
        frozenset(), None)


# --- the worker: delivered, the latest reply, and Omni's reach ---------------------------------
# A real dispatch opens run_s1's chat (the #313 rig); the transcript exec runs TRANSCRIPT_PY
# itself, against a local projects root.
RUN_REPO_DIR = "-home-sandbox-agent--partyfact-run-s1-repo"


class _Omni(_Sessions):
    """The #313 rig's sessions, plus the status the watcher reads."""

    def __init__(self) -> None:
        self.status: dict[str, object] = {"status": "idle", "runner_online": True}
        self.error: omni.OmniCallError | None = None

    async def session_status(self, host_id: str, session_id: str) -> dict[str, object]:
        if self.error is not None:
            raise self.error
        return {**self.status, "host_id": host_id}


class _Transcripts:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.project = root / RUN_REPO_DIR
        self.project.mkdir(parents=True)
        self.reads = 0
        self.broken = False  # the exec fails, as on a Sandbox hiccup

    def write(self, *records: dict[str, object]) -> None:
        (self.project / "t.jsonl").write_text("\n".join(json.dumps(r) for r in records))

    def __call__(self, call: ExecCall) -> ExecResult | None:
        if messaging.TRANSCRIPT_TAG not in call.argv[:6]:
            return None
        self.reads += 1
        if self.broken:
            return ExecResult(1, "", "")
        argv = [sys.executable, *call.argv[1:6], str(self.root), *call.argv[7:]]
        done = subprocess.run(argv, capture_output=True, text=True, timeout=30)  # noqa: S603
        return ExecResult(done.returncode, done.stdout, done.stderr)


@pytest.fixture(autouse=True)
def _fast(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(chats, "CHAT_POLL_SECONDS", 0.0)
    monkeypatch.setattr(messaging, "MESSAGE_POLL_SECONDS", 0.0)


async def _chat_rig(
    pg_dsn: str, db: psycopg.AsyncConnection, tmp_path: Path
) -> tuple[_Rig, FactoryWorker, _Omni, _Transcripts]:
    rig = _Rig()
    sessions = _Omni()
    rig.dispatcher.omni_sessions = sessions  # type: ignore[assignment]
    transcripts = _Transcripts(tmp_path / "projects")
    rig.client.add_exec_handler(transcripts)
    worker = await rig.worker(pg_dsn, db, tmp_path)
    await _shipped_with_chat(rig, worker, db)
    return rig, worker, sessions, transcripts


async def _send(db: psycopg.AsyncConnection, text: str, minutes_ago: int = 0) -> str:
    target = await messaging.load_target(db, "run_s1", OWNER)
    assert target is not None and messaging.blocked_reason(target) is None
    message_id = await messaging.record(db, target, OWNER, text, None, via="app")
    assert message_id is not None
    await messaging.settle_post(db, message_id, messaging.Delivery(True))
    await db.execute(
        "UPDATE codaf.worker_messages SET sent_at = NOW() - make_interval(mins => %s)"
        " WHERE message_id = %s", (minutes_ago, message_id))
    return message_id


async def _tick(worker: FactoryWorker) -> None:
    await worker.tick()
    await worker._chats.settle()
    await worker._messages.settle()


async def _state(db: psycopg.AsyncConnection, message_id: str) -> tuple[object, ...]:
    cur = await db.execute(
        "SELECT state, reason, delivered_at IS NOT NULL FROM codaf.worker_messages"
        " WHERE message_id = %s", (message_id,))
    row = await cur.fetchone()
    assert row is not None
    return tuple(row)


def _now_iso(seconds: float = 0) -> str:
    return datetime.fromtimestamp(time.time() + seconds, UTC).isoformat()


async def test_the_worker_sees_a_message_arrive_and_records_the_latest_reply_once(
    pg_dsn: str, db_conn: psycopg.AsyncConnection, tmp_path: Path
) -> None:
    _rig, worker, _sessions_, transcripts = await _chat_rig(pg_dsn, db_conn, tmp_path)
    try:
        message_id = await _send(db_conn, "Add a retry too")
        transcripts.write(
            _record("attachment", _now_iso(1), attachment={
                "type": "queued_command", "commandMode": "prompt", "prompt": "Add a retry too"}),
            _assistant(_now_iso(2), "Done: retries added.\nTests pass."),
        )
        await _tick(worker)
        await _tick(worker)

        assert await _state(db_conn, message_id) == ("delivered", None, True)
        sent = await _events(db_conn, "worker_message")
        assert [(e["message_id"], e["state"]) for e in sent] == [
            (message_id, "sent"), (message_id, "delivered")]
        [reply] = await _events(db_conn, "worker_reply")  # once, though read twice
        assert reply["text"] == "Done: retries added. Tests pass."
        assert reply["untrusted"] is True and datetime.fromisoformat(reply["at"])
    finally:
        await worker.stop()


async def test_a_message_the_worker_has_not_picked_up_in_ten_minutes_fails_then_can_arrive(
    pg_dsn: str, db_conn: psycopg.AsyncConnection, tmp_path: Path
) -> None:
    _rig, worker, _sessions_, transcripts = await _chat_rig(pg_dsn, db_conn, tmp_path)
    try:
        message_id = await _send(db_conn, "Add a retry too", minutes_ago=11)
        transcripts.broken = True  # it times out even when the transcript cannot be read
        await _tick(worker)
        assert await _state(db_conn, message_id) == ("failed", messaging.NOT_PICKED_UP, False)

        transcripts.broken = False
        transcripts.write(_user(_now_iso(), "Add a retry too"))  # late, but there
        await _tick(worker)
        assert await _state(db_conn, message_id) == ("delivered", None, True)
        states = [e["state"] for e in await _events(db_conn, "worker_message")]
        assert states == ["sent", "failed", "delivered"]
    finally:
        await worker.stop()


async def test_a_message_still_waiting_when_the_chat_closes_fails_with_the_reason(
    pg_dsn: str, db_conn: psycopg.AsyncConnection, tmp_path: Path
) -> None:
    _rig, worker, _sessions_, transcripts = await _chat_rig(pg_dsn, db_conn, tmp_path)
    try:
        message_id = await _send(db_conn, "Add a retry too")
        await db_conn.execute("UPDATE codaf.run_chats SET state = 'closed'")
        reads = transcripts.reads
        await _tick(worker)
        assert await _state(db_conn, message_id) == ("failed", messaging.STOPPED_BEFORE, False)
        assert transcripts.reads == reads  # a closed chat's Sandbox is not read
    finally:
        await worker.stop()


async def test_the_worker_reads_omni_so_the_bubble_says_when_the_worker_is_offline(
    pg_dsn: str, db_conn: psycopg.AsyncConnection, tmp_path: Path
) -> None:
    _rig, worker, sessions, _transcripts = await _chat_rig(pg_dsn, db_conn, tmp_path)
    settings = load_settings(
        {"CODAF_DEV_MODE": "true", "CODAF_DEVELOPER_MODE": "true",
         "CODAF_OWNER_USER": OWNER, "CODAF_JWKS_SUBJECT": OWNER})
    app = create_main_app(settings=settings, broker=FakeCredentialBroker())
    app.state.db_conn, app.state.worker = db_conn, worker

    async def bubble() -> tuple[bool, str | None]:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("203.0.113.5", 44444)),
            base_url="http://localhost:8000",
        ) as client:
            resp = await client.get("/api/floor/runs/run_s1", headers={"X-Forwarded-User": OWNER})
        chat = resp.json()["chat"]
        return chat["can_message"], chat["message_blocked_reason"]

    try:
        await _tick(worker)
        assert await bubble() == (True, None)
        # #332: only the runner went away (a crash, an Omni Stop): a message relaunches it
        sessions.status.update(runner_online=False, host_online=True)
        await _tick(worker)
        assert await bubble() == (True, None)
        sessions.status["host_online"] = False
        await _tick(worker)
        assert await bubble() == (False, messaging.WORKER_OFFLINE)
        sessions.error = omni.OmniCallError("signed_out", 403)
        await _tick(worker)
        assert await bubble() == (False, messaging.SIGN_IN)
        sessions.error = None
        sessions.status.update(runner_online=True, host_online=True)
        await _tick(worker)
        assert await bubble() == (True, None)
    finally:
        await worker.stop()
