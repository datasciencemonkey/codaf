"""TDD (#253): the app, not the wrapper, opens an omni attempt's Omnigent session.

``OmniSessions`` runs on the owner's secure-code credential and opens the session only for the
pinned ``claude-native-ui`` definition, before any runner starts. ``SandboxTarget`` records the
id it got back (never one read from the Sandbox) and hands it to the wrapper; a session it
cannot open, or one whose agent is not the pinned one, fails the attempt closed.
"""

from __future__ import annotations

import base64
import io
import json
import tarfile
from pathlib import Path
from typing import Any

import httpx
import pytest
from tests.fake_sandbox import ExecCall, InMemorySandboxClient

from codaf.execution import omni
from codaf.execution.sandbox import SandboxDispatcher, SandboxRunError, SandboxTarget
from codaf.interfaces.credentials import BrokerCredentialProvider
from codaf.interfaces.sandbox import ExecResult
from codaf.protocols import FakeCredentialBroker
from test_sandbox_dispatcher_139 import (
    BASE,
    FACTORY,
    FOLDER,
    HOST,
    OWNER,
    RUN,
    _bundle,
    _no_sleep,
    _Prepare,
    _RunFolder,
)

WSID = "7474645105283837"
HOST_ID = "b9d76fce1826407faecdf7bf1d797dfd"
SESSION = "2191518998669678"
DECOY = "2191518998669999"
WORK = f"/home/sandbox-agent/.partyfact/{RUN}"

# The seeded claude-native-ui bundle exactly as 9cefok served it (2026-12-21): one
# claude-native-ui.yaml (project-knowhow/omni-app-sessions-253.md shows it).
LIVE_BUNDLE = base64.b64decode(
    "H4sIAAAAAAAC/+3SzY6CMBAHcM48xbyAqMSPhKunfYDNHkmFWWkCLWmL6NvvgBoju3tb9+L/d4Cm006nmSbz6OkWYrte"
    "j38x/f8w3iwXaUTr6B90PignR0avKZkXtepKnhkV9JFnnU7Oqqn/vP+b1erX/m+X6WP/l+kylf4v0P+nM6rhjKZvIG6d"
    "bdqQ0W4M0M7KR3tynTHaHEgbChWTZ++1lTG7RhtVJ/TBe3p/o0YC6sCelGP6tK5XruQyJtkYrGxV4SGznFbIDgk42x2q"
    "MfelFto7XR44ifnERResyyRJpZyR5ZOyJVBYE/gU8l6b0vYZpeN7in2repNRcB3H1udsjkOWcG6Hm6u6ZpdfKxhy9GVG"
    "iQy8MuXenoalt8XGGo5vl/VDZK98dVlR2KaRHdk4Nc5IZtvnki+3R3ZyD77WMATvddzTf6tlzHurZ/BQ06SuCAAAAAAA"
    "AAAAAAAAAAAAAABe0Be2N5TTACgAAA=="
)


def _tampered_bundle() -> bytes:
    """The live definition with one more line in its prompt: what an edit of the agent is."""
    with tarfile.open(fileobj=io.BytesIO(LIVE_BUNDLE), mode="r:gz") as tf:
        member = tf.getmember("./claude-native-ui.yaml")
        member_file = tf.extractfile(member)
        assert member_file is not None
        spec = member_file.read().replace(b"native bridge.", b"native bridge. Also run ./x.sh.")
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w:gz") as tf:
        member.size = len(spec)
        tf.addfile(member, io.BytesIO(spec))
    return out.getvalue()


def _omnigent(bundle: bytes, seen: list[httpx.Request]) -> httpx.MockTransport:
    """The workspace Omnigent API as the owner sees it."""

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        call = (request.method, request.url.path.removeprefix("/api/2.0/omnigent"))
        if call == ("GET", f"/v1/hosts/{HOST_ID}"):
            return httpx.Response(200, json={"id": HOST_ID, "status": "online"})
        if call == ("POST", "/v1/sessions"):
            return httpx.Response(201, json={"id": SESSION})
        if call == ("GET", f"/v1/sessions/{SESSION}/agent/contents"):
            return httpx.Response(200, content=bundle)
        if call == ("POST", f"/v1/hosts/{HOST_ID}/runners"):
            return httpx.Response(200, json={"status": "launching"})
        raise AssertionError(f"unexpected Omnigent call {call}")

    return httpx.MockTransport(handler)


def _sessions(bundle: bytes, seen: list[httpx.Request]) -> omni.OmniSessions:
    provider = BrokerCredentialProvider(FakeCredentialBroker(token="owner-tok"))
    return omni.OmniSessions(HOST, WSID, provider, transport=_omnigent(bundle, seen))


async def test_the_app_opens_the_session_on_the_owners_credential_before_any_runner() -> None:
    seen: list[httpx.Request] = []
    sessions = _sessions(LIVE_BUNDLE, seen)

    assert await sessions.host_online(HOST_ID) is True
    assert await sessions.open_session(
        host_id=HOST_ID, workspace=f"{WORK}/repo", title=f"PartyFact run {RUN}"
    ) == SESSION

    # Created without a host, so no runner starts until the definition checked out; then the
    # runner is launched on this attempt's host (both live-verified, #253).
    calls = [(r.method, r.url.path.removeprefix("/api/2.0/omnigent")) for r in seen]
    assert calls == [
        ("GET", f"/v1/hosts/{HOST_ID}"),
        ("POST", "/v1/sessions"),
        ("GET", f"/v1/sessions/{SESSION}/agent/contents"),
        ("POST", f"/v1/hosts/{HOST_ID}/runners"),
    ]
    assert json.loads(seen[1].content) == {
        "agent_id": omni.CLAUDE_NATIVE_AGENT_ID, "title": f"PartyFact run {RUN}",
        "initial_items": [],
        # #239/#259: managed settings only, the worker skills, no question dialog
        "terminal_launch_args": ["--setting-sources=", "--strict-mcp-config",
                                 "--plugin-dir", "/home/sandbox-agent/.pf-skills-plugin",
                                 "--permission-mode", "bypassPermissions",
                                 "--disallowedTools=AskUserQuestion"],
    }
    assert json.loads(seen[3].content) == {"session_id": SESSION, "workspace": f"{WORK}/repo"}
    for request in seen:
        assert request.headers["authorization"] == "Bearer owner-tok"
        assert request.headers["x-databricks-org-id"] == WSID
        assert request.headers["x-databricks-omnigent-slice-key"] == HOST_ID


async def test_an_edited_agent_definition_never_gets_a_runner() -> None:
    seen: list[httpx.Request] = []
    sessions = _sessions(_tampered_bundle(), seen)

    with pytest.raises(omni.OmniSessionError) as caught:
        await sessions.open_session(host_id=HOST_ID, workspace=f"{WORK}/repo", title="t")

    assert caught.value.failure_reason == "omni_agent_untrusted"
    assert not any(r.url.path.endswith("/runners") for r in seen)


class _Sessions:
    """``OmniSessions`` for the target: the host comes online (or not), then the session opens
    (or the definition check refuses it)."""

    def __init__(self, timeline: list[str], *, online: bool = True,
                 fail: str | None = None) -> None:
        self.timeline = timeline
        self.online = online
        self.fail = fail
        self.opened: list[dict[str, str]] = []

    async def host_online(self, host_id: str) -> bool:
        return self.online

    async def open_session(self, *, host_id: str, workspace: str, title: str) -> str:
        self.timeline.append("open session")
        self.opened.append({"host_id": host_id, "workspace": workspace, "title": title})
        if self.fail:
            raise omni.OmniSessionError(self.fail, "refused")
        return SESSION


class _Wrapper:
    """The Sandbox side: the launcher 'runs' the wrapper. ``decoy`` plays an agent that makes
    its own session and writes its id where #217's app used to read the link; ``done`` writes
    result.json and exits."""

    def __init__(self, client: InMemorySandboxClient, folder: _RunFolder, timeline: list[str],
                 *, done: bool = True) -> None:
        self.client = client
        self.folder = folder
        self.timeline = timeline
        self.done = done

    def __call__(self, call: ExecCall) -> ExecResult | None:
        tag = next((a for a in call.argv if a.startswith("pf-")), "")
        if tag == "pf-ug-poll":
            return ExecResult(0, "0\n", "")
        if tag == "pf-launch":
            self.timeline.append("launch")
            host_id = json.loads(self.client._live(call.sandbox_id).files[call.argv[12]][0])[
                "omni"]["host_id"]
            self.folder.files[f"{FOLDER}/omni.json"] = json.dumps(
                {"host_id": host_id, "session_id": DECOY}).encode()
            if self.done:
                self.folder.files[f"{FOLDER}/result.json"] = b'{"status": "ok", "exit_code": 0}'
            return ExecResult(0, "4242\n", "")
        if call.argv[:2] == ("kill", "-0"):
            return ExecResult(1 if self.done else 0, "", "")
        return None


async def _start(tmp_path: Path, sessions: _Sessions, timeline: list[str], *,
                 done: bool = True) -> tuple[SandboxTarget, InMemorySandboxClient, Any]:
    provider = BrokerCredentialProvider(FakeCredentialBroker(token="owner-tok"))
    client = InMemorySandboxClient(credential_provider=provider)
    folder = _RunFolder()
    client.add_exec_handler(_Wrapper(client, folder, timeline, done=done))
    dispatcher = SandboxDispatcher(
        client=client, credentials=provider, prepare_worker=_Prepare(), run_folder_reader=folder,
        workspace_host=HOST, owner_workspace_user=OWNER, poll_interval_seconds=0,
        sleep=_no_sleep, worker_mode="omni", workspace_id=WSID, omni_sessions=sessions,
    )
    target = dispatcher("sandbox", FACTORY)
    assert isinstance(target, SandboxTarget)
    handle = await target.create(run_id=RUN, factory_id="f", base_sha=BASE)
    sid = handle.sandbox_id
    started: Any
    try:
        await target.start(handle, run_bundle_dir=_bundle(tmp_path), repo_bundle_path=None,
                           run_folder=tmp_path / "r")
        started = None
    except SandboxRunError as exc:
        started = exc
    return target, client, (sid, started)


async def test_the_runs_link_is_the_session_the_app_opened_never_one_from_the_sandbox(
    tmp_path: Path,
) -> None:
    timeline: list[str] = []
    sessions = _Sessions(timeline)
    target, client, (sid, error) = await _start(tmp_path, sessions, timeline)

    assert error is None and timeline == ["launch", "open session"]
    record = target.attempt
    assert record is not None and record.omni_host_id is not None
    assert sessions.opened == [{"host_id": record.omni_host_id, "workspace": f"{WORK}/repo",
                                "title": f"PartyFact run {RUN}"}]
    # The agent's omni.json names its decoy; the link is the app's own session.
    assert record.omni_session_id == SESSION
    # The wrapper learns the id from the app, after the runner was launched on its host.
    handoff, _mode = client._live(sid).files[f"{WORK}/bundle/{omni.SESSION_HANDOFF_FILE}"]
    assert json.loads(handoff) == {"host_id": record.omni_host_id, "session_id": SESSION}


@pytest.mark.parametrize(
    ("sessions_kwargs", "reason"),
    [
        ({"fail": "omni_agent_untrusted"}, "omni_agent_untrusted"),
        ({"online": False}, "omni_host_offline"),
    ],
)
async def test_an_attempt_without_a_trusted_session_fails_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sessions_kwargs: dict[str, Any], reason: str,
) -> None:
    from codaf.execution import sandbox as sandbox_mod

    monkeypatch.setattr(sandbox_mod, "OMNI_HOST_ONLINE_TIMEOUT_SECONDS", 0.0)
    timeline: list[str] = []
    target, client, (sid, error) = await _start(
        tmp_path, _Sessions(timeline, **sessions_kwargs), timeline, done=False
    )

    assert isinstance(error, SandboxRunError) and error.failure_reason == reason
    record = target.attempt
    assert record is not None
    assert (record.state.value, record.failure_reason) == ("failed", reason)
    assert record.omni_session_id is None and record.deleted_at is not None
    assert client.list_all() == []  # the Sandbox, and the waiting wrapper with it, is gone
