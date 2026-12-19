#!/usr/bin/env python3
"""Standalone uploadable foreground wrapper CLI for Databricks Sandboxes (#65).

Uses Python stdlib ONLY so it can be uploaded directly into any ephemeral Databricks Sandbox
and invoked as:
    CODAF_RUN_FOLDER=/Workspace/Users/.../runs/<id> \
      python3 /workspace/codaf/codaf_wrapper.py --manifest /workspace/codaf/manifest.json

PartyFact (#140, spec §7.3): the agents are the **raw binaries** (never the image shims or
``ug``), launched with the verified recipes. Their config comes from files ``prepare_worker``
wrote: ``~/.claude/settings.json`` (gateway env + ``apiKeyHelper``) and ``$HOME/.pfx/config.toml``
for Codex, so the agent keeps the real ``$HOME``. A raw launch refuses to start unless the
root-owned hardening files exist and every installed file still matches its sha256
(``prepare_worker`` ran), so an unhardened Sandbox never runs an agent even if a caller skips
``prepare_worker``. The gate applies to every launch, whatever the argv; only local tests opt
out with ``CODAF_WRAPPER_ALLOW_UNHARDENED=1``, which the Sandbox launcher never sets.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import pwd
import re
import shutil
import signal
import stat
import subprocess
import sys
from pathlib import Path
from typing import Any

ASK_HUMAN_EXIT_CODE = 42
HARDENING_MISSING_EXIT_CODE = 3
ALLOW_UNHARDENED_ENV = "CODAF_WRAPPER_ALLOW_UNHARDENED"  # tests only

# Repeated from codaf.interfaces.worker because this file is uploaded on its own.
CLAUDE_BINARY = "/usr/local/libexec/claude"
CODEX_BINARY = "/usr/local/libexec/codex-package/bin/codex"
CODEX_DEFAULT_MODEL = "system.ai.gpt-5-6-sol"
CODEX_HOME_DIRNAME = ".pfx"  # $HOME/.pfx, never under /tmp
INSTALLED_MANIFEST = "/opt/partyfact/installed.sha256"
HARDENING_FILES = (
    "/opt/partyfact/bootstrap.done",
    INSTALLED_MANIFEST,
    "/etc/claude-code/managed-settings.d/50-partyfact.json",
    "/etc/codex/requirements.toml",
)
_MODEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


def _git_env(work_dir: Path) -> dict[str, str]:
    return {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin:/usr/local/bin"),
        "HOME": str(work_dir),
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_CONFIG_NOSYSTEM": "1",
        # No repo hook runs in the wrapper's own git calls (the WIP commit, the bundles).
        "GIT_CONFIG_COUNT": "1",
        "GIT_CONFIG_KEY_0": "core.hooksPath",
        "GIT_CONFIG_VALUE_0": "/dev/null",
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
        model = manifest.get("model")
        if not isinstance(model, str) or not _MODEL_RE.match(model):
            model = CODEX_DEFAULT_MODEL
        return [
            CODEX_BINARY,
            "exec",
            "--json",
            "--skip-git-repo-check",
            # Without -s, codex exec uses its read-only sandbox and cannot edit or commit
            # (verified live, #140). The Sandbox plus the root-owned hooks are the boundary.
            "-s",
            "danger-full-access",
            "-m",
            model,
            "-c",
            'approval_policy="never"',
            instructions_text,
        ]
    return [
        CLAUDE_BINARY,
        "-p",
        instructions_text,
        "--output-format",
        "stream-json",
        "--verbose",
        "--permission-mode",
        "bypassPermissions",
    ]


def _real_home() -> str:
    try:
        return pwd.getpwuid(os.getuid()).pw_dir
    except KeyError:
        return os.path.expanduser("~")


def agent_env(repo_dir: Path, harness: str, run_folder: Path) -> dict[str, str]:
    """The agent's env: hardened git settings, but the real HOME for the agent's own config."""
    env = _git_env(repo_dir)
    home = _real_home()
    env["HOME"] = home
    for key in ("USER", "LOGNAME", "LANG", "TERM"):
        if os.environ.get(key):
            env[key] = os.environ[key]
    env["CODAF_RUN_FOLDER"] = str(run_folder)
    env["PF_REPO_DIR"] = str(repo_dir)
    if harness == "codex":
        env["CODEX_HOME"] = f"{home}/{CODEX_HOME_DIRNAME}"
    return env


def _root_locked(path: str) -> bool:
    try:
        st = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISREG(st.st_mode) and st.st_uid == 0 and not st.st_mode & 0o022


def installed_files_intact(manifest_path: str) -> bool:
    """Every file in the bootstrap's sha256 manifest is still root-locked with that content."""
    try:
        lines = Path(manifest_path).read_text(encoding="ascii").splitlines()
    except (OSError, UnicodeDecodeError):
        return False
    if not lines:
        return False
    for line in lines:
        digest, sep, path = line.partition("  ")
        if not sep or len(digest) != 64 or not path.startswith("/") or not _root_locked(path):
            return False
        try:
            data = Path(path).read_bytes()
        except OSError:
            return False
        if hashlib.sha256(data).hexdigest() != digest:
            return False
    return True


def hardening_present(paths: tuple[str, ...] | None = None) -> bool:
    """True only if the hardening files are root-locked and the installed files are intact."""
    checked = HARDENING_FILES if paths is None else paths
    if not all(_root_locked(path) for path in checked):
        return False
    return INSTALLED_MANIFEST not in checked or installed_files_intact(INSTALLED_MANIFEST)


SUMMARY_MAX_CHARS = 2000
_SUMMARY_TAIL_BYTES = 256 * 1024


def _message_text(record: dict[str, Any]) -> str | None:
    """The final-message text of one agent event, if it is one (Claude or Codex JSON)."""
    if record.get("type") == "result" and isinstance(record.get("result"), str):
        return record["result"]  # Claude stream-json: the run's final answer
    item = record.get("item")
    if (
        record.get("type") == "item.completed"
        and isinstance(item, dict)
        and item.get("type") == "agent_message"
        and isinstance(item.get("text"), str)
    ):
        return item["text"]  # Codex --json
    return None


def extract_summary(events_path: Path) -> str | None:
    """The agent's last message from the tail of ``events.jsonl`` (#145), capped."""
    try:
        with events_path.open("rb") as fh:
            fh.seek(0, os.SEEK_END)
            fh.seek(max(0, fh.tell() - _SUMMARY_TAIL_BYTES))
            tail = fh.read().decode("utf-8", errors="replace")
    except OSError:
        return None
    for line in reversed(tail.splitlines()):
        try:
            record = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if isinstance(record, dict):
            text = _message_text(record)
            if text and text.strip():
                return text.strip()[:SUMMARY_MAX_CHARS]
    return None


# --- approve-and-resume (#191, spec §9.5) ----------------------------------------------------
APPROVAL_REQUESTS_FILE = "approval_requests.jsonl"
SESSION_SNAPSHOT_FILE = "session.jsonl"
SESSION_META_FILE = "session.json"
SESSION_MAX_BYTES = 16 * 1024 * 1024
_REQUESTS_MAX_BYTES = 2 * 1024 * 1024
_SESSION_ID_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)
APPROVAL_QUESTION = (
    "PartyFact's guard blocked {n} call(s) in this attempt. Approve or reject each one in the "
    "Attention Queue; the run then continues in a new attempt."
)
WIP_COMMIT_MESSAGE = "PartyFact: work in progress before the owner's decision"


def pending_approval_requests(run_folder: Path) -> int:
    """How many pf-guard denials of this attempt the owner could approve.

    The file is agent-writable: this only decides whether the attempt pauses. Approval itself
    happens in the app, which recomputes everything from the command text.
    """
    try:
        fd = os.open(run_folder / APPROVAL_REQUESTS_FILE, os.O_RDONLY | os.O_NOFOLLOW)
    except OSError:
        return 0
    with os.fdopen(fd, "rb") as fh:
        raw = fh.read(_REQUESTS_MAX_BYTES)
    count = 0
    for line in raw.decode("utf-8", errors="replace").splitlines():
        try:
            record = json.loads(line)
        except (ValueError, RecursionError):
            continue
        # The same shape the app keeps (codaf.execution.approvals): a plain tool name and text
        # Postgres can store. Anything else is dropped there, so it must not pause here.
        tool, command = (record.get("tool"), record.get("command")) if isinstance(
            record, dict
        ) else (None, None)
        if (
            isinstance(tool, str)
            and _TOOL_NAME_RE.match(tool)
            and isinstance(command, str)
            and command.strip()
            and "\x00" not in command
            and _encodable(command)
            and record.get("approvable") is not False
        ):
            count += 1
    return count


_TOOL_NAME_RE = re.compile(r"^[A-Za-z0-9_.:\-]{1,64}$")


def _encodable(text: str) -> bool:
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def session_id_from_events(events_path: Path, harness: str) -> str | None:
    """The agent's session id from its own JSON events (Claude ``session_id``, Codex
    ``thread.started`` ``thread_id``), or None."""
    try:
        with events_path.open("rb") as fh:
            head = fh.read(_SUMMARY_TAIL_BYTES).decode("utf-8", errors="replace")
    except OSError:
        return None
    for line in head.splitlines():
        try:
            record = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if not isinstance(record, dict):
            continue
        value = (
            record.get("thread_id")
            if harness == "codex" and record.get("type") == "thread.started"
            else record.get("session_id") if harness != "codex" else None
        )
        if isinstance(value, str) and _SESSION_ID_RE.match(value):
            return value
    return None


def _session_root(home: str, harness: str) -> Path:
    if harness == "codex":
        return Path(home) / CODEX_HOME_DIRNAME / "sessions"
    return Path(home) / ".claude" / "projects"


def snapshot_session(run_folder: Path, harness: str, session_id: str, home: str) -> bool:
    """Copy the agent's session file into the run folder (``session.jsonl`` + ``session.json``)."""
    root = _session_root(home, harness)
    pattern = (
        f"*/*/*/rollout-*{session_id}.jsonl" if harness == "codex" else f"*/{session_id}.jsonl"
    )
    for path in sorted(root.glob(pattern)):
        try:
            st = os.lstat(path)
        except OSError:
            continue
        if not stat.S_ISREG(st.st_mode) or st.st_size > SESSION_MAX_BYTES:
            continue
        (run_folder / SESSION_SNAPSHOT_FILE).write_bytes(path.read_bytes())
        meta = {
            "harness": harness,
            "session_id": session_id,
            "relative_path": path.relative_to(root).as_posix(),
        }
        (run_folder / SESSION_META_FILE).write_text(json.dumps(meta), encoding="utf-8")
        return True
    return False


_CLAUDE_REL_RE = re.compile(r"^[A-Za-z0-9-]{1,255}/[0-9a-fA-F-]{36}\.jsonl$")
_CODEX_REL_RE = re.compile(r"^[0-9]{4}/[0-9]{2}/[0-9]{2}/rollout-[A-Za-z0-9T:._-]{1,200}\.jsonl$")


def claude_project_dir(cwd: Path) -> str:
    """Claude Code's per-project session directory name: the real cwd, every character that
    is not a letter or digit replaced by ``-``."""
    return re.sub(r"[^A-Za-z0-9]", "-", os.path.realpath(cwd))


def _place(dest: Path, data: bytes) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as fh:
        fh.write(data)


def restore_session(resume: dict[str, Any], repo_dir: Path, harness: str, home: str) -> bool:
    """Put the previous attempt's session file where the agent's ``resume`` looks (§9.5).

    Claude keys sessions by project directory (the cwd), which differs per run, so the file is
    placed under the new cwd's directory. Codex keys them by date path under
    ``$CODEX_HOME/sessions``. Any problem returns False and the attempt restarts instead.
    """
    sid = resume.get("session_id")
    rel = resume.get("relative_path")
    src = resume.get("session_file")
    if resume.get("harness") != harness or not isinstance(sid, str) or not isinstance(rel, str):
        return False
    if not _SESSION_ID_RE.match(sid) or sid not in rel or not isinstance(src, str):
        return False
    try:
        st = os.lstat(src)
        if not stat.S_ISREG(st.st_mode) or st.st_size > SESSION_MAX_BYTES:
            return False
        data = Path(src).read_bytes()
        root = _session_root(home, harness)
        if harness == "codex":
            if not _CODEX_REL_RE.match(rel):
                return False
            _place(root / rel, data)
        else:
            if not _CLAUDE_REL_RE.match(rel):
                return False
            _place(root / claude_project_dir(repo_dir) / f"{sid}.jsonl", data)
    except OSError:
        return False
    return True


def _commit_wip(repo_dir: Path) -> None:
    """Keep uncommitted work: one WIP commit, so wip.bundle carries it to the next attempt."""
    git_bin = shutil.which("git") or "/usr/bin/git"
    env = _git_env(repo_dir)
    status = subprocess.run(  # noqa: S603
        [git_bin, "status", "--porcelain"], cwd=repo_dir, env=env, capture_output=True,
        text=True, check=False,
    )
    if status.returncode != 0 or not status.stdout.strip():
        return
    subprocess.run([git_bin, "add", "-A"], cwd=repo_dir, env=env, capture_output=True,  # noqa: S603
                   check=False)
    subprocess.run(  # noqa: S603
        [git_bin, "commit", "-q", "--no-verify", "-m", WIP_COMMIT_MESSAGE],
        cwd=repo_dir, env=env, capture_output=True, check=False,
    )


def _write_result(run_folder: Path, payload: dict[str, Any]) -> None:
    tmp = run_folder / "result.json.tmp"
    tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    tmp.replace(run_folder / "result.json")


def run_manifest(manifest_path: Path, *, work_dir: Path | None = None) -> int:
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    bundle_dir = manifest_path.parent
    instr_file = bundle_dir / str(manifest.get("instructions_file") or "instructions.md")
    instructions = instr_file.read_text(encoding="utf-8") if instr_file.exists() else ""

    run_folder = Path(os.environ.get("CODAF_RUN_FOLDER") or str(bundle_dir / "run_out"))
    run_folder.mkdir(parents=True, exist_ok=True)
    events_path = run_folder / "events.jsonl"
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
    resume = manifest.get("resume")
    if isinstance(resume, dict) and not restore_session(
        resume, repo_dir, str(manifest.get("harness") or "claude"), _real_home()
    ):
        # #191: no session to resume, so restart with the full instructions (they carry the
        # prior attempt's summary and the owner's decisions) on top of wip.bundle.
        fallback = manifest.get("fallback_argv")
        if isinstance(fallback, list) and fallback:
            manifest["harness_argv"] = fallback
    argv = build_harness_argv(manifest, instructions)
    raw_launch = argv[0] in {CLAUDE_BINARY, CODEX_BINARY} or os.path.basename(argv[0]) in {
        "claude",
        "codex",
    }
    # Every launch is gated: a harness_argv could wrap an agent in sh -c, env or python. Only
    # local tests opt out, through an env var the Sandbox launcher never sets.
    if os.environ.get(ALLOW_UNHARDENED_ENV) != "1" and not hardening_present():
        _write_result(
            run_folder,
            {
                "exit_code": HARDENING_MISSING_EXIT_CODE,
                "timed_out": False,
                "status": "failed",
                "failure_reason": "hardening_failed",
            },
        )
        return HARDENING_MISSING_EXIT_CODE

    if raw_launch:
        env = agent_env(repo_dir, str(manifest.get("harness") or "claude"), run_folder)
    else:
        env = _git_env(repo_dir)
        env["CODAF_RUN_FOLDER"] = str(run_folder)
    proc = subprocess.Popen(  # noqa: S603
        argv,
        cwd=str(repo_dir),
        env=env,
        # Streaming exec keeps stdin open as a FIFO; codex exec would wait on it forever.
        stdin=subprocess.DEVNULL,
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
    harness = str(manifest.get("harness") or "claude")
    # §9.5 step 2: pending approvable denials end the attempt as awaiting_input (exit 42).
    pending = 0 if timed_out else pending_approval_requests(run_folder)
    if exit_code == ASK_HUMAN_EXIT_CODE or pending:
        session_id = session_id_from_events(events_path, harness)
        req_file = run_folder / "input_request.json"
        req_data: dict[str, Any] = {}
        if pending:
            req_data = {
                "kind": "approval",
                "question": APPROVAL_QUESTION.format(n=pending),
                "session_id": session_id,
            }
            req_file.write_text(json.dumps(req_data), encoding="utf-8")
        elif req_file.exists():
            try:
                req_data = json.loads(req_file.read_text(encoding="utf-8"))
            except Exception:  # noqa: S110
                req_data = {}
            session_id = session_id or req_data.get("session_id")
        if isinstance(session_id, str) and _SESSION_ID_RE.match(session_id):
            snapshot_session(run_folder, harness, session_id, _real_home())
        _commit_wip(repo_dir)
        _create_bundle(repo_dir, base_sha, branch, run_folder / "wip.bundle")
        payload["status"] = "awaiting_input"
        payload["session_id"] = session_id
        payload["question"] = str(req_data.get("question") or "")
        if pending:
            payload["approval_requests"] = pending
            payload["agent_exit_code"] = exit_code
            payload["exit_code"] = exit_code = ASK_HUMAN_EXIT_CODE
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

    summary = extract_summary(events_path)
    if summary:
        payload["summary"] = summary
    _write_result(run_folder, payload)
    return exit_code


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="CoDAF Sandbox foreground wrapper")
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--work-dir", default=None, type=Path)
    args = parser.parse_args(argv)
    return run_manifest(args.manifest, work_dir=args.work_dir)


if __name__ == "__main__":
    sys.exit(main())
