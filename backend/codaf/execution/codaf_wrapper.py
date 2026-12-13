#!/usr/bin/env python3
"""Standalone uploadable foreground wrapper CLI for Databricks Sandboxes (#65).

Uses Python stdlib ONLY so it can be uploaded directly into any ephemeral Databricks Sandbox
and invoked as:
    CODAF_RUN_FOLDER=/Workspace/Users/.../runs/<id> \
      python3 /workspace/codaf/codaf_wrapper.py --manifest /workspace/codaf/manifest.json
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import signal
import subprocess
import sys
from pathlib import Path
from typing import Any

ASK_HUMAN_EXIT_CODE = 42


def _git_env(work_dir: Path) -> dict[str, str]:
    return {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin:/usr/local/bin"),
        "HOME": str(work_dir),
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_AUTHOR_NAME": "CoDAF Agent",
        "GIT_AUTHOR_EMAIL": "agent@codaf.local",
        "GIT_COMMITTER_NAME": "CoDAF Agent",
        "GIT_COMMITTER_EMAIL": "agent@codaf.local",
    }


def _create_bundle(work_dir: Path, base_sha: str, branch: str, out_bundle: Path) -> bool:
    git_bin = shutil.which("git") or "/usr/bin/git"
    env = _git_env(work_dir)
    rev = subprocess.run(  # noqa: S603
        [git_bin, "rev-list", "--count", f"{base_sha}..{branch}"],
        cwd=work_dir,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    if rev.returncode != 0 or int((rev.stdout or "0").strip() or "0") == 0:
        return False
    res = subprocess.run(  # noqa: S603
        [git_bin, "bundle", "create", str(out_bundle), f"{base_sha}..{branch}"],
        cwd=work_dir,
        env=env,
        capture_output=True,
        check=False,
    )
    return res.returncode == 0


def build_harness_argv(manifest: dict[str, Any], instructions_text: str) -> list[str]:
    """Construct concrete CLI invocation passing the compiled instructions prompt."""
    override = manifest.get("harness_argv")
    if isinstance(override, list) and override:
        return [str(x) for x in override]
    if manifest.get("harness") == "codex":
        return ["codex", "exec", "--json", instructions_text]
    return ["claude", "-p", instructions_text, "--output-format", "stream-json"]


def run_manifest(manifest_path: Path, *, work_dir: Path | None = None) -> int:
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    bundle_dir = manifest_path.parent
    instr_file = bundle_dir / str(manifest.get("instructions_file") or "instructions.md")
    instructions = instr_file.read_text(encoding="utf-8") if instr_file.exists() else ""

    run_folder = Path(os.environ.get("CODAF_RUN_FOLDER") or str(bundle_dir / "run_out"))
    run_folder.mkdir(parents=True, exist_ok=True)
    events_path = run_folder / "events.jsonl"
    result_path = run_folder / "result.json"
    bundle_path = run_folder / "result.bundle"

    repo_dir = work_dir or (bundle_dir / "repo")
    repo_bundle = bundle_dir / "repo.bundle"
    if not repo_dir.exists() and repo_bundle.exists():
        git_bin = shutil.which("git") or "/usr/bin/git"
        subprocess.run(  # noqa: S603
            [git_bin, "clone", str(repo_bundle), str(repo_dir)],
            check=True,
            capture_output=True,
        )
    repo_dir.mkdir(parents=True, exist_ok=True)

    base_sha = str(manifest["base_sha"])
    branch = str(manifest["branch"])
    wall_clock = int(manifest.get("wall_clock_limit_seconds") or 14400)
    argv = build_harness_argv(manifest, instructions)

    env = _git_env(repo_dir)
    env["CODAF_RUN_FOLDER"] = str(run_folder)
    proc = subprocess.Popen(  # noqa: S603
        argv,
        cwd=str(repo_dir),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        start_new_session=True,
    )

    timed_out = False
    assert proc.stdout is not None
    with events_path.open("wb") as ev_fh:
        try:
            while True:
                chunk = proc.stdout.read(65536)
                if not chunk:
                    break
                ev_fh.write(chunk)
                ev_fh.flush()
            exit_code = proc.wait(timeout=wall_clock)
        except subprocess.TimeoutExpired:
            timed_out = True
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                proc.kill()
            proc.wait()
            exit_code = 124

    payload: dict[str, Any] = {"exit_code": exit_code, "timed_out": timed_out}
    if exit_code == ASK_HUMAN_EXIT_CODE:
        req_file = run_folder / "input_request.json"
        req_data: dict[str, Any] = {}
        if req_file.exists():
            try:
                req_data = json.loads(req_file.read_text(encoding="utf-8"))
            except Exception:  # noqa: S110
                req_data = {}
        _create_bundle(repo_dir, base_sha, branch, run_folder / "wip.bundle")
        payload["status"] = "awaiting_input"
        payload["session_id"] = req_data.get("session_id")
        payload["question"] = str(req_data.get("question") or "")
    elif exit_code == 0:
        if _create_bundle(repo_dir, base_sha, branch, bundle_path) and bundle_path.exists():
            raw = bundle_path.read_bytes()
            sha = hashlib.sha256(raw).hexdigest()
            payload["status"] = "ok"
            payload["bundle_sha256"] = sha
            payload["bundle_bytes"] = len(raw)
        else:
            payload["status"] = "no_commits"
    else:
        payload["status"] = "failed"

    tmp = run_folder / "result.json.tmp"
    tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    tmp.replace(result_path)
    return exit_code


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="CoDAF Sandbox foreground wrapper")
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--work-dir", default=None, type=Path)
    args = parser.parse_args(argv)
    return run_manifest(args.manifest, work_dir=args.work_dir)


if __name__ == "__main__":
    sys.exit(main())
