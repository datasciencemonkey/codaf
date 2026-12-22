"""TDD (#332): an open chat's worker stays online while idle and reconnects to the same
conversation.

The #217/#313 rigs (a stub ``omnigent`` host and an in-process fake of the workspace Omnigent
API). Each run's host gets its own Omnigent config with the runner's idle watchdog off; after
the first reply the wrapper stores ``--resume <claude session id>`` in the session's launch
args (read only from the run's own transcripts); a runner that goes away leaves the chat open
for the owner's next message, and its lost claude is stopped.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest
import yaml

from codaf.execution import codaf_wrapper
from test_codaf_wrapper_chat_313 import _close, _run_chat
from test_codaf_wrapper_omni_217 import TRANSCRIPT_ID, FakeOmnigent, _claude, _git, _run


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


def test_each_runs_host_has_its_own_omnigent_config_with_the_idle_watchdog_off(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, repo: tuple[Path, str]
) -> None:
    work, _ = repo
    home = tmp_path / "home"
    (home / ".omnigent").mkdir(parents=True)
    # The image links it to the platform's copy (live, 9cefok)
    platform = tmp_path / "run-lakebox" / "omnigent-config.yaml"
    platform.parent.mkdir()
    platform.write_text(
        "host:\n  name: box\nrunner:\n  idle_timeout_s: 3600\n  threadpool_max_workers: 4\n"
        "# kept\nother: 1\n"
    )
    (home / ".omnigent" / "config.yaml").symlink_to(platform)
    monkeypatch.setattr(codaf_wrapper, "OMNI_PLATFORM_CONFIG", str(platform))
    rc, _run_folder, _api, record = _run(
        tmp_path, monkeypatch, repo, lambda rec: FakeOmnigent(rec, _claude(work, home))
    )
    assert rc == 0
    env = json.loads(record.read_text())["env"]
    # The run's work dir (the bundle's parent), so runs sharing a Sandbox never share one
    config_home = tmp_path / "omni-config"
    assert env["OMNIGENT_CONFIG_HOME"] == str(config_home)
    config = config_home / "config.yaml"
    assert config_home.stat().st_mode & 0o777 == 0o700 and config.stat().st_mode & 0o777 == 0o600
    # A copy of the Sandbox's own config (the host's settings), its runner block replaced
    assert yaml.safe_load(config.read_text()) == {
        "host": {"name": "box"}, "other": 1, "runner": {"idle_timeout_s": 0}}
    # A link anywhere else, or a second name of a file (an agent's, to a credential file), is
    # never copied
    secret = tmp_path / "databrickscfg"
    secret.write_text("[DEFAULT]\ntoken = x\n")
    source = home / ".omnigent" / "config.yaml"
    for plant in (source.symlink_to, source.hardlink_to):
        source.unlink()
        plant(secret)
        codaf_wrapper.write_omni_config(config_home)
        assert yaml.safe_load(config.read_text()) == {"runner": {"idle_timeout_s": 0}}


NEIGHBOUR = "0d6c9f3a-5b1e-4c7d-8e2f-9a0b1c2d3e4f"  # another run's conversation


def test_the_resume_id_is_a_uuid_named_transcript_in_this_runs_own_project_only(
    tmp_path: Path,
) -> None:
    home = tmp_path / "home"
    repo = tmp_path / ".partyfact" / "run_a" / "repo"
    repo.mkdir(parents=True)
    projects = home / ".claude" / "projects"
    own = projects / codaf_wrapper.claude_project_dir(repo)
    other = projects / codaf_wrapper.claude_project_dir(tmp_path / ".partyfact" / "run_b" / "repo")
    own.mkdir(parents=True)
    other.mkdir()

    def put(folder: Path, name: str, at: float) -> None:
        (folder / name).write_text("{}\n")
        os.utime(folder / name, (at, at))

    assert codaf_wrapper.claude_session_uuid(repo, str(home)) is None  # no transcript yet
    put(own, f"{TRANSCRIPT_ID}.jsonl", 100)
    put(other, f"{NEIGHBOUR}.jsonl", 500)  # newer, but another run's
    # Newer, but not a plain uuid name: never a launch argument
    for i, name in enumerate(("--dangerously-skip-permissions.jsonl", f"{TRANSCRIPT_ID}\n.jsonl",
                              f"{NEIGHBOUR.upper()}.jsonl", "agent-1a2b3c.jsonl")):
        put(own, name, 200 + i)
    (own / f"{NEIGHBOUR[:-1]}9.jsonl").symlink_to(other / f"{NEIGHBOUR}.jsonl")  # a link
    assert codaf_wrapper.claude_session_uuid(repo, str(home)) == TRANSCRIPT_ID
    # A copy of another run's conversation planted here: its id is that run's, so none
    put(own, f"{NEIGHBOUR}.jsonl", 300)
    assert codaf_wrapper.claude_session_uuid(repo, str(home)) is None


def test_after_the_first_reply_any_relaunch_resumes_the_same_conversation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, repo: tuple[Path, str]
) -> None:
    from test_codaf_wrapper_chat_313 import LAUNCH_ARGS

    work, _ = repo
    project = tmp_path / "home" / ".claude" / "projects" / codaf_wrapper.claude_project_dir(work)

    def new_conversation() -> dict[str, Any]:  # the worker ran /clear: another transcript
        (project / f"{NEIGHBOUR}.jsonl").write_text("{}\n")
        later = os.stat(project / f"{TRANSCRIPT_ID}.jsonl").st_mtime + 5
        os.utime(project / f"{NEIGHBOUR}.jsonl", (later, later))
        return {"status": "idle"}

    rc, _run_folder, api, _record = _run_chat(
        tmp_path, monkeypatch, repo,
        lambda bundle, _rec: [{"status": "idle"}, new_conversation, {"status": "idle"},
                              lambda: _close(bundle)],
    )
    assert rc == 0
    # Stored once per conversation, as the app's own launch args plus --resume
    assert api.patches == [
        {"terminal_launch_args": [*LAUNCH_ARGS, "--resume", TRANSCRIPT_ID]},
        {"terminal_launch_args": [*LAUNCH_ARGS, "--resume", NEIGHBOUR]},
    ]


OLD_CLAUDE = [(4242, 777)]  # (pid, start time) of the lost runner's claude


@pytest.mark.parametrize(
    ("back", "grace", "stopped"),
    [
        # the owner's message relaunched it (a new runner): the old claude, alive in its old
        # tmux pane (live), is stopped, so two claudes never write one conversation and repo
        ("r2", 60.0, [OLD_CLAUDE]),
        ("r1", 60.0, []),  # the same runner back (a tunnel blip): its claude is the live one
        ("r2", 0.0, [OLD_CLAUDE]),  # gone longer than the grace: stopped once, before that
    ],
)
def test_a_runner_that_goes_away_leaves_the_chat_open_for_the_next_message(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, repo: tuple[Path, str],
    back: str, grace: float, stopped: list[Any],
) -> None:
    monkeypatch.setattr(codaf_wrapper, "OMNI_LOST_CLAUDE_GRACE_SECONDS", grace)
    work, _ = repo
    # A crash or the owner's Stop in Omni (the snapshot cannot tell them apart): nothing
    # relaunches it but the owner's next message, which resumes the chat
    offline = {"status": "idle", "runner_online": False, "host_online": True, "runner_id": "r1"}

    def back_and_replied() -> dict[str, Any]:
        (work / "more.txt").write_text("more")
        _git(work, "add", "more.txt")
        _git(work, "commit", "-q", "-m", "more")
        return {"status": "idle", "runner_id": back}

    seen: list[Any] = []
    monkeypatch.setattr(codaf_wrapper, "claude_processes", lambda _repo: list(OLD_CLAUDE))
    monkeypatch.setattr(codaf_wrapper, "stop_claude_processes", seen.append)
    rc, run, api, _record = _run_chat(
        tmp_path, monkeypatch, repo,
        lambda bundle, _rec: [{"status": "idle", "runner_id": "r1"}, offline, offline, offline,
                              back_and_replied, lambda: _close(bundle)],
    )
    assert rc == 0
    events = [(m, b["type"] if m == "POST" else None) for m, p, _, b in api.calls
              if m == "PATCH" or p.endswith("/events")]
    assert events == [("POST", "message"), ("PATCH", None), ("POST", "stop_session")]
    assert seen == stopped
    assert json.loads((run / "chat" / "update.json").read_text())["seq"] == 1
    assert json.loads((run / "chat" / "closed.json").read_text()) == {"reason": "closed", "seq": 1}


def test_only_the_recorded_claude_processes_are_stopped() -> None:
    import signal
    import subprocess
    import sys

    def sleeper() -> subprocess.Popen[bytes]:
        return subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])  # noqa: S603

    lost, other = sleeper(), sleeper()
    try:
        start = codaf_wrapper._start_time(lost.pid)
        assert start is not None
        # A recorded pid that is now another process (its start time differs) is never hit
        codaf_wrapper.stop_claude_processes([(lost.pid, start), (other.pid, 1)])
        assert lost.wait(timeout=15) is not None and other.poll() is None
    finally:
        for proc in (lost, other):
            if proc.poll() is None:
                proc.send_signal(signal.SIGKILL)
            proc.wait()


def test_a_patch_omnigent_keeps_refusing_is_given_up(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(codaf_wrapper, "OMNI_RESUME_RETRY_SECONDS", 0.0)
    monkeypatch.setattr(codaf_wrapper, "claude_session_uuid", lambda _repo, _home: TRANSCRIPT_ID)
    calls: list[str] = []

    class Refusing:
        def call(self, method: str, path: str, body: Any = None) -> Any:
            calls.append(method)
            raise codaf_wrapper.OmniError("omni_api_error", status=403)

    live = codaf_wrapper.LiveSession(None, Refusing(), "2191518998662205")  # type: ignore[arg-type]
    resume = codaf_wrapper.SessionResume(live, ["--strict-mcp-config"], tmp_path)
    for _ in range(10):  # every 3 s for a day otherwise
        resume.apply()
    assert calls == ["PATCH"] * codaf_wrapper.OMNI_RESUME_MAX_REFUSALS
