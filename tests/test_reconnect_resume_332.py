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
    (home / ".omnigent" / "config.yaml").write_text(
        "host:\n  name: box\nrunner:\n  idle_timeout_s: 3600\n  threadpool_max_workers: 4\n"
        "# kept\nother: 1\n"
    )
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
