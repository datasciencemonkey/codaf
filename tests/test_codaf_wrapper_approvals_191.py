"""TDD (#191): the wrapper ends an attempt with pending pf-guard denials as ``awaiting_input``.

Spec §9.5 step 2: input_request.json, the session snapshot and wip.bundle, then exit 42. The
real wrapper runs a fake agent (a Python script) in a real git repo.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from codaf.execution import codaf_wrapper

SID = "3f2b8c1e-0a4d-4e6f-9b7a-1c2d3e4f5a6b"


def _git(repo: Path, *args: str) -> str:
    out = subprocess.run(  # noqa: S603
        ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@x", *args],  # noqa: S607
        check=True,
        capture_output=True,
        text=True,
    )
    return out.stdout.strip()


@pytest.fixture
def repo(tmp_path: Path) -> tuple[Path, str]:
    work = tmp_path / "repo"
    work.mkdir()
    _git(work, "init", "-q", "-b", "main")
    (work / "a.txt").write_text("base\n")
    _git(work, "add", "a.txt")
    _git(work, "commit", "-q", "-m", "base")
    base = _git(work, "rev-parse", "HEAD")
    _git(work, "checkout", "-q", "-b", "codaf/7-run_a")
    return work, base


def _agent(tmp_path: Path, home: Path, requests: list[dict[str, object]]) -> str:
    """A fake Claude: prints its init event, writes a session file and the hook's requests,
    commits one change and leaves another uncommitted."""
    session = home / ".claude" / "projects" / "-anything" / f"{SID}.jsonl"
    return f"""
import json, os, pathlib, subprocess
print(json.dumps({{"type": "system", "subtype": "init", "session_id": {SID!r}}}))
s = pathlib.Path({str(session)!r}); s.parent.mkdir(parents=True, exist_ok=True)
s.write_text('{{"type":"user"}}\\n')
folder = pathlib.Path(os.environ["CODAF_RUN_FOLDER"]); folder.mkdir(parents=True, exist_ok=True)
with open(folder / "approval_requests.jsonl", "a") as fh:
    for r in {requests!r}:
        fh.write(json.dumps(r) + "\\n")
g = ["git", "-c", "user.name=a", "-c", "user.email=a@x"]
pathlib.Path("a.txt").write_text("committed\\n")
subprocess.run(g + ["commit", "-qam", "agent work"], check=True)
pathlib.Path("b.txt").write_text("not committed yet\\n")
print(json.dumps({{"type": "result", "result": "Blocked once; did the rest."}}))
"""


def _run(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    repo: tuple[Path, str],
    requests: list[dict[str, object]],
) -> tuple[int, Path]:
    work, base = repo
    home = tmp_path / "home"
    monkeypatch.setattr(codaf_wrapper, "_real_home", lambda: str(home))
    monkeypatch.setenv(codaf_wrapper.ALLOW_UNHARDENED_ENV, "1")
    run = tmp_path / "run"
    monkeypatch.setenv("CODAF_RUN_FOLDER", str(run))
    agent = tmp_path / "agent.py"
    agent.write_text(_agent(tmp_path, home, requests))
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    manifest = {
        "base_sha": base,
        "branch": "codaf/7-run_a",
        "harness": "claude",
        "harness_argv": [sys.executable, str(agent)],
    }
    (bundle / "manifest.json").write_text(json.dumps(manifest))
    rc = codaf_wrapper.run_manifest(bundle / "manifest.json", work_dir=work)
    return rc, run


def test_a_pending_approvable_denial_pauses_with_snapshot_and_wip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, repo: tuple[Path, str]
) -> None:
    denied = {"tool": "Bash", "command": "databricks jobs delete 1", "approvable": True}
    rc, run = _run(tmp_path, monkeypatch, repo, [denied])
    assert rc == codaf_wrapper.ASK_HUMAN_EXIT_CODE
    result = json.loads((run / "result.json").read_text())
    assert result["status"] == "awaiting_input"
    assert result["session_id"] == SID
    assert result["approval_requests"] == 1
    request = json.loads((run / "input_request.json").read_text())
    assert request["kind"] == "approval" and request["session_id"] == SID
    assert (run / "session.jsonl").read_text() == '{"type":"user"}\n'
    assert json.loads((run / "session.json").read_text()) == {
        "harness": "claude",
        "session_id": SID,
        "relative_path": f"-anything/{SID}.jsonl",
    }
    # The uncommitted file is kept as a WIP commit inside the bundle.
    clone = tmp_path / "clone"
    _git(tmp_path, "clone", "-q", str(repo[0]), str(clone))
    _git(clone, "fetch", "-q", str(run / "wip.bundle"), "refs/heads/codaf/7-run_a:refs/heads/wip")
    assert _git(clone, "show", "wip:b.txt") == "not committed yet"


def test_only_unapprovable_denials_let_the_attempt_finish(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, repo: tuple[Path, str]
) -> None:
    never = {"tool": "Bash", "command": "databricks apps list", "approvable": False}
    rc, run = _run(tmp_path, monkeypatch, repo, [never])
    assert rc == 0
    assert json.loads((run / "result.json").read_text())["status"] == "ok"
    assert not (run / "input_request.json").exists()


# --- the next attempt: restore the session, else restart --------------------------------------


def _resume_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, resume: dict[str, object]
) -> str:
    home = tmp_path / "home"
    monkeypatch.setattr(codaf_wrapper, "_real_home", lambda: str(home))
    monkeypatch.setenv(codaf_wrapper.ALLOW_UNHARDENED_ENV, "1")
    monkeypatch.setenv("CODAF_RUN_FOLDER", str(tmp_path / "run"))
    work = tmp_path / "work dir"
    work.mkdir()
    slug = "".join(c if c.isalnum() else "-" for c in str(work.resolve()))
    expected = home / ".claude" / "projects" / slug / f"{SID}.jsonl"
    check = (
        f"import pathlib; print('RESUMED' if pathlib.Path({str(expected)!r}).exists() else 'NO')"
    )
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    manifest = {
        "base_sha": "0" * 40,
        "branch": "b",
        "harness": "claude",
        "harness_argv": [sys.executable, "-c", check],
        "fallback_argv": [sys.executable, "-c", "print('RESTARTED')"],
        "resume": resume,
    }
    (bundle / "manifest.json").write_text(json.dumps(manifest))
    codaf_wrapper.run_manifest(bundle / "manifest.json", work_dir=work)
    return (tmp_path / "run" / "events.jsonl").read_text().strip()


def test_claude_resumes_from_the_restored_session_of_the_new_work_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    snapshot = tmp_path / "session.jsonl"
    snapshot.write_text('{"type":"user"}\n')
    resume = {"harness": "claude", "session_id": SID, "session_file": str(snapshot),
              "relative_path": f"-old-dir/{SID}.jsonl"}
    assert _resume_run(tmp_path, monkeypatch, resume) == "RESUMED"


def test_a_session_that_cannot_be_restored_restarts_with_the_full_instructions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    resume = {"harness": "claude", "session_id": SID,
              "session_file": str(tmp_path / "missing.jsonl"),
              "relative_path": f"-old-dir/{SID}.jsonl"}
    assert _resume_run(tmp_path, monkeypatch, resume) == "RESTARTED"
