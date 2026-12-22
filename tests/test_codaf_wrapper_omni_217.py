"""TDD (#217, PR1b): ``codaf_wrapper.py --omni`` runs the agent as an Omnigent session.

The real wrapper runs against a stub ``omnigent`` binary (it records how it was started, plays
the app by handing over the session the app opened (#253), then waits to be killed) and an
in-process fake of the workspace Omnigent API behind the wrapper's ``_urlopen``. The fake's
"agent" does its work in a real git repo when the task message arrives.
"""

from __future__ import annotations

import http.client
import json
import os
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import pytest

from codaf.execution import codaf_wrapper

WS = "https://ws-217.cloud.databricks.com"
WSID = "7474645105283837"
HOST_ID = "739f620d91a7465e848cd09ac11996c2"
SESSION = "2191518998662205"
TRANSCRIPT_ID = "3f2b8c1e-0a4d-4e6f-9b7a-1c2d3e4f5a6b"


def _git(repo: Path, *args: str) -> str:
    out = subprocess.run(  # noqa: S603
        ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@x", *args],  # noqa: S607
        check=True, capture_output=True, text=True,
    )
    return out.stdout.strip()


class _Response:
    def __init__(self, status: int, body: Any) -> None:
        self.status = status
        self._raw = b"" if body is None else json.dumps(body).encode()

    def read(self, _n: int = -1) -> bytes:
        return self._raw

    def __enter__(self) -> _Response:
        return self

    def __exit__(self, *_exc: object) -> None:
        return None


class FakeOmnigent:
    """The workspace Omnigent API as the wrapper sees it: only the app's session (the wrapper
    never creates one, #253). ``agent(text)`` is the session's claude: it runs when the task
    message arrives. Then each session read takes the next entry of ``after_message`` (snapshot
    fields, or an exception to raise; the last one repeats)."""

    def __init__(self, host_record: Path, agent: Callable[[str], None], *,
                 after_message: list[Any] | None = None) -> None:
        self.host_record = host_record
        self.agent = agent
        self.after_message = after_message or [{"status": "running"}, {"status": "idle"}]
        self.calls: list[tuple[str, str, dict[str, str], Any]] = []
        self.script: list[Any] = []
        self.patches: list[Any] = []  # PATCH /v1/sessions/<id> bodies (#332)

    def __call__(self, request: Any, timeout: float) -> _Response:
        assert timeout > 0
        body = json.loads(request.data) if request.data else None
        url = urlsplit(request.full_url)
        assert url.geturl().startswith(f"{WS}/api/2.0/omnigent/v1/")
        path = url.path.removeprefix("/api/2.0/omnigent")
        headers = {k.lower(): v for k, v in request.header_items()}
        method = request.get_method()
        self.calls.append((method, path, headers, body))
        if (method, path) == ("GET", f"/v1/sessions/{SESSION}"):
            snapshot: Any = {"status": "idle"}
            if self.script:
                snapshot = self.script.pop(0) if len(self.script) > 1 else self.script[0]
            if isinstance(snapshot, Exception):
                raise snapshot
            return _Response(200, {
                "id": SESSION, "host_id": HOST_ID, "runner_online": True,
                "items": [{"type": "resource", "data": {"resource_id": "terminal_claude_main"}}],
                **snapshot,
            })
        if (method, path) == ("PATCH", f"/v1/sessions/{SESSION}"):
            self.patches.append(body)
            return _Response(200, {"id": SESSION, **body})
        if (method, path) == ("POST", f"/v1/sessions/{SESSION}/events"):
            if body["type"] == "message":
                self.agent(body["data"]["content"][0]["text"])
                self.script = list(self.after_message)
            return _Response(202, {"queued": True})
        raise AssertionError(f"unexpected Omnigent call {method} {path}")

    def calls_of(self, event_type: str) -> list[Any]:
        return [b for m, p, _, b in self.calls if p.endswith("/events") and b["type"] == event_type]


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


APP_HANDOFF = {"host_id": HOST_ID, "session_id": SESSION}


def _stub_omnigent(tmp_path: Path, handoff: dict[str, str] | None) -> tuple[Path, Path]:
    """A fake ``omnigent``: records argv, env and pid; then, as the app does once the host is
    online, drops ``handoff`` into its cwd (the bundle dir); then waits to be killed."""
    record = tmp_path / "host-record.json"
    stub = tmp_path / "bin" / "omnigent"
    stub.parent.mkdir()
    name = codaf_wrapper.OMNI_SESSION_HANDOFF_FILE
    stub.write_text(
        f"#!{sys.executable}\n"
        "import json, os, sys, time\n"
        f"open({str(record)!r} + '.tmp', 'w').write(json.dumps("
        "{'argv': sys.argv[1:], 'env': dict(os.environ), 'pid': os.getpid()}))\n"
        f"os.replace({str(record)!r} + '.tmp', {str(record)!r})\n"
        f"handoff = {json.dumps(handoff)!r}\n"
        "if handoff != 'null':\n"
        f"    open({name!r} + '.tmp', 'w').write(handoff)\n"
        f"    os.replace({name!r} + '.tmp', {name!r})\n"
        "time.sleep(300)\n",
        encoding="utf-8",
    )
    stub.chmod(0o755)
    return stub, record


API_ERROR = {"type": "assistant", "isApiErrorMessage": True, "message": {
    "role": "assistant", "model": "<synthetic>",
    "content": [{"type": "text", "text": "API Error: 401 token expired"}]}}


def _claude(repo: Path, home: Path, *, approval: dict[str, object] | None = None,
            run_folder: Path | None = None, last: dict[str, Any] | None = None,
            ) -> Callable[[str], None]:
    """The session's claude: commits a change and leaves its transcript where claude does."""
    def agent(text: str) -> None:
        assert "Do the ticket." in text
        (repo / "hello.txt").write_text("hi")
        _git(repo, "add", "hello.txt")
        _git(repo, "commit", "-q", "-m", "hello")
        if approval is not None and run_folder is not None:
            run_folder.mkdir(parents=True, exist_ok=True)
            (run_folder / "approval_requests.jsonl").write_text(json.dumps(approval) + "\n")
            (repo / "wip.txt").write_text("not committed yet")
        project = home / ".claude" / "projects" / codaf_wrapper.claude_project_dir(repo)
        project.mkdir(parents=True)
        (project / f"{TRANSCRIPT_ID}.jsonl").write_text(
            json.dumps({"type": "user", "message": {"role": "user", "content": text}}) + "\n"
            + json.dumps({"type": "assistant", "message": {"role": "assistant", "content": [
                {"type": "text", "text": "Wrote hello.txt. done"}]}}) + "\n"
            + (json.dumps(last) + "\n" if last else "")
        )
    return agent


def _run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, repo: tuple[Path, str],
    fake: Callable[[Path], FakeOmnigent], *, wall_clock: int = 600, hardened: bool = True,
    instructions: str = "Do the ticket.", handoff: dict[str, str] | None = APP_HANDOFF,
    stale_handoff: dict[str, str] | None = None,
) -> tuple[int, Path, FakeOmnigent, Path]:
    work, base = repo
    home = tmp_path / "home"
    stub, record = _stub_omnigent(tmp_path, handoff)
    api = fake(record)
    monkeypatch.setattr(codaf_wrapper, "_real_home", lambda: str(home))
    monkeypatch.setattr(codaf_wrapper, "OMNIGENT_BINARY", str(stub))
    monkeypatch.setattr(codaf_wrapper, "OMNI_POLL_SECONDS", 0.05)
    monkeypatch.setattr(codaf_wrapper, "_urlopen", api)
    monkeypatch.setattr(codaf_wrapper, "_sandbox_token", lambda: "sandbox-tok")
    # Never scan this machine's processes from a test (a real claude may be running here);
    # the live check covers the session's claude being stopped.
    monkeypatch.setattr(codaf_wrapper, "session_claude_pids", lambda _repo: [])
    if hardened:
        monkeypatch.setenv(codaf_wrapper.ALLOW_UNHARDENED_ENV, "1")
    else:
        monkeypatch.delenv(codaf_wrapper.ALLOW_UNHARDENED_ENV, raising=False)
    run = tmp_path / "run"
    monkeypatch.setenv("CODAF_RUN_FOLDER", str(run))
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    (bundle / "instructions.md").write_text(instructions)
    if stale_handoff is not None:  # in the bundle dir before the wrapper starts
        (bundle / codaf_wrapper.OMNI_SESSION_HANDOFF_FILE).write_text(json.dumps(stale_handoff))
    manifest = {
        "base_sha": base,
        "branch": "codaf/7-run_o",
        "harness": "claude",
        "instructions_file": "instructions.md",
        "wall_clock_limit_seconds": wall_clock,
        "omni": {"workspace_host": WS, "workspace_id": WSID, "host_id": HOST_ID,
                 "host_name": "sbx-run-o-1a2b"},
    }
    (bundle / "manifest.json").write_text(json.dumps(manifest))
    rc = codaf_wrapper.run_manifest(bundle / "manifest.json", work_dir=work, omni=True)
    return rc, run, api, record


def _host_gone(record: Path) -> bool:
    """The wrapper killed the host and reaped it (a zombie would still answer ``kill -0``)."""
    try:
        os.kill(json.loads(record.read_text())["pid"], 0)
    except ProcessLookupError:
        return True
    return False


def test_an_omni_run_hosts_the_apps_session_that_does_the_task_and_ends_with_result_json(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, repo: tuple[Path, str]
) -> None:
    work, base = repo
    home = tmp_path / "home"
    rc, run, api, record = _run(
        tmp_path, monkeypatch, repo, lambda rec: FakeOmnigent(rec, _claude(work, home))
    )
    assert rc == 0

    # The host: the image's omnigent on the Sandbox's own credential, our PATH and claude pin.
    host = json.loads(record.read_text())
    assert host["argv"] == ["host", "--server", f"{WS}/api/2.0/omnigent?o={WSID}",
                            "--non-interactive", "--no-open"]
    env = host["env"]
    assert env["PATH"] == "/opt/partyfact/bin:/usr/local/bin:/usr/bin:/bin"
    assert env["OMNIGENT_CLAUDE_PATH"] == "/opt/partyfact/bin/claude"
    assert (env["OMNIGENT_HOST_ID"], env["OMNIGENT_HOST_NAME"]) == (HOST_ID, "sbx-run-o-1a2b")
    assert codaf_wrapper.ALLOW_UNHARDENED_ENV not in env
    assert "sandbox-tok" not in env.values()  # the host reads its own credential
    assert _host_gone(record)

    # Every call routes to the host's replica on the Sandbox's own token.
    # Every call (FakeOmnigent serves only the app's session) routes to the host's replica on
    # the Sandbox's own token.
    for _m, _p, headers, _b in api.calls:
        assert headers["x-databricks-org-id"] == WSID
        assert headers["x-databricks-omnigent-slice-key"] == HOST_ID
        assert headers["authorization"] == "Bearer sandbox-tok"
    assert len(api.calls_of("message")) == 1  # the task, after the runner was ready
    assert len(api.calls_of("stop_session")) == 1
    assert not (run / "omni.json").exists()  # no session id travels back to the app

    # Then the usual end: the bundle, the summary from claude's transcript, result.json last.
    result = json.loads((run / "result.json").read_text())
    assert result["status"] == "ok" and result["worker_mode"] == "omni"
    assert result["bundle_sha256"] and (run / "result.bundle").exists()
    assert result["summary"] == "Wrote hello.txt. done"
    assert (run / "events.jsonl").read_text().count("\n") == 2


def test_an_unhardened_sandbox_never_starts_a_host(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, repo: tuple[Path, str]
) -> None:
    rc, run, api, record = _run(
        tmp_path, monkeypatch, repo, lambda rec: FakeOmnigent(rec, lambda _t: None),
        hardened=False,
    )
    assert rc == codaf_wrapper.HARDENING_MISSING_EXIT_CODE
    assert json.loads((run / "result.json").read_text())["failure_reason"] == "hardening_failed"
    assert not record.exists() and api.calls == []


def test_the_session_is_stopped_at_the_wall_clock_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, repo: tuple[Path, str]
) -> None:
    work, _ = repo
    rc, run, api, record = _run(
        tmp_path, monkeypatch, repo,
        lambda rec: FakeOmnigent(rec, _claude(work, tmp_path / "home"),
                                 after_message=[{"status": "running"}]),
        wall_clock=1,
    )
    assert rc == 124
    result = json.loads((run / "result.json").read_text())
    assert result["timed_out"] is True and result["status"] == "failed"
    assert len(api.calls_of("stop_session")) == 1
    assert _host_gone(record)


@pytest.mark.parametrize(
    ("handoff", "reason"),
    [
        # The app never hands a session over; one left from before the host started is not it
        (None, "omni_session_missing"),
        # Only a session on this attempt's own host
        ({"host_id": "0" * 32, "session_id": SESSION}, "omni_session_invalid"),
    ],
)
def test_the_wrapper_waits_only_on_the_session_the_app_handed_over(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, repo: tuple[Path, str],
    handoff: dict[str, str] | None, reason: str,
) -> None:
    if handoff is None:  # a handoff that arrives is refused at once, whatever the timeout
        monkeypatch.setattr(codaf_wrapper, "OMNI_SESSION_HANDOFF_TIMEOUT_SECONDS", 0.3)
    rc, run, api, _record = _run(
        tmp_path, monkeypatch, repo, lambda rec: FakeOmnigent(rec, lambda _t: None),
        handoff=handoff, stale_handoff=APP_HANDOFF,
    )
    assert rc != 0
    result = json.loads((run / "result.json").read_text())
    assert (result["status"], result["failure_reason"]) == ("failed", reason)
    assert api.calls == []  # no task, no stop: there is no session of ours to talk to


def test_a_denied_call_lets_the_turn_go_idle_and_the_run_await_the_owner(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, repo: tuple[Path, str]
) -> None:
    work, _ = repo
    denied = {"tool": "Bash", "command": "databricks jobs delete 1", "approvable": True}
    agent = _claude(work, tmp_path / "home", approval=denied, run_folder=tmp_path / "run")
    rc, run, _api, _record = _run(
        tmp_path, monkeypatch, repo, lambda rec: FakeOmnigent(rec, agent)
    )
    assert rc == codaf_wrapper.ASK_HUMAN_EXIT_CODE
    result = json.loads((run / "result.json").read_text())
    assert result["status"] == "awaiting_input" and result["approval_requests"] == 1
    # The next attempt is a new Sandbox, host and session: nothing to resume, wip.bundle only.
    assert result["session_id"] is None and not (run / "session.jsonl").exists()
    assert (run / "wip.bundle").exists()


def test_report_json_sums_up_the_attempt_before_result_json(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, repo: tuple[Path, str]
) -> None:
    work, _ = repo
    _run(tmp_path, monkeypatch, repo,
         lambda rec: FakeOmnigent(rec, _claude(work, tmp_path / "home")))
    report = json.loads((tmp_path / "run" / "report.json").read_text())
    assert report == {
        "status": "ok", "exit_code": 0, "timed_out": False, "worker_mode": "omni",
        "commit_count": 1, "changed_files": ["hello.txt"], "summary": "Wrote hello.txt. done",
    }


@pytest.mark.parametrize(
    ("after_message", "reason"),
    [
        # claude parked on a terminal dialog: still "running", with blocked_on
        ([{"status": "running", "blocked_on": "dialog open"}], "omni_turn_blocked"),
        # an "idle" from a runner that went away mid-turn is no success
        ([{"status": "running"}, {"status": "idle", "runner_online": False}], "omni_runner_lost"),
        # any other end of a started turn (stopped from the owner's UI, for one)
        ([{"status": "running"}, {"status": "stopped"}], "omni_turn_failed"),
        # an HTTP read that breaks mid-turn, again and again
        ([{"status": "running"}, http.client.IncompleteRead(b"")], "omni_api_error"),
    ],
)
def test_a_turn_that_does_not_end_idle_still_ends_with_result_json(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, repo: tuple[Path, str],
    after_message: list[Any], reason: str,
) -> None:
    monkeypatch.setattr(codaf_wrapper, "OMNI_BLOCKED_TIMEOUT_SECONDS", 0.3)
    work, _ = repo
    rc, run, api, record = _run(
        tmp_path, monkeypatch, repo,
        lambda rec: FakeOmnigent(rec, _claude(work, tmp_path / "home"),
                                 after_message=after_message),
    )
    assert rc == 1
    result = json.loads((run / "result.json").read_text())
    assert (result["status"], result["failure_reason"]) == ("failed", reason)
    assert len(api.calls_of("stop_session")) == 1 and _host_gone(record)


def test_a_long_task_is_handed_over_as_a_file_not_pasted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, repo: tuple[Path, str]
) -> None:
    # Omnigent caps pasted messages (8,000 characters without long_session_messages)
    seen: list[str] = []
    long_task = "Do the ticket. " + "x" * codaf_wrapper.OMNI_INLINE_TASK_MAX_CHARS
    _run(tmp_path, monkeypatch, repo, lambda rec: FakeOmnigent(rec, seen.append),
         instructions=long_task)
    [message] = seen
    task_file = tmp_path / "bundle" / "instructions.md"
    assert str(task_file) in message and len(message) < 1000


def test_a_turn_that_ends_on_an_api_error_fails_instead_of_publishing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, repo: tuple[Path, str]
) -> None:
    # The interactive claude prints the error and goes idle; claude -p would have exited 1
    work, _ = repo
    rc, run, _api, _record = _run(
        tmp_path, monkeypatch, repo,
        lambda rec: FakeOmnigent(rec, _claude(work, tmp_path / "home", last=API_ERROR)),
    )
    assert rc == 1
    result = json.loads((run / "result.json").read_text())
    assert (result["status"], result["failure_reason"]) == ("failed", "omni_turn_error")
    assert not (run / "result.bundle").exists()


def test_the_task_message_never_starts_with_a_tui_prefix() -> None:
    # Compiled instructions start with "# CoDAF Run"; '#', '/' and '!' mean something at the
    # start of claude's interactive input
    for text in ("# CoDAF Run r1", "/clear", "!rm -rf x"):
        message = codaf_wrapper.omni_task_message(text, Path("/w/instructions.md"))
        assert message[0].isalpha() and text in message


def test_the_session_claude_sweep_matches_binary_and_repo_only(tmp_path: Path) -> None:
    proc, repo, other = tmp_path / "proc", tmp_path / "repo", tmp_path / "elsewhere"
    repo.mkdir()
    other.mkdir()
    for pid, exe, cwd in (("11", codaf_wrapper.CLAUDE_BINARY, repo),
                          ("12", codaf_wrapper.CLAUDE_BINARY, other),  # another claude
                          ("13", sys.executable, repo)):
        (proc / pid).mkdir(parents=True)
        (proc / pid / "exe").symlink_to(exe)
        (proc / pid / "cwd").symlink_to(cwd)
    (proc / "self").mkdir()
    assert codaf_wrapper.session_claude_pids(repo, proc_root=str(proc)) == [11]


def test_the_sandbox_token_comes_from_the_default_profile_and_is_cached(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = tmp_path / "calls"
    cli = tmp_path / "databricks"
    cli.write_text(
        f"#!/bin/sh\necho \"$*\" >> {calls}\n"
        "echo '{\"details\": {\"configuration\": {\"token\": {\"value\": \"tok-1\"}}}}'\n",
        encoding="utf-8",
    )
    cli.chmod(0o755)
    monkeypatch.setattr(codaf_wrapper, "DATABRICKS_CLI", str(cli))
    monkeypatch.setattr(codaf_wrapper, "_token_cache", {})
    assert codaf_wrapper._sandbox_token() == "tok-1"
    assert codaf_wrapper._sandbox_token() == "tok-1"
    assert calls.read_text().splitlines() == [
        "auth describe --profile DEFAULT --sensitive --output json"
    ]
