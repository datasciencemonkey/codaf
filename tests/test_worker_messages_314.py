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
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest

from codaf.execution import omni
from codaf.execution.codaf_wrapper import message_event
from codaf.interfaces.credentials import BrokerCredentialProvider
from codaf.protocols import FakeCredentialBroker
from codaf.worker import messaging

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
