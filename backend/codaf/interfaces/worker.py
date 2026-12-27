"""``prepare_worker``: harden a fresh Sandbox before the agent starts (spec §9.0, §7.3).

Issue 6 implements ``PrepareWorker`` (``execution/worker_bootstrap/**``) and registers it in the
``prepare_worker`` component slot. Issue 5's dispatcher **calls** it and never hardens itself.

Division of work:

* The dispatcher (issue 5) creates the Sandbox (``SandboxClient.create``), builds a
  ``WorkerAttempt``, awaits ``prepare_worker(sandbox_client, attempt)`` exactly once, then
  launches ``PreparedWorker.agent_binary`` as ``sandbox-agent``. On ``HardeningFailedError``
  it marks the attempt ``failed`` with reason ``hardening_failed`` and deletes the Sandbox.
* **Fail closed.** The dispatcher gets the slot's object through ``require_prepare_worker``,
  which raises ``WorkerHardeningUnavailableError`` when the slot is empty (None, today's
  default). An agent is never launched on a Sandbox that did not go through
  ``prepare_worker``.
* ``prepare_worker`` (issue 6) never creates or deletes Sandboxes and never launches the agent.

What ``prepare_worker`` does, in order (§9.0):

1. Upload ``BOOTSTRAP_SCRIPT_PATH``. It installs **only PartyFact's own fixed files** (settings,
   hook scripts, rules). No input from the run plan, the repo or the agent ever runs as root;
   repo dependencies are installed later by the agent in user space. The partner skills (also
   fixed files, #181) are unpacked after preflight as ``sandbox-agent``, never as root.
2. Start it with ``nohup sudo …`` (``exec`` stops at ~45 s) and poll for
   ``BOOTSTRAP_SENTINEL_PATH``, whose content must equal ``attempt.attempt_id``. The script:
   writes the Claude drop-in ``CLAUDE_MANAGED_SETTINGS_DROPIN`` (hooks,
   ``allowManagedHooksOnly: true``, OTel env; a drop-in because the image's ``claude`` shim
   rewrites ``managed-settings.json``); writes hooks to ``HOOKS_DIR`` and
   ``attempt.approved_command_hashes`` to ``APPROVED_COMMANDS_PATH``; writes Codex enforcement to
   ``CODEX_REQUIREMENTS_PATH`` and ``CODEX_RULES_PATH``; sets files ``0644 root:root`` (scripts
   ``0755``) in ``0755 root:root`` dirs; removes ``sandbox-agent`` from the root and docker
   groups and deletes ``/etc/sudoers.d/sandbox-agent``; writes the sentinel last.
3. Preflight as ``sandbox-agent``: every ``REQUIRED_PREFLIGHT_CHECKS`` entry must pass, checked
   through ``ensure_preflight_passed``; any failure (or a missing sentinel) raises
   ``HardeningFailedError``.

``PreparedWorker`` is a shape guard: it cannot be constructed unless every required check is
present and passed and the agent binary is the raw binary for the attempt's harness. It does
not prove the checks were run; that is ``prepare_worker``'s obligation. Hooks are defense in
depth, not a security boundary (§9).
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol, runtime_checkable

from codaf.interfaces.sandbox import SandboxClient
from codaf.skills.partner import Track

# Owner decision 2026-12-19: block at >= 0.9; flag (warn, do not block) at 0.8 <= score < 0.9.
INJECTION_BLOCK_THRESHOLD = 0.9
INJECTION_FLAG_THRESHOLD = 0.8

WORKER_USER = "sandbox-agent"
PARTYFACT_ROOT = "/opt/partyfact"
BOOTSTRAP_SCRIPT_PATH = f"{PARTYFACT_ROOT}/bootstrap.sh"
BOOTSTRAP_SENTINEL_PATH = f"{PARTYFACT_ROOT}/bootstrap.done"
HOOKS_DIR = f"{PARTYFACT_ROOT}/hooks"
APPROVED_COMMANDS_PATH = f"{PARTYFACT_ROOT}/approved.json"
CLAUDE_MANAGED_SETTINGS_DROPIN = "/etc/claude-code/managed-settings.d/50-partyfact.json"
CODEX_REQUIREMENTS_PATH = "/etc/codex/requirements.toml"
CODEX_RULES_PATH = "/etc/codex/rules/partyfact.rules"  # Unverified on Codex 0.178 (§9.0 step 4)
# #217: the root-owned claude launcher an Omnigent host runs. Its directory comes first on the
# host's PATH, and the host pins it as OMNIGENT_CLAUDE_PATH (without the pin, Omnigent puts an
# agent-writable per-terminal dir first on claude's PATH; live, #199).
PARTYFACT_BIN_DIR = f"{PARTYFACT_ROOT}/bin"
CLAUDE_LAUNCHER_PATH = f"{PARTYFACT_BIN_DIR}/claude"
OMNI_HOST_PATH = f"{PARTYFACT_BIN_DIR}:/usr/local/bin:/usr/bin:/bin"  # every entry root-owned
# #239: headless claude loads no user settings (`--setting-sources=`), and so no skills from
# ~/.claude/skills either. The preparer exposes that dir as this plugin (`skills` is a symlink to
# it), which claude loads with `--plugin-dir`; its skills are named `partyfact-skills:<name>`.
# Not under ~/.partyfact: that is a pf-judge repo root (`files.REPO_ROOTS`, matched as a
# substring of shell commands), where reads are judged as repo content and fail closed.
SKILLS_PLUGIN_HOME_RELATIVE = ".pf-skills-plugin"
SKILLS_PLUGIN_NAME = "partyfact-skills"
CLAUDE_SKILLS_PLUGIN_DIR = f"/home/{WORKER_USER}/{SKILLS_PLUGIN_HOME_RELATIVE}"
# #315: a run that joins a shared Sandbox gets its own skills plugin (``skills/`` in it), so no
# run changes the skills of another active run. Not under ~/.partyfact either (see above).
RUN_SKILLS_PLUGINS_RELATIVE = ".pf-skills-runs"

_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,99}$")
_USER_RE = re.compile(r"^[A-Za-z0-9@._+-]{1,255}$")


def run_skills_plugin_dir(run_id: str) -> str:
    """#315: the skills plugin of a run that joined a shared Sandbox."""
    if not _ID_RE.fullmatch(run_id):
        raise ValueError(f"unsafe run_id for a skills dir: {run_id!r}")
    return f"/home/{WORKER_USER}/{RUN_SKILLS_PLUGINS_RELATIVE}/{run_id}"


class AgentHarness(StrEnum):
    """The coding agent a run uses (``FactoryConfig.harness``)."""

    CLAUDE = "claude"
    CODEX = "codex"


AGENT_BINARIES: dict[AgentHarness, str] = {
    # Raw binaries, never the image shims or ``ug`` (§7.3, verified).
    AgentHarness.CLAUDE: "/usr/local/libexec/claude",
    AgentHarness.CODEX: "/usr/local/libexec/codex-package/bin/codex",
}


_RUN_FOLDER_RE = re.compile(r"^/Workspace/Users/(?P<user>[^/]+)/\.partyfact/runs/(?P<run>[^/]+)$")


def run_folder_path(workspace_user: str, run_id: str) -> str:
    """``/Workspace/Users/<user>/.partyfact/runs/<run_id>`` (§7.5), with both parts validated."""
    if not _USER_RE.match(workspace_user) or workspace_user in {".", ".."}:
        raise ValueError(f"unsafe workspace user for a run folder: {workspace_user!r}")
    if not _ID_RE.match(run_id):
        raise ValueError(f"unsafe run_id for a run folder: {run_id!r}")
    return f"/Workspace/Users/{workspace_user}/.partyfact/runs/{run_id}"


class PreflightCheckName(StrEnum):
    """The §9.0 preflight checks, each run as ``sandbox-agent`` after the sentinel appears."""

    SUDO_DENIED = "sudo_denied"  # `sudo -n true` fails
    NO_ROOT_OR_DOCKER_GROUP = "no_root_or_docker_group"  # `id -Gn` shows neither
    DOCKER_SOCKET_INACCESSIBLE = "docker_socket_inaccessible"  # /var/run/docker.sock
    CLAUDE_DROPIN_NOT_WRITABLE = "claude_dropin_not_writable"  # test write: permission denied
    CODEX_REQUIREMENTS_NOT_WRITABLE = "codex_requirements_not_writable"  # same


REQUIRED_PREFLIGHT_CHECKS: frozenset[PreflightCheckName] = frozenset(PreflightCheckName)


@dataclass(frozen=True, slots=True)
class PreflightCheck:
    """One preflight outcome. ``detail`` is short diagnostic text, never a token."""

    name: PreflightCheckName
    passed: bool
    detail: str = ""


@dataclass(frozen=True, slots=True)
class ApprovedCommand:
    """One owner-approved denied call (§9.5, #191): pf-guard's ``approval_subject`` text."""

    tool: str
    command: str

    def __post_init__(self) -> None:
        if not isinstance(self.tool, str) or not isinstance(self.command, str):
            raise ValueError("an approved command is a (tool, command) pair of strings")

    @property
    def sha256(self) -> str:
        """The only hash pf-guard matches: sha256 over the exact UTF-8 text."""
        return hashlib.sha256(self.command.encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class WorkerAttempt:
    """Everything ``prepare_worker`` needs for one attempt on one fresh Sandbox.

    ``approved_commands`` are the calls the owner approved for this attempt only (§9.5, #191).
    ``approved_command_hashes`` is derived from their texts, so no caller can hand the bootstrap
    a hash without the text the owner saw; ``prepare_worker`` re-assesses each text and fails
    the attempt if one is never approvable.
    ``track`` (the factory's validation track, #181) picks the partner skills ``prepare_worker``
    uploads; None uploads all 18 (#334: a chat run on a repo with no tracked factory has none).
    """

    run_id: str
    attempt_id: str
    sandbox_id: str
    harness: AgentHarness
    workspace_host: str
    run_folder: str
    approved_commands: tuple[ApprovedCommand, ...] = ()
    track: Track | None = None
    # #290: the one bootstrap of a reusable Sandbox, whose root config then serves every run in
    # it (its hooks log into each run's own folder, ``pf_common.log_folder``)
    shared_sandbox: bool = False

    @property
    def approved_command_hashes(self) -> frozenset[str]:
        return frozenset(c.sha256 for c in self.approved_commands)

    def __post_init__(self) -> None:
        for name in ("run_id", "attempt_id"):
            if not _ID_RE.match(getattr(self, name)):
                raise ValueError(f"unsafe {name}: {getattr(self, name)!r}")
        if not self.sandbox_id:
            raise ValueError("sandbox_id is required")
        object.__setattr__(self, "harness", AgentHarness(self.harness))
        if self.track is not None:
            object.__setattr__(self, "track", Track(self.track))
        if not self.workspace_host.startswith("https://"):
            raise ValueError("workspace_host must be an https:// URL")
        match = _RUN_FOLDER_RE.match(self.run_folder)
        if match is None or self.run_folder != run_folder_path(match["user"], self.run_id):
            raise ValueError(f"run_folder must be run_folder_path(<user>, {self.run_id!r})")
        commands = tuple(self.approved_commands)
        if not all(isinstance(c, ApprovedCommand) for c in commands):
            raise ValueError("approved_commands must be ApprovedCommand values")
        object.__setattr__(self, "approved_commands", commands)


class HardeningFailedError(RuntimeError):
    """The Sandbox could not be proven hardened; the attempt fails as ``hardening_failed``."""

    failure_reason = "hardening_failed"

    def __init__(
        self, attempt_id: str, checks: Iterable[PreflightCheck] = (), detail: str = ""
    ) -> None:
        self.attempt_id = attempt_id
        self.checks = tuple(checks)
        self.detail = detail
        seen = {c.name for c in self.checks}
        self.failed: tuple[PreflightCheckName, ...] = tuple(
            [c.name for c in self.checks if not c.passed]
            + sorted(REQUIRED_PREFLIGHT_CHECKS - seen)
        )
        names = ", ".join(n.value for n in self.failed) or "none"
        suffix = f": {detail}" if detail else ""
        super().__init__(f"attempt {attempt_id}: hardening_failed (checks: {names}){suffix}")


def _preflight_problem(checks: tuple[PreflightCheck, ...]) -> str | None:
    names = [c.name for c in checks]
    if len(names) != len(set(names)):
        return "duplicate preflight checks"
    if set(names) != REQUIRED_PREFLIGHT_CHECKS:
        return "preflight checks missing"
    if not all(c.passed for c in checks):
        return "preflight checks failed"
    return None


def ensure_preflight_passed(
    attempt: WorkerAttempt, checks: Iterable[PreflightCheck]
) -> tuple[PreflightCheck, ...]:
    """Return ``checks`` if each required check is present once and passed; else raise."""
    result = tuple(checks)
    problem = _preflight_problem(result)
    if problem is not None:
        raise HardeningFailedError(attempt.attempt_id, result, problem)
    return result


@dataclass(frozen=True, slots=True)
class PreparedWorker:
    """Proof that ``attempt``'s Sandbox passed bootstrap + preflight and is ready to launch."""

    attempt: WorkerAttempt
    preflight: tuple[PreflightCheck, ...]
    agent_binary: str
    run_as_user: str = WORKER_USER
    # Where claude loads the worker skills from (``--plugin-dir``): the Sandbox's own, or the
    # run's own when it joined a shared Sandbox (#315)
    skills_plugin_dir: str = CLAUDE_SKILLS_PLUGIN_DIR

    def __post_init__(self) -> None:
        object.__setattr__(self, "preflight", tuple(self.preflight))
        if self.skills_plugin_dir not in {
            CLAUDE_SKILLS_PLUGIN_DIR, run_skills_plugin_dir(self.attempt.run_id)
        }:
            raise ValueError("skills_plugin_dir must be the Sandbox's or this run's own")
        problem = _preflight_problem(self.preflight)
        if problem is not None:
            raise ValueError(f"PreparedWorker requires a passed preflight: {problem}")
        if self.agent_binary != AGENT_BINARIES[self.attempt.harness]:
            raise ValueError(
                f"agent_binary must be {AGENT_BINARIES[self.attempt.harness]} for "
                f"{self.attempt.harness.value}"
            )
        if self.run_as_user != WORKER_USER:
            raise ValueError(f"agents run only as {WORKER_USER}")


@runtime_checkable
class PrepareWorker(Protocol):
    """The ``prepare_worker`` slot: ``await prepare_worker(sandbox_client, attempt)``."""

    async def __call__(
        self, sandbox_client: SandboxClient, attempt: WorkerAttempt
    ) -> PreparedWorker:
        """Bootstrap and preflight ``attempt.sandbox_id``; raise ``HardeningFailedError``."""
        ...


class WorkerHardeningUnavailableError(RuntimeError):
    """No ``prepare_worker`` is registered, so no agent may be launched."""


def require_prepare_worker(prepare_worker: PrepareWorker | None) -> PrepareWorker:
    """Return the ``prepare_worker`` slot's object, or fail closed when the slot is empty."""
    if prepare_worker is None:
        raise WorkerHardeningUnavailableError(
            "no prepare_worker is registered (codaf.execution.worker_bootstrap); refusing to "
            "launch an agent on an unhardened Sandbox"
        )
    return prepare_worker
