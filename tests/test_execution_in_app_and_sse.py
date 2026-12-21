"""TDD tests for the foreground harness wrapper."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path


def _git(cwd: Path, *args: str) -> str:
    git_bin = shutil.which("git") or "/usr/bin/git"
    res = subprocess.run(  # noqa: S603
        [git_bin, *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
        env={
            "PATH": "/usr/bin:/bin:/usr/local/bin",
            "HOME": str(cwd),
            "GIT_CONFIG_GLOBAL": "/dev/null",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_AUTHOR_NAME": "Test Dev",
            "GIT_AUTHOR_EMAIL": "dev@example.com",
            "GIT_COMMITTER_NAME": "Test Dev",
            "GIT_COMMITTER_EMAIL": "dev@example.com",
        },
    )
    return res.stdout.strip()


def _setup_origin(tmp_path: Path) -> tuple[Path, str]:
    bare = tmp_path / "origin.git"
    bare.mkdir()
    _git(bare, "init", "--bare", "-b", "main")
    work = tmp_path / "seed"
    _git(tmp_path, "clone", str(bare), str(work))
    (work / "src").mkdir()
    (work / "src" / "main.py").write_text("VALUE = 1\n")
    _git(work, "add", ".")
    _git(work, "commit", "-m", "init")
    _git(work, "push", "-u", "origin", "main")
    base_sha = _git(work, "rev-parse", "HEAD")
    return bare, base_sha


async def test_wrapper_handles_large_256kib_line_and_kills_process_group_on_timeout(
    tmp_path: Path,
) -> None:
    import asyncio
    import os

    from codaf.execution.wrapper import run_foreground_wrapper

    bare, base_sha = _setup_origin(tmp_path)
    work = tmp_path / "work"
    _git(tmp_path, "clone", str(bare), str(work))
    _git(work, "checkout", "-b", "codaf/large-line", base_sha)

    # 1. Line > 64 KiB (256 KiB single JSON line) must NOT crash asyncio StreamReader
    big_script = tmp_path / "emit_big.py"
    big_script.write_text(
        'import json; print(json.dumps({"blob": "X" * 262144}), flush=True)\n',
        encoding="utf-8",
    )
    run_dir_1 = tmp_path / "run_big"
    rc1 = await run_foreground_wrapper(
        work_dir=work,
        run_folder=run_dir_1,
        base_sha=base_sha,
        branch="codaf/large-line",
        harness_argv=[sys.executable, str(big_script)],
        wall_clock_limit_seconds=10,
    )
    assert rc1 == 0
    events_bytes = (run_dir_1 / "events.jsonl").read_bytes()
    parsed = json.loads(events_bytes.decode("utf-8").strip())
    assert len(parsed["blob"]) == 262144
    res1 = json.loads((run_dir_1 / "result.json").read_text(encoding="utf-8"))
    assert res1["exit_code"] == 0 and res1["timed_out"] is False

    # 2. Timeout kills entire process group (including grandchild holding stdout open)
    pid_file = tmp_path / "grandchild.pid"
    hang_script = tmp_path / "spawn_grandchild.py"
    hang_script.write_text(
        "import pathlib, subprocess, time\n"
        'p = subprocess.Popen(["sleep", "60"])\n'
        f'pathlib.Path({str(pid_file)!r}).write_text(str(p.pid), encoding="utf-8")\n'
        "time.sleep(60)\n",
        encoding="utf-8",
    )
    run_dir_2 = tmp_path / "run_timeout"
    rc2 = await run_foreground_wrapper(
        work_dir=work,
        run_folder=run_dir_2,
        base_sha=base_sha,
        branch="codaf/large-line",
        harness_argv=[sys.executable, str(hang_script)],
        wall_clock_limit_seconds=1,
    )
    assert rc2 == 124
    res2 = json.loads((run_dir_2 / "result.json").read_text(encoding="utf-8"))
    assert res2["timed_out"] is True
    assert pid_file.exists()
    grandchild_pid = int(pid_file.read_text(encoding="utf-8").strip())

    def _is_running(pid: int) -> bool:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        stat_path = Path(f"/proc/{pid}/stat")
        if stat_path.exists():
            # Format: "<pid> (<comm>) <state> ..." — 'Z' means dead zombie awaiting init reap
            text = stat_path.read_text(encoding="utf-8")
            state = text.rsplit(")", 1)[-1].strip().split()[0]
            return state != "Z"
        return True

    for _ in range(20):
        if not _is_running(grandchild_pid):
            break
        await asyncio.sleep(0.05)
    assert not _is_running(grandchild_pid)
