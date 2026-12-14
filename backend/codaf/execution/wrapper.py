"""Foreground harness wrapper: tees events.jsonl, writes result.bundle, writes result.json LAST."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import os
import shutil
import signal
import subprocess
from pathlib import Path
from typing import Any

ASK_HUMAN_EXIT_CODE = 42


def _git_change_summary(work_dir: Path, base_sha: str, branch: str) -> tuple[int, list[str]]:
    """Collect commit count and changed file paths (capped at 100 entries) for report.json."""
    git_bin = shutil.which("git") or "/usr/bin/git"
    env = {
        "PATH": "/usr/bin:/bin:/usr/local/bin",
        "HOME": str(work_dir),
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_CONFIG_NOSYSTEM": "1",
    }
    rev_count = subprocess.run(  # noqa: S603
        [git_bin, "rev-list", "--count", f"{base_sha}..{branch}"],
        cwd=work_dir,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    commits = int((rev_count.stdout or "0").strip() or "0") if rev_count.returncode == 0 else 0
    diff_res = subprocess.run(  # noqa: S603
        [git_bin, "diff", "--name-only", f"{base_sha}..{branch}"],
        cwd=work_dir,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    files = (
        [line.strip() for line in diff_res.stdout.splitlines() if line.strip()][:100]
        if diff_res.returncode == 0
        else []
    )
    return commits, files


def _extract_event_telemetry(events_path: Path) -> tuple[str, list[str], dict[str, int]]:
    """Extract summary text, commands run, and token counts from events.jsonl (bounded)."""
    summary_text = ""
    commands: list[str] = []
    tokens = {"input_tokens": 0, "output_tokens": 0}
    if not events_path.exists():
        return summary_text, commands, tokens
    try:
        raw = events_path.read_bytes()[:524_288]
    except OSError:
        return summary_text, commands, tokens
    for raw_line in raw.split(b"\n"):
        line = raw_line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line.decode("utf-8", errors="replace"))
        except json.JSONDecodeError:
            continue
        if not isinstance(obj, dict):
            continue
        ev_type = str(obj.get("type") or "")
        if ev_type in {"summary", "result", "assistant"}:
            txt = str(obj.get("text") or obj.get("result") or "").strip()
            if txt:
                summary_text = txt[:600]
        cmd = obj.get("command")
        if isinstance(cmd, str) and cmd.strip() and len(commands) < 20:
            commands.append(cmd.strip()[:200])
        usage = obj.get("usage")
        if isinstance(usage, dict):
            tokens["input_tokens"] += int(usage.get("input_tokens") or 0)
            tokens["output_tokens"] += int(usage.get("output_tokens") or 0)
    return summary_text, commands, tokens


def _write_bounded_report(
    run_folder: Path,
    *,
    status: str,
    exit_code: int,
    timed_out: bool,
    commit_count: int,
    changed_files: list[str],
    summary: str = "",
    commands: list[str] | None = None,
    tokens: dict[str, int] | None = None,
) -> None:
    """Write bounded (<= 16 KiB) untrusted report.json BEFORE result.json LAST (#71)."""
    report: dict[str, Any] = {
        "status": status,
        "exit_code": exit_code,
        "timed_out": timed_out,
        "commit_count": commit_count,
        "changed_files": changed_files[:100],
        "commands": list(commands or [])[:20],
        "tokens": dict(tokens or {"input_tokens": 0, "output_tokens": 0}),
        "summary": summary[:1000],
    }
    encoded = json.dumps(report, indent=2, ensure_ascii=True).encode("utf-8")
    if len(encoded) > 15_000:
        report["changed_files"] = changed_files[:25]
        report["commands"] = list(commands or [])[:10]
        report["summary"] = summary[:400]
        encoded = json.dumps(report, indent=2, ensure_ascii=True).encode("utf-8")
    tmp_report = run_folder / "report.json.tmp"
    tmp_report.write_bytes(encoded)
    tmp_report.replace(run_folder / "report.json")


def _git_bundle_create(work_dir: Path, base_sha: str, branch: str, out_bundle: Path) -> bool:
    git_bin = shutil.which("git") or "/usr/bin/git"
    env = {
        "PATH": "/usr/bin:/bin:/usr/local/bin",
        "HOME": str(work_dir),
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_CONFIG_NOSYSTEM": "1",
    }
    rev_count = subprocess.run(  # noqa: S603
        [git_bin, "rev-list", "--count", f"{base_sha}..{branch}"],
        cwd=work_dir,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    if rev_count.returncode != 0 or int((rev_count.stdout or "0").strip() or "0") == 0:
        return False
    res = subprocess.run(  # noqa: S603
        [git_bin, "bundle", "create", str(out_bundle), f"{base_sha}..{branch}"],
        cwd=work_dir,
        env=env,
        capture_output=True,
        check=False,
    )
    return res.returncode == 0


async def run_foreground_wrapper(
    *,
    work_dir: Path,
    run_folder: Path,
    base_sha: str,
    branch: str,
    harness_argv: list[str],
    wall_clock_limit_seconds: int = 14400,
    extra_env: dict[str, str] | None = None,
) -> int:
    """Run harness in foreground, tee events.jsonl, produce bundle, and write result.json LAST."""
    run_folder.mkdir(parents=True, exist_ok=True)
    events_path = run_folder / "events.jsonl"
    result_path = run_folder / "result.json"
    bundle_path = run_folder / "result.bundle"

    proc_env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin:/usr/local/bin"),
        "HOME": str(work_dir),
        "CODAF_RUN_FOLDER": str(run_folder),
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_AUTHOR_NAME": "CoDAF Agent",
        "GIT_AUTHOR_EMAIL": "agent@codaf.local",
        "GIT_COMMITTER_NAME": "CoDAF Agent",
        "GIT_COMMITTER_EMAIL": "agent@codaf.local",
    }
    if extra_env:
        proc_env.update(extra_env)

    proc = await asyncio.create_subprocess_exec(
        *harness_argv,
        cwd=str(work_dir),
        env=proc_env,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
        start_new_session=True,
    )

    timed_out = False
    with events_path.open("wb") as ev_fh:

        async def _pump() -> None:
            assert proc.stdout is not None
            while True:
                # Chunked reads avoid asyncio StreamReader's 64 KiB readline() ValueError
                # on large stream-json tool outputs.
                chunk = await proc.stdout.read(65536)
                if not chunk:
                    break
                ev_fh.write(chunk)
                ev_fh.flush()

        try:
            await asyncio.wait_for(_pump(), timeout=wall_clock_limit_seconds)
            exit_code = await asyncio.wait_for(proc.wait(), timeout=30.0)
        except TimeoutError:
            timed_out = True
            # Kill the entire process group (harness + any grandchildren holding stdout)
            with contextlib.suppress(ProcessLookupError, PermissionError, OSError):
                os.killpg(proc.pid, signal.SIGKILL)
            with contextlib.suppress(ProcessLookupError):
                proc.kill()
            await proc.wait()
            exit_code = 124

    result_payload: dict[str, Any] = {
        "exit_code": exit_code,
        "timed_out": timed_out,
    }

    if exit_code == ASK_HUMAN_EXIT_CODE:
        req_file = run_folder / "input_request.json"
        req_data: dict[str, Any] = {}
        if req_file.exists():
            try:
                req_data = json.loads(req_file.read_text(encoding="utf-8"))
            except Exception:  # noqa: S110
                req_data = {}
        _git_bundle_create(work_dir, base_sha, branch, run_folder / "wip.bundle")
        result_payload["status"] = "awaiting_input"
        result_payload["session_id"] = req_data.get("session_id")
        result_payload["question"] = str(req_data.get("question") or "")
    elif exit_code == 0:
        has_bundle = _git_bundle_create(work_dir, base_sha, branch, bundle_path)
        if has_bundle and bundle_path.exists():
            raw = bundle_path.read_bytes()
            sha = hashlib.sha256(raw).hexdigest()
            result_payload["status"] = "ok"
            result_payload["bundle_sha256"] = sha
            result_payload["bundle_bytes"] = len(raw)
            with events_path.open("a", encoding="utf-8") as ev_fh:
                ev_fh.write(json.dumps({"type": "codaf_bundle_hash", "bundle_sha256": sha}) + "\n")
        else:
            result_payload["status"] = "no_commits"
    else:
        result_payload["status"] = "failed"

    # Write bounded untrusted report.json BEFORE result.json LAST (#71)
    commit_count, changed_files = _git_change_summary(work_dir, base_sha, branch)
    ev_summary, ev_commands, ev_tokens = _extract_event_telemetry(events_path)
    _write_bounded_report(
        run_folder,
        status=str(result_payload.get("status") or "failed"),
        exit_code=exit_code,
        timed_out=timed_out,
        commit_count=commit_count,
        changed_files=changed_files,
        summary=str(result_payload.get("question") or ev_summary),
        commands=ev_commands,
        tokens=ev_tokens,
    )

    # Write result.json LAST via atomic rename as the primary completion signal
    tmp_result = run_folder / "result.json.tmp"
    tmp_result.write_text(json.dumps(result_payload, indent=2), encoding="utf-8")
    tmp_result.replace(result_path)
    return exit_code
