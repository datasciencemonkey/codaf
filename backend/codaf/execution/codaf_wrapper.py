#!/usr/bin/env python3
"""Standalone uploadable foreground wrapper CLI for Databricks Sandboxes (#65).

Uses Python stdlib ONLY so it can be uploaded directly into any ephemeral Databricks Sandbox
and invoked as:
    CODAF_RUN_FOLDER=/Workspace/Users/.../runs/<id> \
      python3 /workspace/codaf/codaf_wrapper.py --manifest /workspace/codaf/manifest.json

PartyFact (#140, spec §7.3): the agents are the **raw binaries** (never the image shims or
``ug``), launched with the verified recipes. Their config comes from files ``prepare_worker``
wrote: for Claude the managed drop-in (gateway env + ``apiKeyHelper``; every claude launch passes
``--setting-sources=``, so no user, project or local settings load, #239) and the skills plugin;
for Codex ``$HOME/.pfx/config.toml``. The agent keeps the real ``$HOME``. A raw launch refuses
to start unless the root-owned hardening files exist and every installed file still matches its
sha256 (``prepare_worker`` ran), so an unhardened Sandbox never runs an agent even if a caller
skips ``prepare_worker``. The gate applies to every launch, whatever the argv; only local tests opt
out with ``CODAF_WRAPPER_ALLOW_UNHARDENED=1``, which the Sandbox launcher never sets.

``--omni`` (#217) runs the agent as an Omnigent session instead of ``claude -p``: the same gate,
then ``omnigent host`` on the Sandbox's own credential. The app opens the session on that host
with the owner's credential and hands its id over (#253): the wrapper never creates or looks up a
session. It posts the task as that session's first message, waits for the turn to go idle, and
runs the same bundle, awaiting-input and ``result.json`` code (``result.json`` stays the
completion signal).

**Open chat (#313).** A manifest with a ``chat`` block keeps the host and session after the first
idle, when that task ended cleanly (``ok`` or ``no_commits``): ``result.json`` is written as
before (with ``"chat": "open"``) for the first publish, then ``chat_loop`` watches the same
session. Each later busy → idle commits uncommitted work as the WIP commit, and when the branch
moved, writes one update to the run folder's ``chat/``: its full ``base..branch`` bundle, then
``update.json`` last (the newest update; the app pushes it through the same bundle check). It
ends when the app asks (``close.json`` in the bundle dir; mid-reply, that reply is stopped and
bundles nothing), when the host or session goes away, or at its own time limit (a runner that
goes away leaves it open, #332); then it stops the session, the host and this run's claude, and
writes ``chat/closed.json``. The worker writes ``summary.json`` (``done``, ``you``) with each
update; it travels with that update as untrusted text.

**Online while idle, the same conversation on reconnect (#332).** Each run's host reads its own
Omnigent config (``<work>/omni-config``: the runner's idle watchdog off). After the first reply
the session's launch args gain ``--resume <claude session id>`` (``SessionResume``), so a
relaunched runner continues the same conversation. A runner that goes away leaves the chat
open; the owner's next message relaunches it.

**Shared Sandbox (#315).** Several runs can share one Sandbox, each its own worker. Each run's
host gets its own Omnigent data dir (``~/.omnigent/pf-runs/<run>``: a second host under one data
dir exits, verified in #311) and the app's unique host name, and every run carries ``PF_RUN_ID``
(the run folder's name), which Omnigent passes on to the session's claude and its hooks
(``OMNIGENT_RUNNER_ENV_PASSTHROUGH``; its runner env is otherwise an allowlist). pf-guard reads
it to keep the run to its own repo, run folder and tmp (``<work>/tmp``, made here).
"""

from __future__ import annotations

import argparse
import hashlib
import http.client
import json
import os
import pwd
import re
import shutil
import signal
import stat
import subprocess
import sys
import time
import urllib.error
import urllib.request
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
CLAUDE_SKILLS_PLUGIN_DIR = "/home/sandbox-agent/.pf-skills-plugin"  # #239
INSTALLED_MANIFEST = "/opt/partyfact/installed.sha256"
HARDENING_FILES = (
    "/opt/partyfact/bootstrap.done",
    INSTALLED_MANIFEST,
    "/etc/claude-code/managed-settings.d/50-partyfact.json",
    "/etc/codex/requirements.toml",
)
_MODEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
# Every claude launch, headless (#239) or omni (#217): `--setting-sources=` loads no user,
# project or local settings, so a cloned repo's .claude/settings*.json cannot add permissions,
# env or MCP approvals, and under `--setting-sources user` a user hook can rewrite a call
# pf-guard approved (live, #199). The managed drop-in carries the gateway env and apiKeyHelper.
# `--strict-mcp-config` ignores a repo's .mcp.json.
CLAUDE_ISOLATION_ARGS = ("--setting-sources=", "--strict-mcp-config")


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
        *CLAUDE_ISOLATION_ARGS,
        "--plugin-dir",
        CLAUDE_SKILLS_PLUGIN_DIR,  # the worker skills, which --setting-sources= does not load
        "--permission-mode",
        "bypassPermissions",
    ]


def _real_home() -> str:
    try:
        return pwd.getpwuid(os.getuid()).pw_dir
    except KeyError:
        return os.path.expanduser("~")


RUN_ID_ENV = "PF_RUN_ID"  # pf-guard's (#315): which run a hook works for, in a shared Sandbox
RUN_TMP_DIRNAME = "tmp"  # <work>/tmp: the run's own tmp, where pf-guard lets it write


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
    env[RUN_ID_ENV] = run_folder.name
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
    message = record.get("message")
    if record.get("type") == "assistant" and isinstance(message, dict):
        # A Claude session transcript (an --omni run's events.jsonl): its last assistant text
        texts = [
            block["text"]
            for block in message.get("content") or []
            if isinstance(block, dict) and block.get("type") == "text"
            and isinstance(block.get("text"), str)
        ]
        if texts:
            return "\n".join(texts)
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
    "PartyFact's guard blocked {n} call(s) in this attempt. Approve or reject each one in "
    "Needs you; the run then continues in a new attempt."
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


# --- Omnigent session (#217) ------------------------------------------------------------------
# Repeated from codaf.interfaces.worker and codaf.execution.omni: this file is uploaded alone.
OMNIGENT_BINARY = "/usr/local/bin/omnigent"
OMNI_CLAUDE_LAUNCHER = "/opt/partyfact/bin/claude"  # root-owned; checks the hardening first
OMNI_HOST_PATH = "/opt/partyfact/bin:/usr/local/bin:/usr/bin:/bin"  # every entry root-owned
DATABRICKS_CLI = "/usr/local/bin/databricks"
OMNI_HOST_LOG = "omni-host.log"
# The app's handoff of the session it opened (codaf.execution.omni.SESSION_HANDOFF_FILE), in the
# bundle dir. Read once, before the task is posted, so no agent turn has run yet.
OMNI_SESSION_HANDOFF_FILE = "omni-session.json"
OMNI_SESSION_HANDOFF_MAX_BYTES = 4096
# Omnigent caps a pasted message (8,000 characters without the host's long_session_messages
# capability); a longer task is handed over as the instructions file the app uploaded.
OMNI_INLINE_TASK_MAX_CHARS = 7000
OMNI_TASK_FOOTER = (
    "\n\n(This run is an Omnigent session: where these instructions say to exit with code 42, "
    "write the file and end your turn instead.)"
)
OMNI_SUMMARY_FOOTER = (
    "\n\nEach time you finish a reply that changed files, write {path} as JSON: "
    '{{"done": "<one line: what you did>", "you": "<what the owner must do before merging, or '
    'null>"}}. PartyFact shows it with that update to the pull request.'
)
OMNI_POLL_SECONDS = 3.0
# The host is online 5-10 s after it starts (#199); the app then opens the session and uploads
# the handoff. The app keeps no clock of its own, so this also ends an attempt whose host never
# comes up (or whose app went away).
OMNI_SESSION_HANDOFF_TIMEOUT_SECONDS = 300.0
OMNI_RUNNER_READY_TIMEOUT_SECONDS = 180.0
OMNI_TURN_START_TIMEOUT_SECONDS = 180.0
OMNI_BLOCKED_TIMEOUT_SECONDS = 300.0  # parked on a terminal prompt this long ends the turn
OMNI_STOP_WAIT_SECONDS = 10.0
OMNI_HTTP_TIMEOUT_SECONDS = 30.0
OMNI_MAX_POLL_ERRORS = 10  # consecutive API errors a long wait tolerates
_TOKEN_TTL_SECONDS = 300.0  # the Sandbox token is valid 1 h and rotates every 30 min (#199)
EVENTS_COPY_MAX_BYTES = 2 * 1024 * 1024  # the app's events.jsonl cap
_HOST_ID_RE = re.compile(r"^[0-9a-f]{32}$")
_WORKSPACE_ID_RE = re.compile(r"^[0-9]{1,20}$")
_WORKSPACE_HOST_RE = re.compile(r"^https://[A-Za-z0-9.-]{1,253}$")
_HOST_NAME_RE = re.compile(r"^[a-z][a-z0-9-]{0,62}$")
_OMNI_SESSION_ID_RE = re.compile(r"^[0-9]{1,32}$")
_BUSY = frozenset({"launching", "running", "waiting"})
# --- Open chat (#313) ---
CHAT_DIR = "chat"  # in the run folder
CHAT_UPDATE_FILE = "update.json"  # the newest update, written after its bundle
CHAT_STATUS_FILE = "status.json"  # {"busy", "seq"}: whether the worker is mid-reply
CHAT_CLOSED_FILE = "closed.json"  # {"reason", "seq"}: why the chat ended, written last
CHAT_CLOSE_REQUEST_FILE = "close.json"  # the app's, in the bundle dir: end the chat now
CHAT_MAX_SECONDS = 24 * 3600  # the Sandbox's own per-start cap ends it first
CHAT_MAX_POLL_ERRORS = 100  # consecutive failed reads (about 5 min) end an open chat
CHAT_END_STRIKES = 2  # consecutive reads that say the session ended before the chat does
CHAT_KEEP_BUNDLES = 2  # the newest updates' bundles; the app reads only the newest
WORKER_SUMMARY_FILE = "summary.json"  # the worker's, in the run folder, per update
WORKER_SUMMARY_MAX_BYTES = 8192
WORKER_SUMMARY_MAX_CHARS = 1000
_urlopen = urllib.request.urlopen  # tests swap in a fake Omnigent


class OmniError(RuntimeError):
    """An Omnigent step failed; ``reason`` is the stable ``failure_reason``. Never a token."""

    def __init__(self, reason: str, detail: str = "", *, status: int | None = None) -> None:
        self.reason = reason
        self.status = status
        super().__init__(f"{reason}: {detail}" if detail else reason)


def omni_settings(raw: Any) -> dict[str, str]:
    """The manifest's ``omni`` block (app-written), validated; nothing reaches a shell."""
    cfg = raw if isinstance(raw, dict) else {}
    values = {k: cfg.get(k) for k in ("workspace_host", "workspace_id", "host_id", "host_name")}
    checks = (
        (values["workspace_host"], _WORKSPACE_HOST_RE),
        (values["workspace_id"], _WORKSPACE_ID_RE),
        (values["host_id"], _HOST_ID_RE),
        (values["host_name"], _HOST_NAME_RE),
    )
    if not all(isinstance(v, str) and pattern.fullmatch(v) for v, pattern in checks):
        raise OmniError("omni_config_invalid")
    return {k: str(v) for k, v in values.items()}


def omnigent_api_base(cfg: dict[str, str]) -> str:
    """What the host connects to: ``https://<ws>/api/2.0/omnigent?o=<workspace id>`` (#199)."""
    return f"{cfg['workspace_host']}/api/2.0/omnigent?o={cfg['workspace_id']}"


_token_cache: dict[str, Any] = {}


def _sandbox_token() -> str:
    """The Sandbox's own DEFAULT-profile token, as the host uses it. Never printed or written."""
    now = time.monotonic()
    if _token_cache and now - float(_token_cache["at"]) < _TOKEN_TTL_SECONDS:
        return str(_token_cache["token"])
    argv = [DATABRICKS_CLI, "auth", "describe", "--profile", "DEFAULT", "--sensitive",
            "--output", "json"]
    try:
        out = subprocess.run(argv, capture_output=True, timeout=30, check=True).stdout  # noqa: S603
        token = json.loads(out)["details"]["configuration"]["token"]["value"]
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
        raise OmniError("omni_token_unavailable") from None
    if not isinstance(token, str) or not token:
        raise OmniError("omni_token_unavailable")
    _token_cache.update(at=now, token=token)
    return token


class OmniApi:
    """The workspace Omnigent REST API on the Sandbox's own credential. Every call carries the
    org id and the host's slice key: the server is host-sharded (400 ``wrong_replica``, #199)."""

    def __init__(self, cfg: dict[str, str]) -> None:
        self.cfg = cfg
        self.root = f"{cfg['workspace_host']}/api/2.0/omnigent"

    def call(self, method: str, path: str, body: Any = None) -> Any:
        data = None if body is None else json.dumps(body).encode("utf-8")
        request = urllib.request.Request(self.root + path, data=data, method=method)  # noqa: S310
        request.add_header("Authorization", f"Bearer {_sandbox_token()}")
        request.add_header("X-Databricks-Org-Id", self.cfg["workspace_id"])
        request.add_header("X-Databricks-Omnigent-Slice-Key", self.cfg["host_id"])
        request.add_header("Content-Type", "application/json")
        try:
            with _urlopen(request, timeout=OMNI_HTTP_TIMEOUT_SECONDS) as response:
                raw = response.read(4 * 1024 * 1024)
            return json.loads(raw) if raw else None
        except urllib.error.HTTPError as exc:
            raise OmniError("omni_api_error", f"{method} {path}: HTTP {exc.code}",
                            status=exc.code) from None
        # URLError, timeouts and resets (OSError), a broken read (http.client.HTTPException),
        # bad or hostile JSON (ValueError, RecursionError): one failed call, never a crash
        except (OSError, ValueError, RecursionError, http.client.HTTPException) as exc:
            raise OmniError("omni_api_error", f"{method} {path}: {type(exc).__name__}") from None

    def get(self, path: str) -> dict[str, Any]:
        out = self.call("GET", path)
        return out if isinstance(out, dict) else {}


def message_event(text: str) -> dict[str, Any]:
    """The task as the session's first user message. On claude-native, ``initial_items`` only
    seed the session and never start a turn (live, #199)."""
    return {"type": "message", "data": {"role": "user", "content": [
        {"type": "input_text", "text": text}]}}


# Omnigent gives a runner only allowlisted env (host/connect.py ``_build_runner_env``), plus the
# names listed here; the session's claude, and so its hooks, inherit the runner's (#315).
OMNI_RUNNER_PASSTHROUGH = ("PF_RUN_ID", "CODAF_RUN_FOLDER", "PF_REPO_DIR")


def omni_data_dir(run_id: str) -> Path:
    """This run's host's own Omnigent state (#315): one host per data dir (#311, live). Under
    ``~/.omnigent``, whose files pf-guard never lets the agent write or name."""
    return Path(_real_home()) / ".omnigent" / "pf-runs" / run_id


# #332: Omnigent's runner shuts itself down after ``runner.idle_timeout_s`` with no agent work
# (default 3600 s; 0 = off), read from ``$OMNIGENT_CONFIG_HOME/config.yaml``: an open chat's
# worker went offline an hour into an idle chat (#311, live). Each run's host gets its own config
# home in the run's work dir (pf-guard never lets the agent write or name it), and its runners
# inherit it (Omnigent's runner env allowlist passes it, live).
OMNI_CONFIG_DIRNAME = "omni-config"
OMNI_PLATFORM_CONFIG = "/run/lakebox/omnigent-config.yaml"  # what the image links it to (live)
OMNI_CONFIG_MAX_BYTES = 1024 * 1024
_RUNNER_NO_IDLE_STOP = "runner:\n  idle_timeout_s: 0\n"
_YAML_RUNNER_KEY = re.compile(r"""^(?:runner|'runner'|"runner")\s*:""")


def _without_runner_block(text: str) -> str:
    """``text`` (YAML) without its top-level ``runner`` mapping: a duplicate key is ambiguous."""
    out: list[str] = []
    skipping = False
    for line in text.splitlines():
        if line and not line[0].isspace() and not line.startswith("#"):
            skipping = _YAML_RUNNER_KEY.match(line) is not None
        if not skipping:
            out.append(line)
    return "\n".join(out)


def _same_file(st: os.stat_result, path: str) -> bool:
    try:
        other = os.stat(path)
    except OSError:
        return False
    return (st.st_dev, st.st_ino) == (other.st_dev, other.st_ino)


def write_omni_config(config_home: Path) -> None:
    """This run's host's own ``config.yaml`` (0600 in a 0700 dir): the Sandbox's
    ``~/.omnigent/config.yaml`` (the host's settings), its runner block replaced by the idle
    watchdog off. The source is read only as a regular file or as the image's link to
    ``OMNI_PLATFORM_CONFIG`` (an agent's link to a credential file is never copied); a link in
    place of the config dir or its file is refused (``OSError``)."""
    source = Path(_real_home()) / ".omnigent" / "config.yaml"
    linked = source.is_symlink()
    if linked and os.path.realpath(source) != os.path.realpath(OMNI_PLATFORM_CONFIG):
        source = Path(os.devnull)  # skipped: the host gets the watchdog setting only
    flags = os.O_RDONLY | os.O_NONBLOCK | (0 if linked else os.O_NOFOLLOW)  # a FIFO never blocks
    try:
        fd = os.open(source, flags)
    except FileNotFoundError:
        text = ""
    else:
        with os.fdopen(fd, "rb") as fh:
            st = os.fstat(fh.fileno())
            # the image's link, checked again after the open (a swap meanwhile); or a file of
            # its own (a hard link to a credential file has a second name)
            ok = stat.S_ISREG(st.st_mode) and (
                _same_file(st, OMNI_PLATFORM_CONFIG) if linked else st.st_nlink == 1)
            raw = fh.read(OMNI_CONFIG_MAX_BYTES) if ok else b""
        text = raw.decode("utf-8", errors="replace")
    body = _without_runner_block(text).rstrip("\n")
    data = (((body + "\n") if body else "") + _RUNNER_NO_IDLE_STOP).encode("utf-8")
    config_home.mkdir(mode=0o700, exist_ok=True)
    dfd = os.open(config_home, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)  # never a link
    try:
        os.fchmod(dfd, 0o700)
        try:
            os.unlink("config.yaml.tmp", dir_fd=dfd)
        except FileNotFoundError:
            pass
        fd = os.open("config.yaml.tmp", os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                     0o600, dir_fd=dfd)
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.replace("config.yaml.tmp", "config.yaml", src_dir_fd=dfd, dst_dir_fd=dfd)
    finally:
        os.close(dfd)


def omni_host_env(
    cfg: dict[str, str], repo_dir: Path, run_folder: Path, config_home: Path | None = None
) -> dict[str, str]:
    """The host's env: the Sandbox's own (its DEFAULT profile), the hardened git settings for the
    agent's git calls, a root-owned PATH and the pinned claude launcher; its own data dir, and
    the run's id for the session (#315); its own config home (#332)."""
    env = {k: v for k, v in os.environ.items() if k != ALLOW_UNHARDENED_ENV}
    env.update({k: v for k, v in _git_env(repo_dir).items() if k not in {"PATH", "HOME"}})
    env.update(
        HOME=_real_home(),
        PATH=OMNI_HOST_PATH,
        OMNIGENT_CLAUDE_PATH=OMNI_CLAUDE_LAUNCHER,
        OMNIGENT_HOST_ID=cfg["host_id"],
        OMNIGENT_HOST_NAME=cfg["host_name"],
        OMNIGENT_DATA_DIR=str(omni_data_dir(run_folder.name)),
        OMNIGENT_RUNNER_ENV_PASSTHROUGH=",".join(OMNI_RUNNER_PASSTHROUGH),
        CODAF_RUN_FOLDER=str(run_folder),
        PF_REPO_DIR=str(repo_dir),
        PF_RUN_ID=run_folder.name,
    )
    if config_home is not None:
        env["OMNIGENT_CONFIG_HOME"] = str(config_home)
    return env


def start_omni_host(
    cfg: dict[str, str], repo_dir: Path, run_folder: Path, log_path: Path,
    config_home: Path | None = None,
) -> subprocess.Popen[bytes]:
    """The run's host. ``config_home``: its own Omnigent config, written first (#332)."""
    argv = [OMNIGENT_BINARY, "host", "--server", omnigent_api_base(cfg), "--non-interactive",
            "--no-open"]
    omni_data_dir(run_folder.name).mkdir(mode=0o700, parents=True, exist_ok=True)
    if config_home is not None:
        write_omni_config(config_home)
    with log_path.open("ab") as log:
        return subprocess.Popen(  # noqa: S603
            argv,
            # Not the repo: the host's start-up `claude -p` probe must not leave a transcript in
            # the repo's project dir, where the run's transcript is looked up.
            cwd=str(log_path.parent),
            env=omni_host_env(cfg, repo_dir, run_folder, config_home),
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )


def stop_omni_host(proc: subprocess.Popen[bytes]) -> None:
    """Stop the host's process group and reap it (the session's claude runs in a session of
    its own; ``stop_session_claude`` handles it)."""
    for sig, wait in ((signal.SIGTERM, 15.0), (signal.SIGKILL, None)):
        try:
            os.killpg(proc.pid, sig)
        except OSError:
            pass
        try:
            proc.wait(timeout=wait)
            break
        except subprocess.TimeoutExpired:
            continue
    try:
        os.killpg(proc.pid, signal.SIGKILL)  # stragglers of a host that exited first
    except OSError:
        pass


class _Waiter:
    """One bounded wait: the step's own timeout, never past the attempt's wall clock, and a
    host that exits ends it."""

    def __init__(self, host: subprocess.Popen[bytes], deadline: float, timeout: float,
                 reason: str) -> None:
        self.host = host
        self.deadline = deadline
        self.until = min(time.monotonic() + timeout, deadline)
        self.reason = reason
        self.errors = 0

    def check(self) -> None:
        if self.host.poll() is not None:
            raise OmniError("omni_host_exited")
        now = time.monotonic()
        if now >= self.deadline:
            raise OmniError("timed_out")
        if now >= self.until:
            raise OmniError(self.reason)

    def poll(self, api: OmniApi, path: str) -> dict[str, Any] | None:
        self.check()
        try:
            out = api.get(path)
        except OmniError:
            self.errors += 1
            if self.errors >= OMNI_MAX_POLL_ERRORS:
                raise
            out = None
        else:
            self.errors = 0
        return out

    @staticmethod
    def sleep() -> None:
        time.sleep(OMNI_POLL_SECONDS)


def _has_claude_terminal(snapshot: dict[str, Any]) -> bool:
    # The snapshot nests it under `data`; `/items` lifts it to the top level (#199).
    for item in snapshot.get("items") or []:
        if isinstance(item, dict):
            data = item.get("data") if isinstance(item.get("data"), dict) else {}
            if "terminal_claude_main" in (item.get("resource_id"), data.get("resource_id")):
                return True
    return False


def session_handoff(path: Path, host_id: str) -> str | None:
    """The session id the app handed over, None while there is none. A handoff for another host
    or with a malformed id is refused (``omni_session_invalid``): the wrapper waits on the app's
    session only. A file mid-write (not JSON yet) reads as "not yet"."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except FileNotFoundError:
        return None
    except OSError:
        raise OmniError("omni_session_invalid") from None
    with os.fdopen(fd, "rb") as fh:
        raw = fh.read(OMNI_SESSION_HANDOFF_MAX_BYTES + 1)
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError):
        return None
    session_id = data.get("session_id") if isinstance(data, dict) else None
    if (len(raw) > OMNI_SESSION_HANDOFF_MAX_BYTES or not isinstance(data, dict)
            or data.get("host_id") != host_id or not isinstance(session_id, str)
            or not _OMNI_SESSION_ID_RE.fullmatch(session_id)):
        raise OmniError("omni_session_invalid")
    return session_id


def _summary_footer(summary_path: Path | None) -> str:
    if summary_path is None:
        return ""
    return OMNI_SUMMARY_FOOTER.format(path=summary_path)


def omni_task_message(
    instructions: str, instructions_path: Path, *, summary_path: Path | None = None
) -> str:
    """The task as the first message: inline, or a pointer to the instructions file. With
    ``summary_path``, it also asks for a ``summary.json`` with each update (#313)."""
    footer = OMNI_TASK_FOOTER + _summary_footer(summary_path)
    if len(instructions) <= OMNI_INLINE_TASK_MAX_CHARS:
        # A plain first line: '#', '/' and '!' mean something at the start of claude's
        # interactive input, and compiled instructions start with "# CoDAF Run".
        return "Here is your task for this PartyFact run.\n\n" + instructions + footer
    return (
        f"Your task is in {instructions_path}. Read all of that file first, then do what it "
        "says." + footer
    )


def read_worker_summary(run_folder: Path) -> dict[str, str | None] | None:
    """The worker's ``summary.json`` for this update (``done``, ``you``), then removed so the
    next update needs its own. Agent-written: bounded, untrusted text, never instructions."""
    path = run_folder / WORKER_SUMMARY_FILE
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except OSError:
        return None
    try:
        with os.fdopen(fd, "rb") as fh:
            raw = fh.read(WORKER_SUMMARY_MAX_BYTES + 1)
    finally:
        try:
            path.unlink()
        except OSError:
            pass
    try:
        data = json.loads(raw) if len(raw) <= WORKER_SUMMARY_MAX_BYTES else None
    except (ValueError, RecursionError):
        return None
    if not isinstance(data, dict):
        return None
    out: dict[str, str | None] = {}
    for key in ("done", "you"):
        value = data.get(key)
        text = value.strip()[:WORKER_SUMMARY_MAX_CHARS] if isinstance(value, str) else ""
        out[key] = text or None
    return out if out["done"] or out["you"] else None


def session_claude_pids(repo_dir: Path, proc_root: str = "/proc") -> list[int]:
    """This user's raw claude processes working in this run's repo, and nothing else: Omnigent
    starts runners in their own sessions and tmux keeps panes alive, so stopping the host does not
    reach them. Matching both the binary and the cwd never touches another claude."""
    me, repo = os.getuid(), os.path.realpath(repo_dir)
    pids = []
    for entry in os.listdir(proc_root):
        if not entry.isdigit():
            continue
        try:
            if os.stat(f"{proc_root}/{entry}").st_uid != me:
                continue
            if os.readlink(f"{proc_root}/{entry}/exe") != CLAUDE_BINARY:
                continue
            if os.readlink(f"{proc_root}/{entry}/cwd") != repo:
                continue
        except OSError:
            continue
        pids.append(int(entry))
    return pids


def stop_session_claude(repo_dir: Path) -> None:
    """The tail must not bundle a repo the session's claude may still be writing."""
    for sig in (signal.SIGTERM, signal.SIGKILL):
        pids = session_claude_pids(repo_dir)
        if not pids:
            return
        for pid in pids:
            try:
                os.kill(pid, sig)
            except OSError:
                pass
        end = time.monotonic() + OMNI_STOP_WAIT_SECONDS
        while time.monotonic() < end and session_claude_pids(repo_dir):
            time.sleep(0.2)


class LiveSession:
    """The host and the app's session, kept after the first idle for the open chat (#313)."""

    def __init__(self, host: subprocess.Popen[bytes], api: OmniApi, session_id: str) -> None:
        self.host = host
        self.api = api
        self.session_id = session_id

    @property
    def path(self) -> str:
        return f"/v1/sessions/{self.session_id}"

    def stop(self, repo_dir: Path) -> None:
        """Stop the session's claude (owner-only ``stop_session``: kills claude's pane, keeps
        the conversation, the owner's link), the host and this run's claude processes."""
        try:
            self.api.call("POST", f"{self.path}/events", {"type": "stop_session", "data": {}})
        except OmniError:
            pass
        stop_omni_host(self.host)
        stop_session_claude(repo_dir)


def run_omni_session(
    cfg: dict[str, str], instructions: str, repo_dir: Path, run_folder: Path, work_dir: Path,
    wall_clock: int, instructions_path: Path | None = None,
    keep: list[LiveSession] | None = None,
) -> tuple[int, bool, str | None]:
    """Host, the app's session, task, idle; then stop both. ``(exit_code, timed_out,
    failure_reason)``.

    The app opens the session on this host once it is online and hands its id over (#253). The
    turn going from busy back to idle is "the agent is done" (#199); a turn that is still busy
    at the wall clock is stopped (exit 124). The host is stopped either way, and a STOPPED
    Sandbox is never resumed: the next attempt is a new Sandbox, host and session. With
    ``keep`` (#313), a turn that went idle leaves both running and appends them there.
    """
    deadline = time.monotonic() + wall_clock
    api = OmniApi(cfg)
    handoff = work_dir / OMNI_SESSION_HANDOFF_FILE
    try:
        handoff.unlink(missing_ok=True)  # only the app's upload, after the host is up, counts
        (work_dir / CHAT_CLOSE_REQUEST_FILE).unlink(missing_ok=True)
        host = start_omni_host(cfg, repo_dir, run_folder, work_dir / OMNI_HOST_LOG,
                               config_home=work_dir.parent / OMNI_CONFIG_DIRNAME)
    except OSError:
        return 1, False, "omni_host_exited"
    session_id: str | None = None
    status = ""
    outcome: tuple[int, bool, str | None] = (1, False, "omni_turn_failed")
    try:
        wait = _Waiter(host, deadline, OMNI_SESSION_HANDOFF_TIMEOUT_SECONDS, "omni_session_missing")
        while (sid := session_handoff(handoff, cfg["host_id"])) is None:
            wait.check()
            wait.sleep()
        session_id = sid
        path = f"/v1/sessions/{sid}"
        wait = _Waiter(host, deadline, OMNI_RUNNER_READY_TIMEOUT_SECONDS, "omni_runner_offline")
        while True:
            snap = wait.poll(api, path)
            if snap and snap.get("host_id") not in (None, cfg["host_id"]):
                raise OmniError("omni_session_invalid")  # not on this attempt's host
            if (snap and snap.get("host_id") == cfg["host_id"]
                    and snap.get("runner_online") is True and _has_claude_terminal(snap)):
                break
            wait.sleep()
        wait.sleep()  # claude's input is ready shortly after its terminal appears (#199)
        task = omni_task_message(
            instructions, instructions_path or work_dir / "instructions.md",
            summary_path=run_folder / WORKER_SUMMARY_FILE,
        )
        api.call("POST", f"{path}/events", message_event(task))
        wait = _Waiter(host, deadline, OMNI_TURN_START_TIMEOUT_SECONDS, "omni_turn_not_started")
        busy = False
        blocked_since: float | None = None
        snap: dict[str, Any] = {}
        while True:
            polled = wait.poll(api, path)
            if polled is None:  # a failed read: the waiter counts it; try again
                wait.sleep()
                continue
            snap = polled
            status = str(snap.get("status") or "")
            if status in _BUSY and not busy:
                busy = True
                wait.until = deadline  # started: only the wall clock bounds the turn now
            if busy and status not in _BUSY:
                break  # idle, failed, or any other end of the turn
            # Parked on a terminal prompt ("running" with blocked_on): no one will answer it
            if busy and snap.get("blocked_on"):
                blocked_since = blocked_since or time.monotonic()
                if time.monotonic() - blocked_since >= OMNI_BLOCKED_TIMEOUT_SECONDS:
                    raise OmniError("omni_turn_blocked")
            else:
                blocked_since = None
            wait.sleep()
        if status == "idle" and snap.get("runner_online") is False:
            outcome = (1, False, "omni_runner_lost")  # an idle from a runner that went away
        elif status == "idle":
            outcome = (0, False, None)
    except OmniError as exc:
        outcome = (124, True, None) if exc.reason == "timed_out" else (1, False, exc.reason)
    except Exception:  # noqa: BLE001 - whatever breaks, the tail still writes result.json
        outcome = (1, False, "omni_wrapper_error")
    finally:
        if keep is not None and outcome == (0, False, None) and session_id is not None:
            keep.append(LiveSession(host, api, session_id))  # the open chat goes on (#313)
        elif session_id is not None:
            LiveSession(host, api, session_id).stop(repo_dir)
        else:
            stop_omni_host(host)
            stop_session_claude(repo_dir)
    return outcome


# --- Reconnect into the same conversation (#332) -----------------------------------------------
# A relaunched runner starts a new Claude conversation unless the session's launch args hold
# ``--resume <claude session id>`` (live, #311). The id is the name of the run's newest
# transcript, a file the agent can name: only a plain uuid, only in this run's own project dir,
# and never one another run's project dir also holds.
_CLAUDE_SESSION_UUID_RE = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
)
_LAUNCH_ARG_RE = re.compile(r"[A-Za-z0-9=/_.:,+@-]{0,512}")
_SESSION_FLAGS = frozenset({"--resume", "-r", "--continue", "-c", "--session-id",
                            "--fork-session"})
OMNI_LAUNCH_ARGS_MAX = 32
OMNI_RESUME_RETRY_SECONDS = 15.0  # a PATCH that failed is tried again this much later
OMNI_RESUME_MAX_REFUSALS = 3  # then Omnigent's 4xx is final: nothing more is stored


def omni_launch_args(raw: Any) -> list[str] | None:
    """The launch args the app opened the session with (the manifest's ``omni.launch_args``):
    plain words, none of them picking a conversation; None otherwise (nothing is stored)."""
    if not isinstance(raw, list) or not 0 < len(raw) <= OMNI_LAUNCH_ARGS_MAX:
        return None
    if not all(isinstance(a, str) and _LAUNCH_ARG_RE.fullmatch(a) for a in raw):
        return None
    if any(a.split("=", 1)[0] in _SESSION_FLAGS for a in raw):
        return None
    return list(raw)


def claude_session_uuid(repo_dir: Path, home: str) -> str | None:
    """The run's Claude conversation: the newest ``<uuid>.jsonl`` (a regular file) in the run's
    own project dir, or None. None too when another project dir holds a transcript of that id:
    a copy of another run's conversation is never resumed."""
    projects = Path(home) / ".claude" / "projects"
    own = claude_project_dir(repo_dir)
    newest: tuple[float, str] | None = None
    try:
        entries = list(os.scandir(projects / own))
    except OSError:
        return None
    for entry in entries:
        stem = entry.name.removesuffix(".jsonl")
        if stem == entry.name or not _CLAUDE_SESSION_UUID_RE.fullmatch(stem):
            continue
        try:
            st = entry.stat(follow_symlinks=False)
        except OSError:
            continue
        if stat.S_ISREG(st.st_mode) and (newest is None or st.st_mtime > newest[0]):
            newest = (st.st_mtime, stem)
    if newest is None:
        return None
    try:
        others = [e.name for e in os.scandir(projects) if e.name != own]
    except OSError:
        return None
    if any(os.path.lexists(projects / name / f"{newest[1]}.jsonl") for name in others):
        return None
    return newest[1]


class SessionResume:
    """Keeps the open chat's session relaunching into the run's Claude conversation: stores
    ``launch_args + --resume <id>`` (``PATCH /v1/sessions/<id>``, owner-only, on the Sandbox's
    own token) after the first reply and again whenever the conversation changes."""

    def __init__(self, live: LiveSession, launch_args: list[str] | None, repo_dir: Path) -> None:
        self.live = live
        self.launch_args = launch_args
        self.repo_dir = repo_dir
        self.applied: str | None = None
        self.retry_at = 0.0
        self.refusals = 0  # Omnigent's 4xx answers in a row

    def apply(self) -> None:
        if self.launch_args is None or time.monotonic() < self.retry_at:
            return
        sid = claude_session_uuid(self.repo_dir, _real_home())
        if sid is None or sid == self.applied:
            return
        body = {"terminal_launch_args": [*self.launch_args, "--resume", sid]}
        try:
            self.live.api.call("PATCH", self.live.path, body)
        except OmniError as exc:
            self.retry_at = time.monotonic() + OMNI_RESUME_RETRY_SECONDS
            refused = exc.status is not None and 400 <= exc.status < 500
            self.refusals = self.refusals + 1 if refused else 0
            if self.refusals >= OMNI_RESUME_MAX_REFUSALS:
                self.launch_args = None  # given up: a relaunch starts a new conversation
            return
        self.applied, self.refusals = sid, 0


# #332: a killed runner's claude lives on in its old tmux pane (live), and a relaunch puts a
# second claude, with --resume, in the same repo. It is recorded at the first offline read and
# stopped once a new runner is back (another ``runner_id``) or the runner has been offline this
# long; a runner back under the same id (a tunnel blip) keeps its claude. Not "is any runner
# process left": Omnigent's runner zygote, prestarted at host boot, carries the host id for the
# host's whole life (review round 2).
OMNI_LOST_CLAUDE_GRACE_SECONDS = 60.0


def _start_time(pid: int, proc_root: str = "/proc") -> int | None:
    """A live process's start time (``/proc/<pid>/stat`` field 22), None once it has exited (a
    zombie included), so a pid the kernel hands to a new process never matches."""
    try:
        with open(f"{proc_root}/{pid}/stat", encoding="ascii", errors="replace") as fh:
            raw = fh.read()
    except OSError:
        return None
    fields = raw[raw.rfind(")") + 2 :].split()
    if len(fields) < 20 or fields[0] == "Z":
        return None
    try:
        return int(fields[19])
    except ValueError:
        return None


def claude_processes(repo_dir: Path) -> list[tuple[int, int]]:
    """This run's claude processes now, as (pid, start time)."""
    return [(pid, start) for pid in session_claude_pids(repo_dir)
            if (start := _start_time(pid)) is not None]


def stop_claude_processes(procs: list[tuple[int, int]]) -> None:
    """Stop exactly these (pid, start time) processes: never one started since."""
    def alive() -> list[int]:
        return [pid for pid, start in procs if _start_time(pid) == start]

    for sig in (signal.SIGTERM, signal.SIGKILL):
        pids = alive()
        if not pids:
            return
        for pid in pids:
            try:
                os.kill(pid, sig)
            except OSError:
                pass
        end = time.monotonic() + OMNI_STOP_WAIT_SECONDS
        while time.monotonic() < end and alive():
            time.sleep(0.2)


class _LostClaude:
    """The claude of a runner that went away (see ``OMNI_LOST_CLAUDE_GRACE_SECONDS``)."""

    def __init__(self, repo_dir: Path) -> None:
        self.repo_dir = repo_dir
        self.procs: list[tuple[int, int]] | None = None  # recorded in this offline spell
        self.since = 0.0
        self.runner_id: str | None = None  # the last runner seen online

    def read(self, snap: dict[str, Any]) -> None:
        runner_id = snap.get("runner_id") if isinstance(snap.get("runner_id"), str) else None
        if snap.get("runner_online") is False:
            if self.procs is None:
                self.procs, self.since = claude_processes(self.repo_dir), time.monotonic()
            elif self.procs and time.monotonic() - self.since >= OMNI_LOST_CLAUDE_GRACE_SECONDS:
                stop_claude_processes(self.procs)
                self.procs = []
            return
        if self.procs and runner_id and self.runner_id and runner_id != self.runner_id:
            stop_claude_processes(self.procs)  # a new runner: the old claude is an orphan
        self.procs = None
        self.runner_id = runner_id or self.runner_id


def _write_json(path: Path, data: dict[str, Any]) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data), encoding="utf-8")
    tmp.replace(path)


def _branch_head(repo_dir: Path, branch: str) -> str | None:
    git_bin = shutil.which("git") or "/usr/bin/git"
    res = subprocess.run(  # noqa: S603
        [git_bin, "rev-parse", "--verify", "-q", f"refs/heads/{branch}"], cwd=repo_dir,
        env=_git_env(repo_dir), capture_output=True, text=True, check=False,
    )
    head = res.stdout.strip()
    return head if res.returncode == 0 and head else None


class _ChatUpdates:
    """The run folder's ``chat/``: one update per reply that moved the branch (#313)."""

    def __init__(self, run_folder: Path, repo_dir: Path, base_sha: str, branch: str,
                 head: str | None) -> None:
        self.dir = run_folder / CHAT_DIR
        self.dir.mkdir(parents=True, exist_ok=True)
        self.run_folder = run_folder
        self.repo_dir = repo_dir
        self.base_sha = base_sha
        self.branch = branch
        self.head = head
        self.seq = 0

    def status(self, *, busy: bool) -> None:
        _write_json(self.dir / CHAT_STATUS_FILE, {"busy": busy, "seq": self.seq})

    def update(self, *, wip: bool) -> None:
        """After a finished reply: keep uncommitted work (``wip``), then one update if the
        branch moved and holds commits above the base."""
        if wip:
            _commit_wip(self.repo_dir)
        head = _branch_head(self.repo_dir, self.branch)
        if head is None or head == self.head:
            return
        bundle = self.dir / f"update-{self.seq + 1}.bundle"
        if not _create_bundle(self.repo_dir, self.base_sha, self.branch, bundle):
            return
        raw = bundle.read_bytes()
        self.seq += 1
        self.head = head
        _write_json(self.dir / CHAT_UPDATE_FILE, {
            "seq": self.seq,
            "status": "ok",
            "bundle": bundle.name,
            "bundle_sha256": hashlib.sha256(raw).hexdigest(),
            "bundle_bytes": len(raw),
            "summary": read_worker_summary(self.run_folder),
        })
        (self.dir / f"update-{self.seq - CHAT_KEEP_BUNDLES}.bundle").unlink(missing_ok=True)

    def closed(self, reason: str) -> None:
        _write_json(self.dir / CHAT_CLOSED_FILE, {"reason": reason, "seq": self.seq})


def _idle_now(live: LiveSession) -> bool:
    try:
        snap = live.api.get(live.path)
    except OmniError:
        return False
    return snap.get("status") == "idle" and snap.get("runner_online") is not False


def chat_loop(
    live: LiveSession, updates: _ChatUpdates, work_dir: Path, *, max_seconds: float,
    resume: SessionResume | None = None,
) -> str:
    """Watch the open chat's session until it ends (see the module doc); the reason."""
    deadline = time.monotonic() + max_seconds
    close_request = work_dir / CHAT_CLOSE_REQUEST_FILE
    busy = False
    errors = 0
    strikes = 0  # consecutive reads that say the session or its runner went away
    reason = "closed"
    keep_resuming = resume.apply if resume is not None else (lambda: None)
    lost = _LostClaude(updates.repo_dir)
    relaunching_since: float | None = None  # busy with the runner offline: a message woke it
    try:
        updates.status(busy=False)
        keep_resuming()  # after the first reply (#332)
        while True:
            if close_request.exists():
                # The app's close. Idle: the last finished reply's work is the final update.
                # Mid-reply: that reply is stopped and bundles nothing.
                if not busy and _idle_now(live):
                    _quietly(updates.update, wip=True)
                break
            if live.host.poll() is not None:
                reason = "omni_host_exited"
                break
            if time.monotonic() >= deadline:
                reason = "chat_timed_out"
                break
            try:
                snap = live.api.get(live.path)
            except OmniError:
                errors += 1
                if errors >= CHAT_MAX_POLL_ERRORS:
                    reason = "omni_api_error"
                    break
                _Waiter.sleep()
                continue
            errors = 0
            status = str(snap.get("status") or "")
            lost.read(snap)
            runner_off = snap.get("runner_online") is False
            if runner_off and status in ("", "idle"):
                # #332: the runner went away (a crash, a forced restart or the owner's Stop in
                # Omni, which the snapshot cannot tell apart; never idleness, with the watchdog
                # off). The chat stays open: the owner's next message relaunches it, and the
                # stored --resume keeps the conversation.
                strikes = 0
                keep_resuming()
                _Waiter.sleep()
                continue
            if runner_off and status in _BUSY:  # a message is relaunching it: bounded
                relaunching_since = relaunching_since or time.monotonic()
                if time.monotonic() - relaunching_since >= OMNI_RUNNER_READY_TIMEOUT_SECONDS:
                    reason = "omni_runner_lost"
                    break
            else:
                relaunching_since = None
            if status in _BUSY:
                strikes = 0
                if not busy:
                    busy = True
                    _quietly(updates.status, busy=True)
            elif not status:
                pass  # a read without a status says nothing; the next one will
            elif status != "idle":
                strikes += 1  # stopped from Omni or failed: twice
                if strikes >= CHAT_END_STRIKES:
                    reason = "omni_session_ended"
                    break
            else:
                strikes = 0
                keep_resuming()  # the conversation may be a new one (#332)
                # A finished reply (even one too quick to be seen busy): keep its work
                _quietly(updates.update, wip=True)
                if busy:
                    busy = False
                    _quietly(updates.status, busy=False)
            _Waiter.sleep()
    finally:
        live.stop(updates.repo_dir)
        _quietly(updates.closed, reason)
    return reason


def _quietly(write: Any, *args: Any, **kwargs: Any) -> None:
    """A run-folder write that fails (a workspace hiccup) never ends the chat."""
    try:
        write(*args, **kwargs)
    except OSError:
        pass


def transcript_ends_in_api_error(events_path: Path) -> bool:
    """The session's last assistant record is Claude's own API-error message (a synthetic one:
    the gateway refused, rate-limited or failed). ``claude -p`` would have exited 1; the
    interactive claude prints it and goes idle. Agent-written, but it can only fail a run."""
    try:
        with events_path.open("rb") as fh:
            fh.seek(0, os.SEEK_END)
            fh.seek(max(0, fh.tell() - _SUMMARY_TAIL_BYTES))
            tail = fh.read().decode("utf-8", errors="replace")
    except OSError:
        return False
    for line in reversed(tail.splitlines()):
        try:
            record = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if isinstance(record, dict) and record.get("type") == "assistant":
            message = record.get("message") if isinstance(record.get("message"), dict) else {}
            return record.get("isApiErrorMessage") is True or message.get("model") == "<synthetic>"
    return False


def copy_claude_transcript(repo_dir: Path, home: str, events_path: Path) -> bool:
    """The session's claude transcript (its newest in the repo's project dir) as events.jsonl,
    its last ``EVENTS_COPY_MAX_BYTES`` from a line start. Agent-written: untrusted, as ever."""
    project = Path(home) / ".claude" / "projects" / claude_project_dir(repo_dir)
    newest: tuple[float, Path] | None = None
    for path in project.glob("*.jsonl"):
        try:
            st = os.lstat(path)
        except OSError:
            continue
        if stat.S_ISREG(st.st_mode) and (newest is None or st.st_mtime > newest[0]):
            newest = (st.st_mtime, path)
    if newest is None:
        return False
    try:
        fd = os.open(newest[1], os.O_RDONLY | os.O_NOFOLLOW)
    except OSError:
        return False
    with os.fdopen(fd, "rb") as fh:
        size = os.fstat(fh.fileno()).st_size
        start = max(0, size - EVENTS_COPY_MAX_BYTES)
        fh.seek(start)
        data = fh.read(EVENTS_COPY_MAX_BYTES)
    if start:
        data = data[data.find(b"\n") + 1 :] if b"\n" in data else b""
    events_path.write_bytes(data)
    return True


# --- report.json (#214: the readers kept; the wrapper writes it again) ------------------------
REPORT_MAX_BYTES = 15_000  # the app reads at most 16 KiB


def _git_changes(repo_dir: Path, base_sha: str, branch: str) -> tuple[int, list[str]]:
    git_bin = shutil.which("git") or "/usr/bin/git"
    env = _git_env(repo_dir)
    count = subprocess.run(  # noqa: S603
        [git_bin, "rev-list", "--count", f"{base_sha}..{branch}"], cwd=repo_dir, env=env,
        capture_output=True, text=True, check=False,
    )
    names = subprocess.run(  # noqa: S603
        [git_bin, "diff", "--name-only", f"{base_sha}..{branch}"], cwd=repo_dir, env=env,
        capture_output=True, text=True, check=False,
    )
    commits = int(count.stdout.strip() or 0) if count.returncode == 0 else 0
    files = [n for n in names.stdout.splitlines() if n.strip()] if names.returncode == 0 else []
    return commits, files[:100]


def write_report(
    run_folder: Path, payload: dict[str, Any], repo_dir: Path, base_sha: str, branch: str
) -> None:
    """A bounded, untrusted ``report.json`` for the retry context and ``get_run``, before
    ``result.json``."""
    commits, files = _git_changes(repo_dir, base_sha, branch)
    report: dict[str, Any] = {
        "status": payload.get("status"),
        "exit_code": payload.get("exit_code"),
        "timed_out": bool(payload.get("timed_out")),
        "worker_mode": payload.get("worker_mode"),
        "commit_count": commits,
        "changed_files": files,
        "summary": str(payload.get("summary") or "")[:1000],
    }
    encoded = json.dumps(report, indent=2, ensure_ascii=True)
    if len(encoded) > REPORT_MAX_BYTES:
        report["changed_files"] = files[:25]
        report["summary"] = report["summary"][:400]
        encoded = json.dumps(report, indent=2, ensure_ascii=True)
    tmp = run_folder / "report.json.tmp"
    tmp.write_text(encoded, encoding="utf-8")
    tmp.replace(run_folder / "report.json")


def _write_result(run_folder: Path, payload: dict[str, Any]) -> None:
    tmp = run_folder / "result.json.tmp"
    tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    tmp.replace(run_folder / "result.json")


def _launch_headless(
    manifest: dict[str, Any], instructions: str, repo_dir: Path, run_folder: Path,
    events_path: Path, wall_clock: int,
) -> tuple[int, bool]:
    """``claude -p`` / ``codex exec`` as a child process, its output into events.jsonl."""
    argv = build_harness_argv(manifest, instructions)
    raw_launch = argv[0] in {CLAUDE_BINARY, CODEX_BINARY} or os.path.basename(argv[0]) in {
        "claude",
        "codex",
    }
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
    assert proc.stdout is not None
    with events_path.open("wb") as ev_fh:
        try:
            while True:
                chunk = proc.stdout.read(65536)
                if not chunk:
                    break
                ev_fh.write(chunk)
                ev_fh.flush()
            return proc.wait(timeout=wall_clock), False
        except subprocess.TimeoutExpired:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                proc.kill()
            proc.wait()
            return 124, True


def run_manifest(manifest_path: Path, *, work_dir: Path | None = None, omni: bool = False) -> int:
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    bundle_dir = manifest_path.parent
    instr_file = bundle_dir / str(manifest.get("instructions_file") or "instructions.md")
    instructions = instr_file.read_text(encoding="utf-8") if instr_file.exists() else ""

    run_folder = Path(os.environ.get("CODAF_RUN_FOLDER") or str(bundle_dir / "run_out"))
    run_folder.mkdir(parents=True, exist_ok=True)
    events_path = run_folder / "events.jsonl"
    bundle_path = run_folder / "result.bundle"

    repo_dir = work_dir or (bundle_dir / "repo")
    # #315: the run's own tmp, next to its repo and bundle (pf-guard lets it write there)
    (bundle_dir.parent / RUN_TMP_DIRNAME).mkdir(mode=0o700, exist_ok=True)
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
    harness = str(manifest.get("harness") or "claude")
    resume = manifest.get("resume")
    if not omni and isinstance(resume, dict) and not restore_session(
        resume, repo_dir, harness, _real_home()
    ):
        # #191: no session to resume, so restart with the full instructions (they carry the
        # prior attempt's summary and the owner's decisions) on top of wip.bundle.
        fallback = manifest.get("fallback_argv")
        if isinstance(fallback, list) and fallback:
            manifest["harness_argv"] = fallback
    # Every launch is gated: a harness_argv could wrap an agent in sh -c, env or python, and an
    # Omnigent host would run claude. Only local tests opt out, through an env var the Sandbox
    # launcher never sets.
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

    failure_reason: str | None = None
    chat_head: str | None = None
    chat_cfg = manifest.get("chat")
    keep: list[LiveSession] | None = [] if omni and isinstance(chat_cfg, dict) else None
    if omni:
        try:
            cfg = omni_settings(manifest.get("omni"))
        except OmniError as exc:
            exit_code, timed_out, failure_reason = 1, False, exc.reason
        else:
            exit_code, timed_out, failure_reason = run_omni_session(
                cfg, instructions, repo_dir, run_folder, bundle_dir, wall_clock, instr_file,
                keep=keep,
            )
        try:
            copy_claude_transcript(repo_dir, _real_home(), events_path)
        except OSError:
            pass
        if exit_code == 0 and transcript_ends_in_api_error(events_path):
            exit_code, failure_reason = 1, "omni_turn_error"
        if exit_code == 0 and (run_folder / "input_request.json").exists():
            exit_code = ASK_HUMAN_EXIT_CODE  # the agent asked; a session never exits 42
    else:
        exit_code, timed_out = _launch_headless(
            manifest, instructions, repo_dir, run_folder, events_path, wall_clock
        )

    # §9.5 step 2: pending approvable denials end the attempt as awaiting_input (exit 42).
    pending = 0 if timed_out else pending_approval_requests(run_folder)
    live = keep[0] if keep else None
    if live is not None and (exit_code != 0 or pending):
        live.stop(repo_dir)  # no chat (#313); nothing bundles a repo claude may still write
        live = None
    payload: dict[str, Any] = {
        "exit_code": exit_code,
        "timed_out": timed_out,
        "worker_mode": "omni" if omni else "headless",
    }
    if failure_reason:
        payload["failure_reason"] = failure_reason
    if exit_code == ASK_HUMAN_EXIT_CODE or pending:
        # An Omnigent attempt has no session to resume: the next one is a new Sandbox, host and
        # session, restarted from wip.bundle with the owner's decisions (#217).
        session_id = None if omni else session_id_from_events(events_path, harness)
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
            if not omni:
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
        # #313: the head the first publish carries, read before its bundle (the session is
        # live, so a commit right after it is the chat's first update)
        chat_head = _branch_head(repo_dir, branch) if live is not None else None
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
    worker_summary = read_worker_summary(run_folder)  # #313: this update's done / you
    if worker_summary is not None:
        payload["update_summary"] = worker_summary
    if live is not None:
        payload["chat"] = "open"  # #313: the app publishes, and the chat goes on
    try:
        write_report(run_folder, payload, repo_dir, base_sha, branch)
    except Exception:  # noqa: BLE001, S110 - convenience; result.json must still be written
        pass
    _write_result(run_folder, payload)
    if live is not None:
        assert isinstance(chat_cfg, dict)
        raw_max = chat_cfg.get("max_seconds")
        max_seconds = (
            min(float(raw_max), CHAT_MAX_SECONDS)
            if isinstance(raw_max, int | float) and not isinstance(raw_max, bool) and raw_max > 0
            else CHAT_MAX_SECONDS
        )
        updates = _ChatUpdates(run_folder, repo_dir, base_sha, branch, chat_head)
        omni_cfg = manifest.get("omni") if isinstance(manifest.get("omni"), dict) else {}
        resume = SessionResume(live, omni_launch_args(omni_cfg.get("launch_args")), repo_dir)
        chat_loop(live, updates, bundle_dir, max_seconds=max_seconds, resume=resume)
    return exit_code


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="CoDAF Sandbox foreground wrapper")
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--work-dir", default=None, type=Path)
    parser.add_argument("--omni", action="store_true", help="run the agent as an Omnigent session")
    args = parser.parse_args(argv)
    return run_manifest(args.manifest, work_dir=args.work_dir, omni=args.omni)


if __name__ == "__main__":
    sys.exit(main())
