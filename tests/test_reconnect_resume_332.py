"""TDD (#332): an open chat's worker stays online while idle and reconnects to the same
conversation.

The #217/#313 rigs (a stub ``omnigent`` host and an in-process fake of the workspace Omnigent
API). Each run's host gets its own Omnigent config with the runner's idle watchdog off; after
the first reply the wrapper stores ``--resume <claude session id>`` in the session's launch
args (read only from the run's own transcripts); a runner that goes away is relaunched.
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
    # A link anywhere else (an agent's, to a credential file) is never copied
    secret = tmp_path / "databrickscfg"
    secret.write_text("[DEFAULT]\ntoken = x\n")
    (home / ".omnigent" / "config.yaml").unlink()
    (home / ".omnigent" / "config.yaml").symlink_to(secret)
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


def test_a_runner_that_goes_away_leaves_the_chat_open_for_the_next_message(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, repo: tuple[Path, str]
) -> None:
    work, _ = repo
    # A crash, a forced restart or the owner's Stop in Omni (the snapshot cannot tell them
    # apart): nothing relaunches it but the owner's next message, which resumes the chat
    offline = {"status": "idle", "runner_online": False, "host_online": True}
    runner_left = [True, False]  # first its runner is still exiting, then it is gone

    def back_and_replied() -> dict[str, Any]:  # the owner's message relaunched it
        (work / "more.txt").write_text("more")
        _git(work, "add", "more.txt")
        _git(work, "commit", "-q", "-m", "more")
        return {"status": "idle"}

    swept: list[bool] = []

    def on_start(api: Any) -> None:
        monkeypatch.setattr(codaf_wrapper, "omni_runner_alive",
                            lambda _host_id, _host_pid: runner_left.pop(0) if runner_left else True)
        monkeypatch.setattr(codaf_wrapper, "stop_session_claude",
                            lambda _repo: swept.append(bool(api.calls_of("stop_session"))))

    rc, run, api, _record = _run_chat(
        tmp_path, monkeypatch, repo,
        lambda bundle, _rec: [offline, offline, offline, back_and_replied, lambda: _close(bundle)],
        on_start=on_start,
    )
    assert rc == 0
    events = [(m, b["type"] if m == "POST" else None) for m, p, _, b in api.calls
              if m == "PATCH" or p.endswith("/events")]
    assert events == [("POST", "message"), ("PATCH", None), ("POST", "stop_session")]
    # The lost runner's claude (alive in its old tmux pane, live) is stopped once its runner is
    # gone, so two claudes never write one conversation; then the close stops the new one
    assert swept == [False, True]
    assert json.loads((run / "chat" / "update.json").read_text())["seq"] == 1
    assert json.loads((run / "chat" / "closed.json").read_text()) == {"reason": "closed", "seq": 1}


def test_a_runner_is_alive_while_a_process_other_than_its_host_carries_the_host_id(
    tmp_path: Path,
) -> None:
    host_id = "a" * 32
    proc = tmp_path / "proc"
    for pid, env in (("10", f"OMNIGENT_HOST_ID={host_id}"),  # the host itself
                     ("11", f"OMNIGENT_HOST_ID={'b' * 32}"),  # another run's runner
                     ("12", f"X=OMNIGENT_HOST_ID={host_id}")):  # not the variable
        (proc / pid).mkdir(parents=True)
        (proc / pid / "environ").write_bytes(f"PATH=/bin\0{env}\0".encode())
    assert codaf_wrapper.omni_runner_alive(host_id, 10, proc_root=str(proc)) is False
    (proc / "13").mkdir()
    (proc / "13" / "environ").write_bytes(f"OMNIGENT_HOST_ID={host_id}\0".encode())  # its runner
    assert codaf_wrapper.omni_runner_alive(host_id, 10, proc_root=str(proc)) is True
