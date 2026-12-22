"""PartyFact Sandbox dispatcher, run-folder results and reaper (spec §6.4, §7, §8; issue 5, #139).

Provider module for the ``sandbox_client`` and ``target_resolver`` component slots (#137):
``register_components`` wires an ``SdkSandboxClient`` over the secure-code credential and a
``SandboxDispatcher`` (the ``target_resolver``) that builds one ``SandboxTarget`` per run and
exposes ``reap`` for the worker loop's 15-minute reaper.

One attempt, end to end (``SandboxTarget``):

1. **create** (``create``): v1 runs require the secure-code sign-in; a missing or signed-out
   credential fails the launch with "Sign in with secure code" and nothing is created. The
   ``prepare_worker`` slot is checked (``require_prepare_worker``) before any Sandbox exists, so
   an unhardened install never creates one. Then ``pf-run-<run_id>`` is created with persistence
   off and an idle timeout of the factory wall clock plus a margin.
2. **prepare** (``start``): ``prepare_worker(client, WorkerAttempt)`` (issue 6) hardens the
   Sandbox. ``HardeningFailedError`` marks the attempt ``hardening_failed`` and deletes it.
3. **launch**: uploads the run bundle, the wrapper and a fixed launcher, then starts the launcher
   with ``nohup`` (``exec`` is capped at ~45 s). The launcher clones the **public** repo inside
   the Sandbox, branches at ``base_sha`` and runs the wrapper, whose agent argv starts with
   ``PreparedWorker.agent_binary``. Every value travels as a positional argument; nothing is
   interpolated into shell text.
4. **poll** the run folder ``/Workspace/Users/<u>/.partyfact/runs/<id>/`` for ``result.json``
   (written last) while checking that the Sandbox and the launcher are alive. The poll's exec is
   also the Sandbox's keepalive.

**Omnigent-session workers** (``CODAF_WORKER_MODE=omni``, #217; Claude only, and only with a
known workspace id, else headless): ``ug upgrade`` runs before step 2 (ucode writes root files
through the image's ``sudo``, which the hardening removes), the wrapper runs with ``--omni`` and
an ``omni`` manifest block (a new host id per attempt) and starts the host. Once the host is
online **the app opens the session** on the owner's credential (#253, ``omni.OmniSessions``:
the pinned ``claude-native-ui`` definition only), records its id as the run's link and hands it
to the wrapper (``omni.SESSION_HANDOFF_FILE``), which posts the task and waits for that session
to go idle.
   **Open chat (#313):** every omni attempt's manifest carries ``chat``, so the wrapper keeps the
   host and session after a first task that ended cleanly. Its ``result.json`` then says
   ``"chat": "open"`` while the wrapper lives on, and that is the attempt's result too: the
   worker publishes it and keeps the Sandbox for the chat (``codaf.worker.chats``).
5. **download** (``download_artifacts``): every file is hostile: type and size checked remotely,
   capped while reading, written locally with ``O_CREAT|O_EXCL|O_NOFOLLOW`` into a fresh
   directory. The worker then runs ``BundleChecker`` through the publisher.
6. **delete** (``cleanup``): idempotent.

**Reusable Sandboxes** (#290, ``use_reusable``): the run goes to the owner's ``pf-box-*``
Sandbox instead of a new one. Nothing is created and nothing is ever deleted. A stopped one is
started again (owner decision); one that restarted since its hardening (the platform's
update_time or the kernel's boot id changed, or sudo is back) gets the same root bootstrap again,
after the reset and with nothing read or run from its home (``_harden_again``); one another
PartyFact version hardened is stopped and started first. Changed guardrails with sudo gone fail
closed. The run is then prepared without root (``prepare_reused``). Accepted residual: a
restart's boot runs the image's own code from the home, with sudo, before PartyFact. Each run
has its own work dir, kept. Every cleanup path (failure, timeout, cancel, the worker's stop, the
reconcile) only ends the attempt: it ends every process of the run, its Omni host included, and
clears Python's user site.

**Shared Sandboxes** (#315, ``use_reusable(box, join=True)``): with other runs in it, a run joins
as its own worker: its own work dir, branch, Omni host (its own data dir and name) and session.
It never starts, restarts or hardens the Sandbox again (it fails if it finds it so), and its
prepare resets nothing and gives it skills of its own; every check, the hardening's included,
stays. Ending a run there kills only its own processes unless it was the last
(``codaf.worker.boxes.SharedBoxes.end_run``).

Private-repo bundles (§8) and signed-out OBO runs (§6.4) are deferred past v1.
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
import logging
import os
import re
import secrets
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any, NoReturn, TypeVar
from urllib.parse import urlsplit

from codaf.execution import approvals, omni, reusable
from codaf.execution.artifacts import (
    MAX_EVENTS_TOTAL_BYTES,
    MAX_INPUT_REQUEST_BYTES,
    MAX_REPORT_JSON_BYTES,
)
from codaf.execution.base import RunArtifacts, TargetHandle, TargetStatus
from codaf.execution.reusable import (
    REUSABLE_IDLE_TIMEOUT_SECONDS,
    Hardening,
    ReusableBox,
    reused_reset_argv,
    run_end_argv,
)
from codaf.execution.sandbox_sdk import (
    RunFolderReader,
    SdkSandboxClient,
    WorkspaceRunFolderReader,
)
from codaf.interfaces.components import (
    SLOT_SANDBOX_CLIENT,
    SLOT_TARGET_RESOLVER,
    ComponentContext,
    ComponentRegistry,
)
from codaf.interfaces.credentials import (
    BrokerCredentialProvider,
    CredentialKind,
    CredentialProvider,
    CredentialUnavailableError,
)
from codaf.interfaces.sandbox import (
    MAX_IDLE_TIMEOUT_SECONDS,
    SandboxClient,
    SandboxClientError,
    SandboxFileTooLargeError,
    SandboxNotFoundError,
    SandboxNotRunningError,
    SandboxSpec,
    SandboxState,
    is_reapable_sandbox_name,
    run_sandbox_name,
)
from codaf.interfaces.worker import (
    AGENT_BINARIES,
    CLAUDE_SKILLS_PLUGIN_DIR,
    WORKER_USER,
    AgentHarness,
    HardeningFailedError,
    PreparedWorker,
    PrepareWorker,
    WorkerAttempt,
    require_prepare_worker,
    run_folder_path,
)
from codaf.protocols import CredentialBroker
from codaf.skills.partner import Track

logger = logging.getLogger(__name__)

T = TypeVar("T")

WORK_ROOT = f"/home/{WORKER_USER}/.partyfact"
"""Per-run inputs live in ``WORK_ROOT/<run_id>/`` inside the Sandbox (never in the run folder)."""

IDLE_MARGIN_SECONDS = 600
RESULT_GRACE_SECONDS = 600
DEFAULT_POLL_INTERVAL_SECONDS = 15.0
DEFAULT_WALL_CLOCK_SECONDS = 240 * 60
MAX_CONSECUTIVE_POLL_ERRORS = 5
REAPER_INTERVAL_SECONDS = 15 * 60
SANDBOX_MAX_AGE_SECONDS = 24 * 3600

RESULT_JSON_MAX_BYTES = 64 * 1024
# The Workspace export API serves files up to 10 MiB; larger bundles fail closed.
RESULT_BUNDLE_MAX_BYTES = 10 * 1024 * 1024
HOOK_LOG_MAX_BYTES = 2 * 1024 * 1024

# (file name, cap, required for a usable result). Optional files that are too large or not
# regular files are skipped; a bad required file rejects the whole result.
RUN_FOLDER_FILES: tuple[tuple[str, int, bool], ...] = (
    ("result.json", RESULT_JSON_MAX_BYTES, True),
    ("result.bundle", RESULT_BUNDLE_MAX_BYTES, True),
    ("events.jsonl", MAX_EVENTS_TOTAL_BYTES, False),
    ("input_request.json", MAX_INPUT_REQUEST_BYTES, False),
    ("report.json", MAX_REPORT_JSON_BYTES, False),
    # The hooks' own logs (#140), shown in the results view as convenience (#145).
    ("hook_events.jsonl", HOOK_LOG_MAX_BYTES, False),
    ("approval_requests.jsonl", HOOK_LOG_MAX_BYTES, False),
)

# Linux caps one argv string at 128 KiB (MAX_ARG_STRLEN); the prompt travels as one item.
MAX_PROMPT_BYTES = 96 * 1024

# Pinned worker models (spec §7.3).
CODEX_MODEL = "system.ai.gpt-5-6-sol"

SECURE_CODE_REQUIRED_MESSAGE = (
    "Sign in with secure code to start runs: PartyFact v1 runs need the secure-code sign-in"
)

_SHA_RE = re.compile(r"^[0-9a-f]{40}([0-9a-f]{24})?$")
_REPO_SLUG_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_URL_PATH_RE = re.compile(r"^/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+?(\.git)?$")
_PID_RE = re.compile(r"^[1-9][0-9]{0,9}$")
# Never let a token-shaped string from a Sandbox log reach the app log.
_TOKEN_SHAPES = re.compile(r"eyJ[\w-]{8,}\.[\w-]{8,}\.[\w-]+|dapi[0-9a-f]{16,}|Bearer\s+\S+")
_WIP_BRANCH_RE = re.compile(r"^codaf/[0-9]{1,9}-[A-Za-z0-9_-]{1,100}$")
SESSION_SNAPSHOT_MAX_BYTES = 10 * 1024 * 1024  # the Workspace export cap
SESSION_META_MAX_BYTES = 4096
_CLAUDE_SESSION_PATH_RE = re.compile(r"^[A-Za-z0-9-]{1,255}/[0-9a-fA-F-]{36}\.jsonl$")
_CODEX_SESSION_PATH_RE = re.compile(
    r"^[0-9]{4}/[0-9]{2}/[0-9]{2}/rollout-[A-Za-z0-9T:._-]{1,200}\.jsonl$"
)

# Started through ``sh -c``: ``$1`` is the log path, the rest is the command. Values are
# positional parameters only.
_NOHUP_SNIPPET = 'log=$1; shift; nohup "$@" >"$log" 2>&1 </dev/null & echo $!'

LAUNCH_SCRIPT = b"""#!/bin/sh
# PartyFact run launcher (#139). Every value is a positional argument; nothing is interpolated.
# $1 clone URL  $2 base sha  $3 branch  $4 run folder  $5 work dir  $6 manifest  $7 wrapper
# $8 wip.bundle of the previous attempt (#191, optional)  $9 its branch
# $10 the worker mode (#217, optional): "omni" runs the agent as an Omnigent session
set -u
url=$1 base=$2 branch=$3 run_folder=$4 work=$5 manifest=$6 wrapper=$7 wip=${8:-} wipref=${9:-}
mode=${10:-headless}
fail() {
  printf '{"status":"failed","exit_code":%s,"reason":"%s"}\\n' "$2" "$1" \\
    >"$run_folder/result.json.tmp" && mv -f "$run_folder/result.json.tmp" "$run_folder/result.json"
  exit "$2"
}
export GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1 GIT_TERMINAL_PROMPT=0
mkdir -p "$run_folder" || exit 2
# #315: the launcher, its clone and the wrapper work in the run's work dir (the repo's parent),
# which is how the end of a run in a shared Sandbox finds them
cd -- "${work%/*}" || fail no_work_dir 2
git -c core.hooksPath=/dev/null clone --quiet -- "$url" "$work" || fail clone_failed 3
if [ -n "$wip" ]; then
  git -C "$work" -c core.hooksPath=/dev/null -c transfer.fsckObjects=true fetch --quiet \\
    "$wip" "+refs/heads/$wipref:refs/partyfact/wip" || fail wip_restore_failed 5
  start=refs/partyfact/wip
else
  start=$base
fi
git -C "$work" -c core.hooksPath=/dev/null checkout --quiet -b "$branch" "$start" \\
  || fail checkout_failed 4
if [ "$mode" = omni ]; then
  CODAF_RUN_FOLDER=$run_folder exec python3 -I "$wrapper" --omni --manifest "$manifest" \\
    --work-dir "$work"
fi
CODAF_RUN_FOLDER=$run_folder exec python3 -I "$wrapper" --manifest "$manifest" --work-dir "$work"
"""

_WRAPPER_PATH = Path(__file__).resolve().with_name("codaf_wrapper.py")


def _own_skills_plugin(prepared: PreparedWorker | None) -> str | None:
    """A joined run's own skills plugin (#315), or None for the Sandbox's."""
    plugin = prepared.skills_plugin_dir if prepared is not None else None
    return plugin if plugin and plugin != CLAUDE_SKILLS_PLUGIN_DIR else None

# #217: `ug upgrade` before the hardening, detached (exec stops at ~45 s) and polled. A run of
# it that is still going could write root files under our hardening (the wrapper's installed-file
# check would then fail closed), so a timeout fails the attempt; a finished failure does not.
UG_LOG = "/tmp/pf-ug-upgrade.log"  # noqa: S108 - paths inside the Sandbox
UG_RC = "/tmp/pf-ug-upgrade.rc"  # noqa: S108
UG_UPGRADE_SH = (
    'rm -f "$2"; (/usr/bin/nohup /usr/local/bin/ug upgrade >"$1" 2>&1 </dev/null; echo $? >"$2") '
    ">/dev/null 2>&1 </dev/null &"
)
UG_POLL_SH = 'cat "$1" 2>/dev/null || echo PENDING'
# After it exits, nothing of ug may be left running: a child keeps sudo's groups past the
# hardening's group removal (only later execs lose them). [u]g keeps pgrep off its own shell.
UG_LEFT_SH = "pgrep -a -u \"$(id -u)\" -f '(^|/)[u]g( |$)|(^|/)[u]code( |$)'"
UG_UPGRADE_TIMEOUT_SECONDS = 240.0
UG_POLL_SECONDS = 3.0
# #290: how often a reused Sandbox's state is read while it stops or starts (a stop: 20-50 s)
REUSED_STATE_POLL_SECONDS = 3.0
# #313: the wrapper keeps an omni attempt's chat open at most this long (the platform's 24 h
# per-start cap ends it first)
CHAT_MAX_SECONDS = 24 * 3600
# #253: how often the app asks whether the attempt's Omnigent host is online (5-10 s after it
# starts, #199). The wait has no clock of its own: the clone runs before the host starts, and
# the wrapper's handoff timeout, counted from the host start, ends a wait that never succeeds.
OMNI_POLL_SECONDS = 3.0


async def ug_upgrade(
    client: SandboxClient,
    sandbox_id: str,
    *,
    sleep: Callable[[float], Awaitable[None]],
    monotonic: Callable[[], float],
) -> None:
    """``ug upgrade`` as ``sandbox-agent``, before the hardening removes ``sudo`` (#199)."""
    start = ("sh", "-c", UG_UPGRADE_SH, "pf-ug", UG_LOG, UG_RC)
    res = await client.exec(sandbox_id, start, timeout_seconds=30)
    if res.exit_code != 0:
        raise SandboxRunError(
            "ug_upgrade_failed", f"ug upgrade did not start (exit {res.exit_code})"
        )
    until = monotonic() + UG_UPGRADE_TIMEOUT_SECONDS
    poll = ("sh", "-c", UG_POLL_SH, "pf-ug-poll", UG_RC)
    while True:
        out = (await client.exec(sandbox_id, poll, timeout_seconds=30)).stdout.strip()
        if out and out != "PENDING":
            if out != "0":
                logger.warning("ug upgrade exited %s; the run goes on", out[:16])
            left = await client.exec(
                sandbox_id, ("sh", "-c", UG_LEFT_SH, "pf-ug-left"), timeout_seconds=30
            )
            if left.stdout.strip():
                raise SandboxRunError("ug_upgrade_lingering", "ug upgrade left a process")
            return
        if monotonic() >= until:
            raise SandboxRunError("ug_upgrade_timeout", "ug upgrade did not finish")
        await sleep(UG_POLL_SECONDS)


def shared_attempt(box: ReusableBox, *, workspace_host: str, owner_workspace_user: str) -> (
    WorkerAttempt
):
    """A new bootstrap attempt for ``box``: shared by every run in it (#290)."""
    return WorkerAttempt(
        run_id=box.hardening_run_id,
        attempt_id=f"att-{secrets.token_hex(6)}",
        sandbox_id=box.sandbox_id,
        harness=AgentHarness.CLAUDE,
        workspace_host=workspace_host.rstrip("/"),  # as the target's, or every check drifts
        run_folder=run_folder_path(owner_workspace_user, box.hardening_run_id),
        shared_sandbox=True,
    )


class AttemptState(StrEnum):
    """``codaf.sandbox_attempts.state`` (migration 151)."""

    CREATED = "created"
    PREPARED = "prepared"
    LAUNCHED = "launched"
    RESULT_READY = "result_ready"
    HARDENING_FAILED = "hardening_failed"
    FAILED = "failed"
    LOST = "lost"
    TIMED_OUT = "timed_out"
    CANCELLED = "cancelled"


_ENDED_STATES = frozenset(
    {
        AttemptState.RESULT_READY,
        AttemptState.HARDENING_FAILED,
        AttemptState.FAILED,
        AttemptState.LOST,
        AttemptState.TIMED_OUT,
        AttemptState.CANCELLED,
    }
)


class SecureCodeSignInRequiredError(RuntimeError):
    """v1 runs need the secure-code credential; there is no OBO run path (spec §19)."""

    failure_reason = "secure_code_required"

    def __init__(self, detail: str = "") -> None:
        suffix = f" ({detail})" if detail else ""
        super().__init__(f"{SECURE_CODE_REQUIRED_MESSAGE}{suffix}.")


class SandboxRunError(RuntimeError):
    """An attempt failed for a reason other than hardening. ``failure_reason`` is stable."""

    def __init__(self, failure_reason: str, message: str) -> None:
        self.failure_reason = failure_reason
        super().__init__(message)


def _now() -> datetime:
    return datetime.now(UTC)


@dataclass(slots=True)
class SandboxAttemptRecord:
    """What the worker persists to ``codaf.sandbox_attempts`` for one Sandbox."""

    sandbox_id: str
    sandbox_name: str
    run_id: str
    attempt_id: str
    created_with: str | None
    state: AttemptState = AttemptState.CREATED
    failure_reason: str | None = None
    created_at: datetime = field(default_factory=_now)
    prepared_at: datetime | None = None
    launched_at: datetime | None = None
    result_at: datetime | None = None
    ended_at: datetime | None = None
    deleted_at: datetime | None = None
    # #217: an Omnigent-session attempt's host (set at launch) and the session the app opened on
    # it (#253): never an id read from the Sandbox.
    omni_host_id: str | None = None
    omni_session_id: str | None = None
    # #290: the attempt ran in a reusable Sandbox, which hosts many attempts and is never deleted
    reusable: bool = False


def public_clone_url(repo: str) -> str:
    """HTTPS clone URL for a public GitHub repo given as ``owner/name`` or a plain https URL.

    No credentials, query, fragment or custom port are accepted: workers never hold git
    credentials, and private repos (the app-built bundle, spec §8) are deferred past v1.
    """
    repo = (repo or "").strip()
    if _REPO_SLUG_RE.match(repo) and ".." not in repo:
        return f"https://github.com/{repo.removesuffix('.git')}.git"
    parts = urlsplit(repo)
    if (
        parts.scheme == "https"
        and parts.hostname == "github.com"
        and parts.username is None
        and parts.password is None
        and parts.port is None
        and not parts.query
        and not parts.fragment
        and _URL_PATH_RE.match(parts.path)
        and ".." not in parts.path
    ):
        return f"https://github.com{parts.path.removesuffix('.git')}.git"
    raise SandboxRunError(
        "unsupported_repo", f"only public GitHub repos are supported in v1, got {repo!r}"
    )


def agent_argv(prepared: PreparedWorker, prompt: str) -> list[str]:
    """The agent command for ``prepared`` (spec §7.3 recipes), always the raw binary."""
    binary = prepared.agent_binary
    if prepared.attempt.harness is AgentHarness.CODEX:
        return [
            binary,
            "exec",
            "--json",
            "--skip-git-repo-check",
            # Without -s, codex exec runs its read-only sandbox and cannot edit or commit
            # (verified live, #140). The Sandbox plus the root-owned hooks are the boundary.
            "-s",
            "danger-full-access",
            "-m",
            CODEX_MODEL,
            "-c",
            'approval_policy="never"',
            prompt,
        ]
    return [
        binary,
        "-p",
        prompt,
        "--output-format",
        "stream-json",
        "--verbose",
        # #239: managed settings only, no repo .mcp.json (codaf_wrapper.CLAUDE_ISOLATION_ARGS),
        # and the worker skills as the preparer's plugin
        "--setting-sources=",
        "--strict-mcp-config",
        "--plugin-dir",
        prepared.skills_plugin_dir,  # the Sandbox's, or the run's own in a shared one (#315)
        "--permission-mode",
        "bypassPermissions",
    ]


def resume_argv(prepared: PreparedWorker, session_id: str, prompt: str) -> list[str] | None:
    """The agent command that resumes ``session_id`` in a fresh Sandbox (spec §9.5 step 4), or
    None for an id that is not a session id (the attempt then restarts from wip.bundle)."""
    if not approvals.SESSION_ID_RE.match(session_id):
        return None
    argv = agent_argv(prepared, prompt)
    if prepared.attempt.harness is AgentHarness.CODEX:
        # Verified live (#191, Codex 0.178): flags go before `resume` (-s after it is rejected);
        # the explicit thread id, never `--last` (cwd-scoped: it silently starts a new thread).
        return [*argv[:-1], "resume", session_id, prompt]
    # Verified live (#191, Claude 2.1.348): an explicit --resume id works from any cwd.
    return [*argv[:3], "--resume", session_id, *argv[3:]]


def session_meta(raw: bytes | None, harness: AgentHarness, session_id: str) -> str | None:
    """The snapshot's relative path when ``session.json`` (agent-written) matches this resume."""
    if not raw:
        return None
    try:
        meta = json.loads(raw)
    except (ValueError, RecursionError):
        return None
    if not isinstance(meta, dict) or meta.get("harness") != harness.value:
        return None
    if meta.get("session_id") != session_id:
        return None
    rel = meta.get("relative_path")
    pattern = _CODEX_SESSION_PATH_RE if harness is AgentHarness.CODEX else _CLAUDE_SESSION_PATH_RE
    if not isinstance(rel, str) or not pattern.match(rel) or session_id not in rel:
        return None
    return rel


def _opens_chat(raw: bytes) -> bool:
    """``result.json`` (agent-writable) says the first task ended cleanly with the chat open."""
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError):
        return False
    return (
        isinstance(data, dict)
        and data.get("chat") == "open"
        and data.get("status") in {"ok", "no_commits"}
    )


def _write_new_file(directory: Path, name: str, data: bytes) -> Path:
    path = directory / name
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags | getattr(os, "O_CLOEXEC", 0), 0o600)
    with os.fdopen(fd, "wb") as fh:
        fh.write(data)
    return path


def _factory_config(factory_cfg: dict[str, Any]) -> dict[str, Any]:
    inner = factory_cfg.get("config") if isinstance(factory_cfg, dict) else None
    if isinstance(inner, dict):
        return inner
    return factory_cfg if isinstance(factory_cfg, dict) else {}


class SandboxTarget:
    """``ExecutionTarget`` for one run attempt in a fresh Databricks Sandbox (see module doc)."""

    def __init__(
        self,
        *,
        client: SandboxClient,
        credentials: CredentialProvider,
        prepare_worker: PrepareWorker | None,
        run_folder_reader: RunFolderReader,
        workspace_host: str,
        owner_workspace_user: str,
        harness: str = AgentHarness.CLAUDE.value,
        repo: str = "",
        track: Track | None = None,
        wall_clock_limit_seconds: int = DEFAULT_WALL_CLOCK_SECONDS,
        poll_interval_seconds: float = DEFAULT_POLL_INTERVAL_SECONDS,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        monotonic: Callable[[], float] = time.monotonic,
        worker_mode: str = "headless",
        workspace_id: str | None = None,
        omni_sessions: omni.OmniSessions | None = None,
    ) -> None:
        self._client = client
        self._credentials = credentials
        self._prepare_slot = prepare_worker
        self._prepare: PrepareWorker | None = None
        self._reader = run_folder_reader
        self._host = workspace_host.rstrip("/")
        self._owner = owner_workspace_user
        self._harness = AgentHarness(harness)
        self._repo = repo
        self.track = Track(track) if track is not None else None
        self._wall_clock = max(60, int(wall_clock_limit_seconds))
        self._poll_interval = poll_interval_seconds
        self._sleep = sleep
        self._monotonic = monotonic
        self._clone_url: str | None = None
        self._base_sha: str | None = None
        self._pid: str | None = None
        self._deadline: float | None = None
        self._finished = False
        self._resume: approvals.ResumePlan | None = None
        self._on_change: Callable[[], None] | None = None
        self.attempt: SandboxAttemptRecord | None = None
        # #290: the owner's reusable Sandbox this attempt runs in (None: a new one), the new
        # hardening this attempt gave it after a restart, and the (status, reason) it leaves
        # runs with when this attempt found it unusable
        self._box: ReusableBox | None = None
        self.box_hardening: Hardening | None = None
        self.box_retire: tuple[str, str] | None = None
        # #315: other runs are in the box (join), this attempt prepares it alone (exclusive:
        # its reset or restart must not meet a joining run), and the worker's shared-Sandbox
        # view that decides how a run there ends
        self._join = False
        self.box_exclusive = False
        # A joining run found the box's guardrails unconfirmed while the platform said nothing
        # changed: the runs in it are in an unhardened Sandbox (the worker closes their chats)
        self.box_unconfirmed = False
        # This attempt prepared the box alone and passed every check (its reset ran)
        self.box_confirmed = False
        self._peers: Any = None
        self._prepared: PreparedWorker | None = None
        # #313: the result opened the worker's chat: the wrapper (``worker_pid``) lives on
        self.chat_open = False
        # Omnigent sessions run claude-native only, and the session link needs the `?o=` id.
        self._workspace_id = workspace_id
        self._omni_sessions = omni_sessions
        self.omni = (
            worker_mode == "omni"
            and self._harness is AgentHarness.CLAUDE
            and isinstance(workspace_id, str)
            and omni.WORKSPACE_ID_RE.fullmatch(workspace_id) is not None
            and omni_sessions is not None
        )
        if worker_mode == "omni" and not self.omni:
            logger.warning(
                "CODAF_WORKER_MODE=omni needs the claude harness, a workspace id and the app's "
                "Omnigent client; this run runs headless"
            )

    def use_reusable(self, box: ReusableBox, *, join: bool = False) -> None:
        """#290: run in ``box`` (the owner's ready reusable Sandbox): never create, never delete.
        ``join`` (#315): other runs are in it; otherwise this run prepares it on its own."""
        if box.hardening is None:
            raise ValueError(f"reusable Sandbox {box.name} has no hardening yet")
        if join and not self.can_join:
            raise ValueError("only a Claude run joins a shared Sandbox")
        self._box = box
        self._join = join
        self.box_exclusive = not join

    @property
    def can_join(self) -> bool:
        """#315: a Claude run (headless or omni) can share a Sandbox; Codex reads the one
        ``~/.agents/skills``."""
        return self._harness is AgentHarness.CLAUDE

    @property
    def client(self) -> SandboxClient:
        return self._client

    def box_drifted(self, box: ReusableBox) -> bool:
        """#315: this PartyFact, with its settings now, would install other root files in
        ``box`` than its hardening did (a redeploy changed the hooks or the bootstrap)."""
        drifted = getattr(self._prepare_slot, "drifted", None)
        if box.hardening is None or not callable(drifted):
            return False
        return bool(drifted(box.hardening, sandbox_id=box.sandbox_id, workspace_host=self._host))

    def set_box_peers(self, peers: Any) -> None:
        """#315: the worker's ``SharedBoxes``; without it a run in a shared Sandbox ends alone
        and never resets the whole Sandbox."""
        self._peers = peers

    @property
    def reusable_box(self) -> ReusableBox | None:
        return self._box

    @property
    def worker_pid(self) -> str | None:
        """The launcher's pid (the wrapper ``exec``s in it), once launched."""
        return self._pid

    def set_resume(self, plan: approvals.ResumePlan) -> None:
        """This attempt follows the owner's decisions on ``plan.parent_run_id`` (§9.5)."""
        self._resume = plan

    def set_on_change(self, callback: Callable[[], None]) -> None:
        """Called whenever ``attempt`` changes (a state, the Omni host, the session's id), so
        the worker records it at once, not on its next 60 s tick (#282)."""
        self._on_change = callback

    def _changed(self) -> None:
        if self._on_change is not None:
            self._on_change()

    @property
    def idle_timeout_seconds(self) -> int:
        return min(self._wall_clock + IDLE_MARGIN_SECONDS, MAX_IDLE_TIMEOUT_SECONDS)

    def run_folder(self, run_id: str) -> str:
        return run_folder_path(self._owner, run_id)

    def _mark(self, state: AttemptState, reason: str | None = None) -> None:
        if self.attempt is None:
            return
        now = _now()
        self.attempt.state = state
        if reason is not None:
            self.attempt.failure_reason = reason
        if state is AttemptState.PREPARED:
            self.attempt.prepared_at = now
        elif state is AttemptState.LAUNCHED:
            self.attempt.launched_at = now
        elif state is AttemptState.RESULT_READY:
            self.attempt.result_at = now
        if state in _ENDED_STATES and self.attempt.ended_at is None:
            self.attempt.ended_at = now
        self._changed()

    async def _require_secure_code(self) -> None:
        if self._credentials.kind is not CredentialKind.SECURE_CODE:
            raise SecureCodeSignInRequiredError(f"credential is {self._credentials.kind.value}")
        if not await self._credentials.is_available():
            raise SecureCodeSignInRequiredError("secure-code credential unavailable")

    # --- ExecutionTarget -----------------------------------------------------------------------

    async def create(self, *, run_id: str, factory_id: str, base_sha: str) -> TargetHandle:
        await self._require_secure_code()
        self._prepare = require_prepare_worker(self._prepare_slot)
        self._clone_url = public_clone_url(self._repo)
        if not _SHA_RE.match(base_sha or ""):
            raise SandboxRunError("bad_base_sha", f"base_sha must be a full hex sha: {base_sha!r}")
        self._base_sha = base_sha
        self.run_folder(run_id)  # validates the owner and run id before anything is created
        if self._box is not None:
            self._deadline = self._monotonic() + self._wall_clock + RESULT_GRACE_SECONDS
            return await self._attach(run_id)
        spec = SandboxSpec(
            name=run_sandbox_name(run_id), idle_timeout_seconds=self.idle_timeout_seconds
        )
        self._deadline = self._monotonic() + self._wall_clock + RESULT_GRACE_SECONDS
        try:
            info = await self._client.create(spec)
        except CredentialUnavailableError as exc:
            raise SecureCodeSignInRequiredError(exc.reason) from exc
        self.attempt = SandboxAttemptRecord(
            sandbox_id=info.sandbox_id,
            sandbox_name=info.name,
            run_id=run_id,
            attempt_id=f"att-{secrets.token_hex(6)}",
            created_with=info.created_with.value if info.created_with is not None else None,
        )
        return TargetHandle(
            target="sandbox", run_id=run_id, sandbox_id=info.sandbox_id, sandbox_name=info.name
        )

    async def _attach(self, run_id: str) -> TargetHandle:
        """#290: the attempt's Sandbox is the owner's reusable one, which must still exist."""
        assert self._box is not None
        try:
            info = await self._client.get(self._box.sandbox_id)
        except CredentialUnavailableError as exc:
            raise SecureCodeSignInRequiredError(exc.reason) from exc
        if info is None:
            self.box_retire = (reusable.STATUS_RETIRED, reusable.GONE)
            raise SandboxRunError(
                "reusable_sandbox_gone",
                f"Sandbox {self._box.name} no longer exists (it was deleted outside PartyFact). "
                "Pick another reusable Sandbox, or a new Sandbox for each run",
            )
        self.attempt = SandboxAttemptRecord(
            sandbox_id=self._box.sandbox_id,
            sandbox_name=self._box.name,
            run_id=run_id,
            attempt_id=f"att-{secrets.token_hex(6)}",
            created_with=info.created_with.value if info.created_with is not None else None,
            reusable=True,
        )
        return TargetHandle(
            target="sandbox", run_id=run_id, sandbox_id=self._box.sandbox_id,
            sandbox_name=self._box.name,
        )

    async def start(
        self,
        handle: TargetHandle,
        *,
        run_bundle_dir: Path,
        repo_bundle_path: Path | None,
        run_folder: Path,
    ) -> TargetHandle:
        try:
            return await self._start(handle, run_bundle_dir, repo_bundle_path)
        finally:
            # poll() reports alive until here, so the worker never reconciles an attempt whose
            # start (including a hardening-failure delete) is still in flight.
            self._finished = True

    def _remaining(self) -> float:
        assert self._deadline is not None
        return self._deadline - self._monotonic()

    async def _bounded(self, handle: TargetHandle, phase: str, aw: Awaitable[T]) -> T:
        """Await ``aw`` within the attempt budget; on expiry mark timed_out and delete."""
        budget = asyncio.timeout(max(self._remaining(), 0.01))
        try:
            async with budget:
                return await aw
        except TimeoutError:
            if not budget.expired():
                raise  # the phase's own TimeoutError, not the attempt budget
            self._mark(AttemptState.TIMED_OUT, "timed_out")
            await self._cleanup_quietly(handle)
            raise SandboxRunError(
                "timed_out", f"{phase} did not finish within the attempt's wall-clock budget"
            ) from None

    async def _cleanup_quietly(self, handle: TargetHandle) -> None:
        try:
            await self.cleanup(handle)
        except Exception as exc:  # the original failure matters more; the reaper retries
            logger.warning("Could not delete Sandbox %s: %s", handle.sandbox_id, exc)

    async def _start(
        self, handle: TargetHandle, run_bundle_dir: Path, repo_bundle_path: Path | None
    ) -> TargetHandle:
        if self.attempt is None or self._prepare is None or handle.sandbox_id is None:
            raise SandboxRunError("not_created", "start called before create")
        if repo_bundle_path is not None:
            self._mark(AttemptState.FAILED, "private_repo_unsupported")
            raise SandboxRunError(
                "private_repo_unsupported", "private-repo bundles are not supported in v1"
            )
        attempt = WorkerAttempt(
            run_id=handle.run_id,
            attempt_id=self.attempt.attempt_id,
            sandbox_id=handle.sandbox_id,
            harness=self._harness,
            workspace_host=self._host,
            run_folder=self.run_folder(handle.run_id),
            track=self.track,
            # Only the owner's approvals on the previous attempt, and only for this one.
            approved_commands=self._resume.approved_commands if self._resume else (),
        )
        if self._box is not None:
            try:
                prepared = await self._prepare_in_reused(handle, attempt)
            finally:
                self.box_exclusive = False  # #315: from now on other runs may join it
            self.box_confirmed = not self._join
        else:
            prepared = await self._prepare_new(handle, attempt)
        self._prepared = prepared
        self._mark(AttemptState.PREPARED)
        try:
            await self._bounded(handle, "launch", self._launch(handle, prepared, run_bundle_dir))
        except SandboxRunError as exc:
            if exc.failure_reason == "timed_out":
                raise
            self._mark(AttemptState.FAILED, "launch_failed")
            raise SandboxRunError("launch_failed", f"agent launch failed: {exc}") from exc
        except Exception as exc:
            self._mark(AttemptState.FAILED, "launch_failed")
            raise SandboxRunError("launch_failed", f"agent launch failed: {exc}") from exc
        self._mark(AttemptState.LAUNCHED)
        if self.omni:
            try:
                await self._bounded(handle, "Omnigent session", self._open_omni_session(handle))
            except SandboxRunError as exc:
                if exc.failure_reason != "timed_out":
                    self._mark(AttemptState.FAILED, exc.failure_reason)
                    await self._cleanup_quietly(handle)
                raise
            except Exception as exc:  # e.g. the handoff upload: no session the wrapper can use
                self._mark(AttemptState.FAILED, "omni_session_failed")
                await self._cleanup_quietly(handle)
                raise SandboxRunError("omni_session_failed", f"Omnigent session: {exc}") from exc
        await self._wait_for_result(handle, attempt.run_folder)
        return TargetHandle(
            target=handle.target,
            run_id=handle.run_id,
            sandbox_id=handle.sandbox_id,
            sandbox_name=handle.sandbox_name,
            command_id=self._pid,
        )

    async def _prepare_new(self, handle: TargetHandle, attempt: WorkerAttempt) -> PreparedWorker:
        """A new Sandbox: ``ug upgrade`` (omni), then the full ``prepare_worker``."""
        assert handle.sandbox_id is not None and self._prepare is not None
        if self.omni:
            try:
                await self._bounded(handle, "ug upgrade", self._ug_upgrade(handle.sandbox_id))
            except SandboxRunError as exc:
                if exc.failure_reason != "timed_out":
                    self._mark(AttemptState.FAILED, exc.failure_reason)
                    await self._cleanup_quietly(handle)
                raise
            except Exception as exc:  # an exec error: the Sandbox never got to the hardening
                self._mark(AttemptState.FAILED, "ug_upgrade_failed")
                await self._cleanup_quietly(handle)
                raise SandboxRunError("ug_upgrade_failed", f"ug upgrade failed: {exc}") from exc
        try:
            prepared = await self._bounded(
                handle, "prepare_worker", self._prepare(self._client, attempt)
            )
            if not isinstance(prepared, PreparedWorker) or prepared.attempt != attempt:
                raise HardeningFailedError(
                    attempt.attempt_id, (), "prepare_worker did not return this attempt"
                )
        except SandboxRunError:
            raise
        except HardeningFailedError:
            self._mark(AttemptState.HARDENING_FAILED, "hardening_failed")
            await self._cleanup_quietly(handle)
            raise
        except Exception:
            self._mark(AttemptState.FAILED, "prepare_worker_error")
            await self._cleanup_quietly(handle)
            raise
        return prepared

    async def _prepare_in_reused(
        self, handle: TargetHandle, attempt: WorkerAttempt
    ) -> PreparedWorker:
        """#290: start it if stopped, check its hardening, harden it again after a restart, then
        prepare the run without root. Every failure ends the attempt; none deletes it."""
        try:
            prepared = await self._bounded(
                handle, "reused Sandbox", self._reused_steps(handle, attempt)
            )
            if not isinstance(prepared, PreparedWorker) or prepared.attempt != attempt:
                raise HardeningFailedError(
                    attempt.attempt_id, (), "prepare_reused did not return this attempt"
                )
        except SandboxRunError as exc:
            if exc.failure_reason != "timed_out":
                self._mark(AttemptState.FAILED, exc.failure_reason)
                await self._cleanup_quietly(handle)
            raise
        except HardeningFailedError:
            self._mark(AttemptState.HARDENING_FAILED, "hardening_failed")
            await self._cleanup_quietly(handle)
            raise
        except Exception:
            self._mark(AttemptState.FAILED, "prepare_worker_error")
            await self._cleanup_quietly(handle)
            raise
        return prepared

    async def _reused_steps(self, handle: TargetHandle, attempt: WorkerAttempt) -> PreparedWorker:
        box, prep = self._box, self._prepare
        assert box is not None and box.hardening is not None and handle.sandbox_id is not None
        check = getattr(prep, "check_reused", None)
        harden = getattr(prep, "harden", None)
        prepare = getattr(prep, "prepare_reused", None)
        if not (callable(check) and callable(harden) and callable(prepare)):
            raise SandboxRunError(
                "reuse_unsupported", "this install's hardening cannot check a reused Sandbox"
            )
        sid = handle.sandbox_id
        hardening = box.hardening
        if self._join:
            return await self._join_steps(sid, attempt, check, prepare, hardening)
        try:
            # Stopped (a Stop, the 24 h cap, or anyone's call): start it again
            restarted = await self._ensure_running(sid, box.name)
            info = await self._client.get(sid)
            restarted = restarted or info is None or info.updated_at != (
                hardening.platform_updated_at
            )
            if not restarted:
                state = await check(self._client, attempt, hardening)
                if state == "drifted":
                    # Another PartyFact version hardened it and sudo is gone: only a restart
                    # (which resets everything but the home) lets the current one be installed
                    await self._client.stop(sid)
                    await self._wait_state(sid, SandboxState.STOPPED)
                    await self._client.start(sid)
                restarted = state != "intact"
            if restarted:
                hardening = await self._harden_again(sid, attempt, harden, hardening)
            return await prepare(self._client, attempt, hardening)
        except HardeningFailedError as exc:
            self._guardrails_failed(attempt, exc)
            raise

    def _guardrails_failed(self, attempt: WorkerAttempt, exc: HardeningFailedError) -> None:
        """The box's guardrails could not be confirmed: PartyFact stops running in it, unless
        that was a Sandbox API hiccup."""
        if not isinstance(exc.__cause__, SandboxClientError):
            self.box_retire = (
                reusable.STATUS_FAILED,
                f"Its guardrails could not be confirmed before run {attempt.run_id} "
                f"({exc.detail or 'hardening_failed'}), so PartyFact no longer runs in it",
            )
            self._changed()

    async def _join_steps(
        self, sid: str, attempt: WorkerAttempt, check: Any, prepare: Any, hardening: Hardening
    ) -> PreparedWorker:
        """#315: other runs work in it, so it is never started, restarted or hardened again
        here; one that stopped, restarted or drifted since the dispatch fails this run."""
        info = await self._client.get(sid)
        if info is None:
            self._retire(reusable.STATUS_RETIRED, reusable.GONE)
        unchanged = (
            info.state is SandboxState.RUNNING
            and info.updated_at == hardening.platform_updated_at
        )
        try:
            state = await check(self._client, attempt, hardening) if unchanged else "restarted"
        except HardeningFailedError as exc:
            # Changed guardrails with sudo gone, not a Sandbox API hiccup: unconfirmed
            self.box_unconfirmed = unchanged and not isinstance(exc.__cause__, SandboxClientError)
            self._guardrails_failed(attempt, exc)
            raise
        if state != "intact":
            # Another boot, or sudo back, though the platform says it did not stop: the runs in
            # it work in an unhardened Sandbox. A drift (a redeploy since the dispatch) is not
            # that: open chats keep the guardrails they started with.
            if unchanged and state == "restarted":
                self.box_unconfirmed = True
                self._changed()
            raise SandboxRunError(
                "shared_sandbox_changed",
                f"Sandbox {sid} stopped, restarted or changed as this run joined it. Retry it: "
                "the next run gets a Sandbox of its own, or hardens this one again once it is "
                "empty",
            )
        try:
            return await prepare(self._client, attempt, hardening, join=True)
        except HardeningFailedError as exc:
            self._guardrails_failed(attempt, exc)
            raise

    async def _harden_again(
        self, sid: str, attempt: WorkerAttempt, harden: Any, hardening: Hardening
    ) -> Hardening:
        """#290, owner decision: a restart reset everything but the home and gave sudo back, so
        run the same root bootstrap again. Nothing here reads or runs from the home: absolute
        paths, the recorded warehouse id, and first the reset, which ends what the image's boot
        started (its `ug configure` read the home) and clears Python's user site. The accepted
        residual: that boot ran before PartyFact, with sudo."""
        reset = await self._client.exec(sid, reused_reset_argv("start"), timeout_seconds=40)
        if reset.exit_code != 0 or reset.stdout.strip() != "PF_OK":
            raise HardeningFailedError(
                attempt.attempt_id, (), f"reset before hardening again: {reset.stdout[:200]}"
            )
        if self.omni:
            await ug_upgrade(self._client, sid, sleep=self._sleep, monotonic=self._monotonic)
        assert self._box is not None
        new = await harden(
            self._client,
            shared_attempt(self._box, workspace_host=self._host, owner_workspace_user=self._owner),
            warehouse_id=hardening.warehouse_id,
        )
        info = await self._client.get(sid)
        if info is None or info.state is not SandboxState.RUNNING or not info.updated_at:
            raise SandboxRunError("reusable_sandbox_stopped", "it stopped while it was hardened")
        new = dataclasses.replace(new, platform_updated_at=info.updated_at)
        self.box_hardening = new
        self._changed()
        return new

    async def _ensure_running(self, sandbox_id: str, name: str) -> bool:
        """Start a stopped reusable Sandbox again (its home kept); True when it was started."""
        info = await self._client.get(sandbox_id)
        if info is None:
            self._retire(reusable.STATUS_RETIRED, reusable.GONE)
        if info.state is SandboxState.RUNNING:
            return False
        if info.state is SandboxState.FAILED:
            raise SandboxRunError(
                "reusable_sandbox_failed", f"Sandbox {name} is in a failed state and cannot start"
            )
        if info.state is SandboxState.PROVISIONING:
            await self._wait_state(sandbox_id, SandboxState.RUNNING)
            return True
        if info.state is SandboxState.STOPPING:
            await self._wait_state(sandbox_id, SandboxState.STOPPED)
        await self._client.start(sandbox_id)
        return True

    async def _wait_state(self, sandbox_id: str, want: SandboxState) -> None:
        """Poll until the Sandbox is ``want``; the attempt budget (``_bounded``) ends a hang."""
        while True:
            info = await self._client.get(sandbox_id)
            if info is None:
                self._retire(reusable.STATUS_RETIRED, reusable.GONE)
            if info.state is want:
                return
            await self._sleep(REUSED_STATE_POLL_SECONDS)

    def _retire(self, status: str, reason: str) -> NoReturn:
        self.box_retire = (status, reason)
        self._changed()
        raise SandboxRunError("reusable_sandbox_retired", reason)

    async def _ug_upgrade(self, sandbox_id: str) -> None:
        """``ug upgrade`` as ``sandbox-agent``, before the hardening removes ``sudo`` (#199)."""
        await ug_upgrade(self._client, sandbox_id, sleep=self._sleep, monotonic=self._monotonic)

    async def _launch(
        self, handle: TargetHandle, prepared: PreparedWorker, run_bundle_dir: Path
    ) -> None:
        assert handle.sandbox_id is not None and self._clone_url and self._base_sha
        sid = handle.sandbox_id
        work = f"{WORK_ROOT}/{handle.run_id}"
        manifest = json.loads((run_bundle_dir / "manifest.json").read_text(encoding="utf-8"))
        instr_name = str(manifest.get("instructions_file") or "instructions.md")
        instr_path = run_bundle_dir / Path(instr_name).name
        prompt = instr_path.read_text(encoding="utf-8") if instr_path.is_file() else ""
        if len(prompt.encode()) > MAX_PROMPT_BYTES:
            raise SandboxRunError(
                "launch_failed", f"instructions are too large ({len(prompt.encode())} bytes)"
            )
        manifest["harness_argv"] = agent_argv(prepared, prompt)
        branch = str(manifest["branch"])
        resume_uploads, wip_args = await self._resume_inputs(work, prepared, manifest, prompt)
        mode_args: list[str] = []
        if self.omni:
            assert self.attempt is not None
            host_id = omni.new_host_id()
            manifest["omni"] = {
                "workspace_host": self._host,
                "workspace_id": self._workspace_id,
                "host_id": host_id,
                # #315: unique per host: a host that takes another's name takes its row (#311)
                "host_name": omni.host_name(sid, host_id),
                # #332: the args the session opens with, which the wrapper stores again with
                # `--resume <claude session id>` after the first reply
                "launch_args": omni.launch_args(_own_skills_plugin(prepared)),
            }
            manifest["chat"] = {"max_seconds": CHAT_MAX_SECONDS}  # #313
            self.attempt.omni_host_id = host_id
            mode_args = [*(wip_args or ["", ""]), "omni"]
        uploads: list[tuple[str, bytes, int]] = [
            *resume_uploads,
            (f"{work}/bundle/manifest.json", json.dumps(manifest).encode(), 0o644),
            (f"{work}/codaf_wrapper.py", _WRAPPER_PATH.read_bytes(), 0o644),
            (f"{work}/launch.sh", LAUNCH_SCRIPT, 0o755),
        ]
        if instr_path.is_file():
            uploads.append((f"{work}/bundle/{instr_path.name}", instr_path.read_bytes(), 0o644))
        for remote, data, mode in uploads:
            await self._client.upload(sid, remote, data, mode=mode)
        res = await self._client.exec(
            sid,
            [
                "sh",
                "-c",
                _NOHUP_SNIPPET,
                "pf-launch",
                f"{work}/launch.log",
                "sh",
                f"{work}/launch.sh",
                self._clone_url,
                self._base_sha,
                branch,
                self.run_folder(handle.run_id),
                f"{work}/repo",
                f"{work}/bundle/manifest.json",
                f"{work}/codaf_wrapper.py",
                *(mode_args or wip_args),
            ],
            timeout_seconds=30,
        )
        pid = res.stdout.strip()
        if res.exit_code != 0 or not _PID_RE.match(pid):
            raise SandboxRunError("launch_failed", f"launcher did not start (exit {res.exit_code})")
        self._pid = pid

    async def _resume_inputs(
        self, work: str, prepared: PreparedWorker, manifest: dict[str, Any], prompt: str
    ) -> tuple[list[tuple[str, bytes, int]], list[str]]:
        """wip.bundle and the session snapshot from the previous attempt's run folder (§9.5).

        Both are agent-written: the bundle only seeds the branch (BundleChecker still checks
        the result), and the snapshot only goes back to the same agent. Claude (``--resume``)
        and Codex (``exec resume``) resume their session (both verified live, #191); without a
        usable snapshot the agent restarts from wip.bundle with the full instructions, which
        carry the prior attempt's summary and the owner's decisions. ``manifest`` is updated in
        place.
        """
        plan = self._resume
        if plan is None:
            return [], []
        if not _WIP_BRANCH_RE.match(plan.parent_branch):
            raise SandboxRunError("resume_failed", "unexpected previous-attempt branch name")
        parent = self.run_folder(plan.parent_run_id)
        uploads: list[tuple[str, bytes, int]] = []
        wip_args: list[str] = []
        try:
            wip = await self._reader.read_file(
                f"{parent}/wip.bundle", max_bytes=RESULT_BUNDLE_MAX_BYTES
            )
        except SandboxFileTooLargeError as exc:
            raise SandboxRunError("resume_failed", f"wip.bundle: {exc}") from exc
        if wip:
            uploads.append((f"{work}/resume/wip.bundle", wip, 0o644))
            wip_args = [f"{work}/resume/wip.bundle", plan.parent_branch]
        if plan.session_id is None:
            return uploads, wip_args
        try:
            meta = await self._reader.read_file(
                f"{parent}/session.json", max_bytes=SESSION_META_MAX_BYTES
            )
            session = await self._reader.read_file(
                f"{parent}/session.jsonl", max_bytes=SESSION_SNAPSHOT_MAX_BYTES
            )
        except (SandboxFileTooLargeError, SandboxClientError) as exc:
            logger.warning("No session snapshot for %s: %s", plan.parent_run_id, exc)
            return uploads, wip_args
        rel = session_meta(meta, prepared.attempt.harness, plan.session_id)
        prompt_text = approvals.resume_prompt(plan)
        argv = resume_argv(prepared, plan.session_id, prompt_text)
        if rel is None or not session or argv is None:
            return uploads, wip_args
        if len(prompt_text.encode()) > MAX_PROMPT_BYTES:  # one argv item (128 KiB Linux cap)
            return uploads, wip_args
        uploads.append((f"{work}/resume/session.jsonl", session, 0o644))
        manifest["resume"] = {
            "harness": prepared.attempt.harness.value,
            "session_id": plan.session_id,
            "session_file": f"{work}/resume/session.jsonl",
            "relative_path": rel,
        }
        manifest["fallback_argv"] = manifest["harness_argv"]  # used if the restore fails
        manifest["harness_argv"] = argv
        return uploads, wip_args

    async def _worker_alive(self, sandbox_id: str) -> bool:
        info = await self._client.get(sandbox_id)
        if info is None or info.state is not SandboxState.RUNNING:
            return False
        if self._pid is None:
            return False
        try:
            res = await self._client.exec(sandbox_id, ["kill", "-0", self._pid], timeout_seconds=15)
        except (SandboxNotRunningError, SandboxNotFoundError):
            return False
        return res.exit_code == 0

    async def _wait_for_result(self, handle: TargetHandle, run_folder: str) -> None:
        """Done when result.json exists **and** the worker has exited (result.json is last), or
        when it opened the chat (#313): then the wrapper lives on, watching the session."""
        assert handle.sandbox_id is not None
        result_path = f"{run_folder}/result.json"
        errors = 0
        dead_reads = 0
        while True:
            try:
                alive = await self._worker_alive(handle.sandbox_id)
                present = await self._reader.read_file(result_path, max_bytes=RESULT_JSON_MAX_BYTES)
                if alive and self.omni and present and _opens_chat(present):
                    assert self.attempt is not None
                    self.chat_open = True
                    # The attempt's result, but not its end: the Sandbox goes on as the chat
                    self.attempt.state = AttemptState.RESULT_READY
                    self.attempt.result_at = _now()
                    self._changed()
                    return
                if not alive:
                    if present:
                        self._mark(AttemptState.RESULT_READY)
                        return
                    # The Workspace API can show the wrapper's last write a poll late (#217
                    # live: one omni attempt was marked lost 43 s in), so read once more.
                    dead_reads += 1
                    if dead_reads >= 2:
                        await self._log_launch_tail(handle)
                        self._mark(AttemptState.LOST, "exited_without_result")
                        raise SandboxRunError(
                            "exited_without_result",
                            "the worker stopped without writing result.json",
                        )
                else:
                    dead_reads = 0
                errors = 0
            except CredentialUnavailableError:
                # Signed out mid-run: the agent keeps going on the Sandbox's own credential.
                logger.info("Secure-code credential unavailable while polling %s", handle.run_id)
            except SandboxFileTooLargeError as exc:
                self._mark(AttemptState.FAILED, "result_too_large")
                raise SandboxRunError("result_too_large", str(exc)) from exc
            except SandboxClientError as exc:
                errors += 1
                logger.warning("Poll of %s failed (%d): %s", handle.run_id, errors, exc)
                if errors >= MAX_CONSECUTIVE_POLL_ERRORS:
                    self._mark(AttemptState.LOST, "poll_failed")
                    raise SandboxRunError(
                        "poll_failed", f"run folder polling failed: {exc}"
                    ) from exc
            if self._remaining() <= 0:
                self._mark(AttemptState.TIMED_OUT, "timed_out")
                raise SandboxRunError(
                    "timed_out", "the worker did not finish before the wall-clock limit"
                )
            await self._sleep(self._poll_interval)

    async def _log_launch_tail(self, handle: TargetHandle) -> None:
        """Keep the end of a lost attempt's ``launch.log`` (the wrapper's own output) in the app
        log: the Sandbox, and the log with it, is deleted next. Best effort, 4 KiB."""
        assert handle.sandbox_id is not None
        log = f"{WORK_ROOT}/{handle.run_id}/launch.log"
        try:
            res = await self._client.exec(
                handle.sandbox_id, ("tail", "-c", "4096", log), timeout_seconds=15
            )
        except Exception as exc:  # noqa: BLE001 - diagnostics only
            logger.warning("Lost attempt %s: launch.log unreadable (%s)", handle.run_id,
                           type(exc).__name__)
            return
        tail = _TOKEN_SHAPES.sub("[redacted]", res.stdout or "")
        logger.warning("Lost attempt %s: launch.log tail:\n%s", handle.run_id, tail)

    async def _open_omni_session(self, handle: TargetHandle) -> None:
        """#253: once the wrapper's host is online, the app opens the attempt's session on the
        owner's credential, records its id as the run's link, and hands it to the wrapper.

        The agent holds the owner's identity too (the Sandbox token) and knows its host id, so
        any id read back from the Sandbox could be a decoy (#217); this one never was. The
        wrapper reads the handoff before it posts the task, so before any agent turn. A wrapper
        that ended first (no hardening, a failed clone, its handoff timeout) leaves its
        result.json to the poll. Sandbox and sign-in hiccups are tolerated as in the poll.
        """
        record, sessions = self.attempt, self._omni_sessions
        assert record is not None and record.omni_host_id is not None and sessions is not None
        assert handle.sandbox_id is not None
        host_id = record.omni_host_id
        work = f"{WORK_ROOT}/{handle.run_id}"
        errors = 0
        try:
            while not await sessions.host_online(host_id):
                try:
                    if not await self._worker_alive(handle.sandbox_id):
                        return
                    errors = 0
                except CredentialUnavailableError:
                    logger.info("Secure-code credential unavailable while %s starts", handle.run_id)
                except SandboxClientError as exc:
                    errors += 1
                    logger.warning("Poll of %s failed (%d): %s", handle.run_id, errors, exc)
                    if errors >= MAX_CONSECUTIVE_POLL_ERRORS:
                        raise SandboxRunError(
                            "poll_failed", f"Sandbox polling failed: {exc}"
                        ) from exc
                await self._sleep(OMNI_POLL_SECONDS)
            plugin = _own_skills_plugin(self._prepared)
            extra = {"plugin_dir": plugin} if plugin else {}
            session_id = await sessions.open_session(
                host_id=host_id, workspace=f"{work}/repo", title=f"PartyFact run {handle.run_id}",
                **extra,  # #315: a joined run's own skills
            )
        except omni.OmniSessionError as exc:
            raise SandboxRunError(exc.failure_reason, str(exc)) from None
        record.omni_session_id = session_id
        self._changed()  # the run's link: the Floor shows the session live from now
        handoff = json.dumps({"host_id": host_id, "session_id": session_id}).encode()
        await self._client.upload(
            handle.sandbox_id, f"{work}/bundle/{omni.SESSION_HANDOFF_FILE}", handoff, mode=0o644
        )

    async def poll(self, handle: TargetHandle) -> TargetStatus:
        # The start task does the remote polling; the worker only asks whether it is still busy.
        return TargetStatus(alive=not self._finished, exit_code=None)

    async def stream(self, handle: TargetHandle) -> AsyncIterator[str]:
        # No live stream in v1: agent events land in the run folder's events.jsonl.
        return
        yield  # pragma: no cover

    async def download_artifacts(self, handle: TargetHandle, dest_dir: Path) -> RunArtifacts:
        if self.attempt is None:
            raise SandboxRunError("not_created", "download before create")
        if dest_dir.is_symlink():
            raise SandboxRunError("unsafe_destination", f"{dest_dir} is a symlink")
        dest_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        out = dest_dir / self.attempt.attempt_id
        out.mkdir(mode=0o700)  # fresh per attempt: O_EXCL below never meets an old file
        folder = self.run_folder(handle.run_id)
        written: dict[str, Path] = {}
        for name, cap, required in RUN_FOLDER_FILES:
            try:
                data = await self._reader.read_file(f"{folder}/{name}", max_bytes=cap)
            except (SandboxFileTooLargeError, SandboxClientError) as exc:
                if required:
                    raise SandboxRunError("result_rejected", f"{name}: {exc}") from exc
                logger.warning("Skipping run-folder file %s for %s: %s", name, handle.run_id, exc)
                continue
            if data is not None:
                written[name] = _write_new_file(out, name, data)
        return RunArtifacts(
            result_json_path=written.get("result.json"),
            bundle_path=written.get("result.bundle"),
            events_path=written.get("events.jsonl"),
            input_request_path=written.get("input_request.json"),
            report_json_path=written.get("report.json"),
            hook_events_path=written.get("hook_events.jsonl"),
            approval_requests_path=written.get("approval_requests.jsonl"),
        )

    async def store_evidence(
        self, handle: TargetHandle, files: Iterable[tuple[str, bytes]]
    ) -> str | None:
        """Copy the app-built evidence pack into ``<run folder>/evidence/`` (#181).

        Returns the folder, or None when the reader cannot write. The copy is for the owner to
        find in the workspace; the app serves the pack from Lakebase, never from here.
        """
        write = getattr(self._reader, "write_file", None)
        if write is None:
            return None
        folder = f"{self.run_folder(handle.run_id)}/evidence"
        for name, data in files:
            await write(f"{folder}/{name}", data)
        return folder

    async def cancel(self, handle: TargetHandle) -> None:
        if self.attempt is not None and self.attempt.state not in _ENDED_STATES:
            self._mark(AttemptState.CANCELLED, "cancelled")
        await self.cleanup(handle)

    async def cleanup(self, handle: TargetHandle) -> None:
        if not handle.sandbox_id:
            return
        if self._box is not None:
            await self._end_in_reused(handle.sandbox_id, handle.run_id)
            return
        await self._client.delete(handle.sandbox_id)
        if self.attempt is not None:
            now = _now()
            self.attempt.deleted_at = self.attempt.deleted_at or now
            self.attempt.ended_at = self.attempt.ended_at or now

    async def _end_in_reused(self, sandbox_id: str, run_id: str) -> None:
        """#290: a reusable Sandbox is never deleted. The attempt ends and its host stops: every
        process of the run (the Omni host included) is ended. #315: only the run's own while
        other runs are in it; the last one's end also ends everything else and clears Python's
        user site, so the next boot starts clean. Best effort: the next run's prepare does both
        again once it is empty."""
        host_id = self.attempt.omni_host_id if self.attempt is not None else None
        try:
            info = await self._client.get(sandbox_id)
            if info is not None and info.state is SandboxState.RUNNING:
                if self._peers is not None:
                    await self._peers.end_run(self._client, sandbox_id, run_id, host_id)
                else:  # nobody to ask who else is in it: never every process
                    await self._client.exec(sandbox_id, run_end_argv(run_id, host_id),
                                            timeout_seconds=30)
        except Exception as exc:  # noqa: BLE001 - the next run's prepare resets it again
            logger.warning("Could not end the run in Sandbox %s (%s)", sandbox_id,
                           type(exc).__name__)
        if self.attempt is not None:
            self.attempt.ended_at = self.attempt.ended_at or _now()


@dataclass(frozen=True, slots=True)
class ReapResult:
    """``deleted``: removed now; ``gone``: already absent; ``skipped``: kept (and why)."""

    deleted: tuple[str, ...] = ()
    gone: tuple[str, ...] = ()
    skipped: tuple[tuple[str, str], ...] = ()


class SandboxDispatcher:
    """The ``target_resolver`` slot: ``(target_name, factory) -> SandboxTarget | None`` + reaper."""

    def __init__(
        self,
        *,
        client: SandboxClient,
        credentials: CredentialProvider,
        prepare_worker: PrepareWorker | None,
        run_folder_reader: RunFolderReader,
        workspace_host: str,
        owner_workspace_user: str,
        poll_interval_seconds: float = DEFAULT_POLL_INTERVAL_SECONDS,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        worker_mode: str = "headless",
        workspace_id: str | None = None,
        omni_sessions: omni.OmniSessions | None = None,
    ) -> None:
        self.client = client
        self.credentials = credentials
        self.worker_mode = worker_mode
        self.workspace_id = workspace_id
        # #253: the app opens each omni attempt's session on the owner's credential
        if omni_sessions is None and worker_mode == "omni" and workspace_id:
            omni_sessions = omni.OmniSessions(workspace_host, workspace_id, credentials)
        self.omni_sessions = omni_sessions
        self.prepare_worker = prepare_worker
        self.run_folder_reader = run_folder_reader
        self.workspace_host = workspace_host
        self.owner_workspace_user = owner_workspace_user
        self._poll_interval = poll_interval_seconds
        self._sleep = sleep

    def __call__(self, target_name: str, factory_cfg: dict[str, Any]) -> SandboxTarget | None:
        if target_name != "sandbox":
            return None
        cfg = _factory_config(factory_cfg)
        minutes = cfg.get("wall_clock_limit_minutes") or DEFAULT_WALL_CLOCK_SECONDS // 60
        harness = str(cfg.get("harness") or AgentHarness.CLAUDE.value)
        if harness not in AGENT_BINARIES:
            harness = AgentHarness.CLAUDE.value
        raw_track = cfg.get("track")
        known = {t.value for t in Track}
        track = Track(raw_track) if isinstance(raw_track, str) and raw_track in known else None
        return SandboxTarget(
            client=self.client,
            credentials=self.credentials,
            prepare_worker=self.prepare_worker,
            run_folder_reader=self.run_folder_reader,
            workspace_host=self.workspace_host,
            owner_workspace_user=self.owner_workspace_user,
            harness=harness,
            repo=str(cfg.get("repo") or ""),
            track=track,
            wall_clock_limit_seconds=int(minutes) * 60,
            poll_interval_seconds=self._poll_interval,
            sleep=self._sleep,
            worker_mode=self.worker_mode,
            workspace_id=self.workspace_id,
            omni_sessions=self.omni_sessions,
        )

    async def create_reusable(self, box: ReusableBox) -> Hardening:
        """#290: create the owner's reusable ``box`` (persistence on, under its recorded id) and
        run the same root bootstrap and hardening as a run Sandbox, once.

        Secure-code only, like every run. A Sandbox already under that id means an earlier try
        was cut off (an app restart), and nothing then proves what ran in it: that fails, and the
        owner deletes it. The boot it was hardened on is recorded (the platform's update_time,
        read last; the kernel's boot id), so a restart is seen before any later run.
        """
        if self.credentials.kind is not CredentialKind.SECURE_CODE:
            raise SecureCodeSignInRequiredError(f"credential is {self.credentials.kind.value}")
        if not await self.credentials.is_available():
            raise SecureCodeSignInRequiredError("secure-code credential unavailable")
        prepare = require_prepare_worker(self.prepare_worker)
        harden = getattr(prepare, "harden", None)
        if not callable(harden):
            raise SandboxRunError(
                "reuse_unsupported", "this install's hardening cannot make a reusable Sandbox"
            )
        sid = box.sandbox_id
        try:
            if await self.client.get(sid) is not None:
                raise SandboxRunError(
                    "creation_interrupted",
                    "creating it was cut off (the app restarted). Delete it and create another",
                )
            await self.client.create(
                SandboxSpec(
                    name=box.name,
                    idle_timeout_seconds=REUSABLE_IDLE_TIMEOUT_SECONDS,
                    persistence_enabled=True,
                    sandbox_id=sid,
                )
            )
        except CredentialUnavailableError as exc:
            raise SecureCodeSignInRequiredError(exc.reason) from exc
        if self.worker_mode == "omni":
            await ug_upgrade(self.client, sid, sleep=self._sleep, monotonic=time.monotonic)
        attempt = shared_attempt(
            box,
            workspace_host=self.workspace_host,
            owner_workspace_user=self.owner_workspace_user,
        )
        hardening = await harden(self.client, attempt)
        info = await self.client.get(sid)
        if info is None or info.state is not SandboxState.RUNNING or not info.updated_at:
            raise SandboxRunError("reusable_sandbox_stopped", "it stopped while it was hardened")
        return dataclasses.replace(hardening, platform_updated_at=info.updated_at)

    async def reap(self, recorded_sandbox_ids: Iterable[str]) -> ReapResult:
        """Delete orphaned run Sandboxes among ``recorded_sandbox_ids``, and nothing else.

        The caller passes only ids this install recorded in ``codaf.sandbox_attempts`` and no
        live run is using (or older than 24 h). Each id is still re-checked here: a Sandbox whose
        name is not ``pf-run-*`` is never deleted. The reaper runs only on the secure-code
        credential (spec §6.4); signed out it does nothing.
        """
        ids = list(dict.fromkeys(i for i in recorded_sandbox_ids if i))
        if not ids:
            return ReapResult()
        policy = self.credentials.policy
        if not policy.reaper_enabled or not await self.credentials.is_available():
            return ReapResult(skipped=tuple((i, "credential_unavailable") for i in ids))
        deleted: list[str] = []
        gone: list[str] = []
        skipped: list[tuple[str, str]] = []
        for sandbox_id in ids:
            try:
                info = await self.client.get(sandbox_id)
                if info is None:
                    gone.append(sandbox_id)
                    continue
                if not is_reapable_sandbox_name(info.name):
                    skipped.append((sandbox_id, "not_a_run_sandbox"))
                    continue
                await self.client.delete(sandbox_id)
                deleted.append(sandbox_id)
            except Exception as exc:  # one failure must not stop the sweep
                logger.warning("Reaper could not handle Sandbox %s: %s", sandbox_id, exc)
                skipped.append((sandbox_id, type(exc).__name__))
        return ReapResult(deleted=tuple(deleted), gone=tuple(gone), skipped=tuple(skipped))


def build_sandbox_dispatcher(
    *,
    workspace_host: str,
    broker: CredentialBroker,
    owner_workspace_user: str,
    client: SandboxClient | None = None,
    prepare_worker: PrepareWorker | None = None,
    worker_mode: str = "headless",
    workspace_id: str | None = None,
) -> SandboxDispatcher:
    """A dispatcher over the secure-code broker; builds an ``SdkSandboxClient`` if none given."""
    credentials = BrokerCredentialProvider(broker)
    return SandboxDispatcher(
        client=client
        or SdkSandboxClient(workspace_host=workspace_host, credential_provider=credentials),
        credentials=credentials,
        prepare_worker=prepare_worker,
        run_folder_reader=WorkspaceRunFolderReader(
            workspace_host=workspace_host, credential_provider=credentials
        ),
        workspace_host=workspace_host,
        owner_workspace_user=owner_workspace_user,
        worker_mode=worker_mode,
        workspace_id=workspace_id,
    )


def build_default_target_resolver(
    *,
    workspace_host: str,
    broker: CredentialBroker,
    owner_workspace_user: str,
    default_idle_timeout_minutes: int = 260,
) -> SandboxDispatcher:
    """``runtime``'s default ``target_resolver`` factory: the SDK dispatcher with no hardening.

    With an empty ``prepare_worker`` slot every launch fails closed before a Sandbox exists.
    ``default_idle_timeout_minutes`` is kept for the call signature; idle now follows the
    factory wall clock (spec §7.1).
    """
    del default_idle_timeout_minutes
    return build_sandbox_dispatcher(
        workspace_host=workspace_host, broker=broker, owner_workspace_user=owner_workspace_user
    )


# --- Component provider (#137 hook) -----------------------------------------------------------


def _require_broker(ctx: ComponentContext) -> CredentialBroker:
    if ctx.broker is None:  # the broker slot is always built first
        raise ValueError("codaf.execution.sandbox needs ComponentContext.broker")
    return ctx.broker


def build_sandbox_client(ctx: ComponentContext) -> SdkSandboxClient:
    """``sandbox_client`` slot: the SDK client over the secure-code credential."""
    return SdkSandboxClient(
        workspace_host=ctx.workspace_host,
        credential_provider=BrokerCredentialProvider(_require_broker(ctx)),
    )


def build_target_resolver(ctx: ComponentContext) -> SandboxDispatcher:
    """``target_resolver`` slot: the dispatcher over ``ctx.sandbox_client`` + ``prepare_worker``,
    in the install's ``CODAF_WORKER_MODE`` (#217)."""
    return build_sandbox_dispatcher(
        workspace_host=ctx.workspace_host,
        broker=_require_broker(ctx),
        owner_workspace_user=ctx.owner_workspace_user,
        client=ctx.sandbox_client,
        prepare_worker=ctx.prepare_worker,
        worker_mode=str(getattr(ctx.settings, "worker_mode", "headless")),
        workspace_id=getattr(ctx.settings, "workspace_id", None),
    )


def register_components(registry: ComponentRegistry) -> None:
    """Register this module's slots. A slot someone already overrode (e.g. a test) keeps theirs."""
    for slot, factory in (
        (SLOT_SANDBOX_CLIENT, build_sandbox_client),
        (SLOT_TARGET_RESOLVER, build_target_resolver),
    ):
        if not registry.is_overridden(slot):
            registry.register(slot, factory)
