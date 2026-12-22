"""TDD (#315): inside a shared Sandbox, each run is its own worker and ends alone.

The wrapper gives each run's host its own Omnigent data dir and its own name (the #311 spike: a
second host under one home exits, and a reused name takes the first host's row), and the run's
id in env that Omnigent passes on to the session (pf-guard reads it). Ending a run kills only
the processes that carry its marks (``reusable.run_end_argv``), run here for real against local
processes.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from codaf.execution import codaf_wrapper, reusable
from test_codaf_wrapper_omni_217 import FakeOmnigent, _claude, _run


def test_each_runs_host_has_its_own_data_dir_and_passes_the_run_on_to_its_session(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, repo: tuple[Path, str]
) -> None:
    work, _base = repo
    home = tmp_path / "home"
    rc, run, _api, record = _run(
        tmp_path, monkeypatch, repo, lambda rec: FakeOmnigent(rec, _claude(work, home))
    )
    assert rc == 0
    env = json.loads(record.read_text())["env"]
    data_dir = home / ".omnigent" / "pf-runs" / run.name
    assert env["OMNIGENT_DATA_DIR"] == str(data_dir) and data_dir.is_dir()
    assert data_dir.stat().st_mode & 0o777 == 0o700
    assert env["PF_RUN_ID"] == run.name
    # Omnigent hands a runner only allowlisted env, plus the names listed here (its source)
    passed = set(env["OMNIGENT_RUNNER_ENV_PASSTHROUGH"].split(","))
    assert passed == {"PF_RUN_ID", "CODAF_RUN_FOLDER", "PF_REPO_DIR"}
    assert (tmp_path / "tmp").stat().st_mode & 0o777 == 0o700  # the run's own tmp
    assert codaf_wrapper.agent_env(work, "claude", run)["PF_RUN_ID"] == run.name  # headless


@pytest.fixture
def repo(tmp_path: Path) -> tuple[Path, str]:
    from test_codaf_wrapper_omni_217 import _git

    work = tmp_path / "repo"
    work.mkdir()
    _git(work, "init", "-q", "-b", "main")
    (work / "a.txt").write_text("base\n")
    _git(work, "add", "a.txt")
    _git(work, "commit", "-q", "-m", "base")
    base = _git(work, "rev-parse", "HEAD")
    _git(work, "checkout", "-q", "-b", "codaf/7-run_o")
    return work, base


def _sleeper(env: dict[str, str] | None = None, cwd: Path | None = None) -> subprocess.Popen[bytes]:
    return subprocess.Popen(  # noqa: S603
        [sys.executable, "-c", "import time; time.sleep(60)"],
        env={"PATH": os.environ.get("PATH", ""), **(env or {})}, cwd=cwd,
        start_new_session=True,
    )


def test_ending_a_run_kills_only_the_processes_marked_as_that_runs(tmp_path: Path) -> None:
    """Its run id or host id in env, or a cwd in its work dir; never another run's."""
    run_id, other = f"run_{os.getpid()}a", f"run_{os.getpid()}b"
    host_id = "0" * 31 + "1"
    root = tmp_path / ".partyfact"
    (root / run_id / "repo").mkdir(parents=True)
    (root / other / "repo").mkdir(parents=True)
    mine = [
        _sleeper({"PF_RUN_ID": run_id}),
        _sleeper({"OMNIGENT_HOST_ID": host_id}),
        _sleeper(cwd=root / run_id / "repo"),
    ]
    theirs = [_sleeper({"PF_RUN_ID": other}), _sleeper(cwd=root / other / "repo"),
              _sleeper({"PF_RUN_ID": run_id + "x"})]
    try:
        argv = reusable.run_end_argv(run_id, host_id, work_root=str(root))
        out = subprocess.run(argv, capture_output=True, text=True, timeout=30, check=False)  # noqa: S603
        assert out.stdout.strip().endswith("PF_OK"), out.stderr
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and any(p.poll() is None for p in mine):
            time.sleep(0.05)
        assert all(p.poll() is not None for p in mine)
        assert all(p.poll() is None for p in theirs)
        # A work dir an agent replaced with a link to another run's is not followed
        (root / f"{run_id}c").symlink_to(root / other)
        subprocess.run(reusable.run_end_argv(f"{run_id}c", None, work_root=str(root)),  # noqa: S603
                       capture_output=True, timeout=30, check=True)
        time.sleep(0.3)
        assert all(p.poll() is None for p in theirs)
    finally:
        for p in mine + theirs:
            if p.poll() is None:
                os.killpg(p.pid, signal.SIGKILL)
            p.wait()


def test_the_launcher_and_everything_it_starts_work_in_the_runs_work_dir(tmp_path: Path) -> None:
    """So the end of the run finds its launcher, clone and wrapper by their cwd."""
    from codaf.execution.sandbox import LAUNCH_SCRIPT
    from test_sandbox_dispatcher_139 import _git

    origin = tmp_path / "origin"
    origin.mkdir()
    _git(origin, "init", "-q", "-b", "main")
    (origin / "a.txt").write_text("1", encoding="utf-8")
    _git(origin, "add", ".")
    _git(origin, "commit", "-q", "-m", "init")
    work = tmp_path / ".partyfact" / "run_x"
    work.mkdir(parents=True)
    (work / "launch.sh").write_bytes(LAUNCH_SCRIPT)
    (work / "wrapper.py").write_text(
        "import os\nopen(os.path.join(os.environ['CODAF_RUN_FOLDER'], 'cwd'), 'w')"
        ".write(os.getcwd())\n", encoding="utf-8",
    )
    run_folder = tmp_path / "run"
    subprocess.run(  # noqa: S603
        ["/bin/sh", str(work / "launch.sh"), str(origin), _git(origin, "rev-parse", "HEAD"),
         "codaf/7-run_x", str(run_folder), str(work / "repo"), str(work / "m.json"),
         str(work / "wrapper.py")],
        cwd=tmp_path, check=True, capture_output=True,
        env={"PATH": f"{Path(sys.executable).parent}:/usr/bin:/bin", "HOME": str(tmp_path)},
    )
    assert (run_folder / "cwd").read_text() == str(work)
