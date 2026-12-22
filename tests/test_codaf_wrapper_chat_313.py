"""TDD (#313): ``codaf_wrapper.py --omni`` keeps the worker's chat open after its first reply.

The #217 rig (a stub ``omnigent`` host and an in-process fake of the workspace Omnigent API). A
manifest with ``chat`` keeps the host and session after the first idle: ``result.json`` is still
written for the first publish, then each later reply that leaves new commits is one update in the
run folder's ``chat/`` (its bundle, then ``update.json`` last), until the app asks it to close.
"""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from codaf.execution import codaf_wrapper, omni
from test_codaf_wrapper_omni_217 import (
    APP_HANDOFF,
    HOST_ID,
    WS,
    WSID,
    FakeOmnigent,
    _claude,
    _git,
    _host_gone,
    _stub_omnigent,
)


@pytest.fixture
def repo(tmp_path: Path) -> tuple[Path, str]:
    work = tmp_path / "repo"
    work.mkdir()
    _git(work, "init", "-q", "-b", "main")
    (work / "a.txt").write_text("base\n")
    _git(work, "add", "a.txt")
    _git(work, "commit", "-q", "-m", "base")
    base = _git(work, "rev-parse", "HEAD")
    _git(work, "checkout", "-q", "-b", "codaf/7-run_o")
    return work, base


class _Chat(FakeOmnigent):
    """After the task turn's idle, each session read takes the next ``chat`` step: a snapshot,
    or a callable (the owner chatting in Omni, or the app's close) that returns one; the last
    one repeats."""

    def __init__(self, record: Path, agent: Callable[[str], None],
                 chat: list[Any]) -> None:
        super().__init__(record, agent)
        self.chat = chat
        self.chatting = False
        self.last: dict[str, Any] = {"status": "idle"}

    def __call__(self, request: Any, timeout: float) -> Any:
        is_read = request.get_method() == "GET"
        if is_read and self.chatting:
            if self.chat:
                step = self.chat.pop(0)
                self.last = step() if callable(step) else step
            self.script = [self.last]
        # This read serves the task turn's last snapshot (its idle): the chat starts after it
        first_idle = is_read and bool(self.calls_of("message")) and len(self.script) == 1
        response = super().__call__(request, timeout)
        self.chatting = self.chatting or first_idle
        return response


LAUNCH_ARGS = list(omni.OMNI_LAUNCH_ARGS)  # what the app opened the session with (#332)


def _run_chat(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, repo: tuple[Path, str],
              chat: Callable[[Path, Path], list[Any]], *, agent: Any = None,
              on_start: Callable[[_Chat], None] | None = None,
              ) -> tuple[int, Path, _Chat, Path]:
    work, base = repo
    home = tmp_path / "home"
    stub, record = _stub_omnigent(tmp_path, APP_HANDOFF)
    bundle = tmp_path / "bundle"
    run = tmp_path / "run"
    api = _Chat(record, agent or _claude(work, home), chat(bundle, record))
    monkeypatch.setattr(codaf_wrapper, "_real_home", lambda: str(home))
    monkeypatch.setattr(codaf_wrapper, "OMNIGENT_BINARY", str(stub))
    monkeypatch.setattr(codaf_wrapper, "OMNI_POLL_SECONDS", 0.02)
    monkeypatch.setattr(codaf_wrapper, "_urlopen", api)
    monkeypatch.setattr(codaf_wrapper, "_sandbox_token", lambda: "sandbox-tok")
    monkeypatch.setattr(codaf_wrapper, "session_claude_pids", lambda _repo: [])
    monkeypatch.setenv(codaf_wrapper.ALLOW_UNHARDENED_ENV, "1")
    monkeypatch.setenv("CODAF_RUN_FOLDER", str(run))
    bundle.mkdir()
    (bundle / "instructions.md").write_text("Do the ticket.")
    (bundle / "manifest.json").write_text(json.dumps({
        "base_sha": base, "branch": "codaf/7-run_o", "harness": "claude",
        "instructions_file": "instructions.md", "wall_clock_limit_seconds": 600,
        "omni": {"workspace_host": WS, "workspace_id": WSID, "host_id": HOST_ID,
                 "host_name": "sbx-run-o-1a2b", "launch_args": LAUNCH_ARGS},
        "chat": {"max_seconds": 600},
    }))
    if on_start is not None:
        on_start(api)
    rc = codaf_wrapper.run_manifest(bundle / "manifest.json", work_dir=work, omni=True)
    return rc, run, api, record


def _close(bundle: Path) -> dict[str, str]:
    (bundle / codaf_wrapper.CHAT_CLOSE_REQUEST_FILE).write_text("{}")
    return {"status": "idle"}


def _bundle_heads(bundle: Path, repo: Path) -> str:
    return _git(repo, "bundle", "list-heads", str(bundle))


def test_the_chat_stays_open_and_each_later_reply_is_one_update(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, repo: tuple[Path, str]
) -> None:
    work, _ = repo
    run = tmp_path / "run"
    seen: dict[str, Any] = {}

    def first_published(_bundle: Path, record: Path) -> dict[str, str]:
        # result.json is written for the first publish while the host and session live on
        seen["result"] = json.loads((run / "result.json").read_text())
        seen["host_alive"] = not _host_gone(record)
        return {"status": "running"}

    def second_reply() -> dict[str, str]:  # the owner asked for more in Omni
        (work / "more.txt").write_text("more")
        _git(work, "add", "more.txt")
        _git(work, "commit", "-q", "-m", "more")
        (work / "loose.txt").write_text("not committed by the worker")
        (run / "summary.json").write_text(json.dumps(
            {"done": "Added more.txt.", "you": "Set GENIE_RETRIES before merging.", "x": 1}))
        return {"status": "idle"}

    def quick_reply() -> dict[str, str]:  # over between two reads: never seen busy
        seen["update"] = json.loads((run / "chat" / "update.json").read_text())
        (work / "quick.txt").write_text("left uncommitted")
        return {"status": "idle"}

    rc, run, api, record = _run_chat(
        tmp_path, monkeypatch, repo,
        lambda bundle, rec: [lambda: first_published(bundle, rec), second_reply,
                             {"status": "idle"}, quick_reply, lambda: _close(bundle)],
    )
    assert rc == 0
    assert seen["host_alive"] is True
    assert seen["result"]["status"] == "ok" and seen["result"]["chat"] == "open"
    assert (run / "result.bundle").exists()

    update = seen["update"]
    assert update["seq"] == 1 and update["status"] == "ok"
    raw = (run / "chat" / update["bundle"]).read_bytes()
    assert update["bundle_sha256"] == hashlib.sha256(raw).hexdigest()
    # Uncommitted work is kept as the WIP commit, and the bundle holds it
    first_bundle_head = _bundle_heads(run / "chat" / update["bundle"], work).split()[0]
    assert _git(work, "log", "--format=%s", "-1", first_bundle_head) == (
        codaf_wrapper.WIP_COMMIT_MESSAGE)
    # So does the quick reply's: the newest update holds it
    newest = json.loads((run / "chat" / "update.json").read_text())
    assert newest["seq"] == 2 and newest["summary"] is None
    assert _git(work, "rev-parse", "HEAD") in _bundle_heads(run / "chat" / newest["bundle"], work)
    assert "quick.txt" in _git(work, "show", "--name-only", "--format=", "HEAD")
    # The worker's summary goes with the update (only done and you), once
    assert update["summary"] == {"done": "Added more.txt.",
                                 "you": "Set GENIE_RETRIES before merging."}
    assert not (run / "summary.json").exists()
    # The app's close: the session is stopped, the host too, and the chat says why it ended
    assert len(api.calls_of("stop_session")) == 1 and _host_gone(record)
    closed = json.loads((run / "chat" / "closed.json").read_text())
    assert closed == {"reason": "closed", "seq": 2}


@pytest.mark.parametrize(
    ("ending", "reason"),
    [
        ("close_mid_reply", "closed"),
        ("runner_lost", "omni_runner_lost"),  # and every relaunch failed to bring it back (#332)
        ("host_exits", "omni_host_exited"),
    ],
)
def test_the_chat_ends_on_close_or_when_its_worker_goes_away_without_a_new_update(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, repo: tuple[Path, str],
    ending: str, reason: str,
) -> None:
    monkeypatch.setattr(codaf_wrapper, "OMNI_RUNNER_RELAUNCH_WAIT_SECONDS", 0.0)
    work, _ = repo

    def busy_then_end(bundle: Path, record: Path) -> list[Any]:
        def mid_reply() -> dict[str, Any]:
            (work / "half.txt").write_text("half done")
            _git(work, "add", "half.txt")
            _git(work, "commit", "-q", "-m", "half")
            if ending == "close_mid_reply":  # Close confirmed while the worker is mid-reply
                _close(bundle)
                return {"status": "running"}
            if ending == "host_exits":
                os.kill(json.loads(record.read_text())["pid"], 9)
                return {"status": "running"}
            return {"status": "idle", "runner_online": False}
        after = ({"status": "idle", "runner_online": False} if ending == "runner_lost"
                 else {"status": "running"})
        return [{"status": "running"}, mid_reply, after]

    rc, run, api, record = _run_chat(tmp_path, monkeypatch, repo, busy_then_end)
    assert rc == 0
    # Only what existed at the last finished reply is ever pushed: no update for this one
    assert not (run / "chat" / "update.json").exists()
    assert json.loads((run / "chat" / "closed.json").read_text()) == {"reason": reason, "seq": 0}
    assert len(api.calls_of("stop_session")) == 1 and _host_gone(record)
    relaunches = codaf_wrapper.OMNI_RUNNER_RELAUNCH_TRIES if ending == "runner_lost" else 0
    assert len(api.calls_of("retry_session")) == relaunches


def test_no_chat_opens_when_the_first_task_does_not_end_cleanly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, repo: tuple[Path, str]
) -> None:
    work, _ = repo
    denied = {"tool": "Bash", "command": "databricks jobs delete 1", "approvable": True}
    agent = _claude(work, tmp_path / "home", approval=denied, run_folder=tmp_path / "run")
    rc, run, api, record = _run_chat(tmp_path, monkeypatch, repo, lambda _b, _r: [],
                                     agent=agent)
    assert rc == codaf_wrapper.ASK_HUMAN_EXIT_CODE
    result = json.loads((run / "result.json").read_text())
    assert result["status"] == "awaiting_input" and "chat" not in result
    assert len(api.calls_of("stop_session")) == 1 and _host_gone(record)
    assert not (run / "chat").exists()


def test_the_task_asks_the_worker_for_a_summary_of_each_update() -> None:
    message = codaf_wrapper.omni_task_message(
        "Do it.", Path("/w/instructions.md"), summary_path=Path("/runs/r1/summary.json")
    )
    assert "/runs/r1/summary.json" in message and '"done"' in message and '"you"' in message
