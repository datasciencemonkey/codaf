"""SandboxClient: the one seam between PartyFact and Databricks Sandboxes (spec §7, §15).

Issue 5 implements it over the Databricks Python SDK (``w.sandbox.*``); tests use
``codaf.interfaces.fake_sandbox.InMemorySandboxClient``. Nothing else talks to Sandboxes.

Contract (every implementation, real or fake):

* **Naming.** Run Sandboxes are named ``run_sandbox_name(run_id)`` = ``pf-run-<run_id>``.
  Developer spikes use ``pf-spike-*``. ``SandboxSpec`` refuses any other name. The reaper may
  delete only names for which ``is_reapable_sandbox_name`` is True (``pf-run-*``), and only
  Sandboxes this app created.
* **Persistence off.** ``SandboxSpec.persistence_enabled`` is always False and the
  implementation must send it explicitly (``StorageSpec(persistence_enabled=False)``): the
  platform default is True (verified).
* **Identity.** An implementation is built over a ``CredentialProvider`` and asks it for a
  fresh access token on every call. It never caches the token past one call, never writes it
  into the Sandbox (env, files, argv) and never logs it. The Sandbox's own credential comes
  from the platform and carries the creator token's scopes (verified).
* **create** returns once the Sandbox is RUNNING (≈1 s, verified), with the idle timeout from
  the spec applied.
* **exec** is the short synchronous call (``execute_command_sync``), hard-capped by the
  platform at ~45 s and 512 KiB of output: ``timeout_seconds`` must be in
  ``1..EXEC_SYNC_MAX_SECONDS`` and output beyond the limit is cut with ``truncated=True``.
  Children survive the timeout, so long work must use ``exec_stream`` or ``nohup`` + polling.
* **exec_stream** is the uncapped streaming call (``execute_command``, the
  ``databricks-sdk[sandbox]`` gRPC extra). It yields STDOUT/STDERR lines (no trailing newline)
  and ends with exactly one EXIT event carrying the exit code.
* **argv, not shell strings.** Commands are argv sequences. An implementation whose backend
  takes a string must join with ``shlex.join``; never interpolate untrusted text into a shell.
* **Files.** ``remote_path`` is absolute and normalized (``validate_remote_path``). ``download``
  takes a mandatory ``max_bytes`` and raises ``SandboxFileTooLargeError`` beyond it: everything
  read from a Sandbox is hostile input (§7.5). Run results are read from the run folder
  (``/Workspace/Users/<u>/.partyfact/runs/<run_id>/``), not through this client.
* **State.** ``exec``, ``exec_stream``, ``upload`` and ``download`` need a RUNNING Sandbox and
  raise ``SandboxNotRunningError`` otherwise (e.g. STOPPED after the inactivity timeout);
  ``get``, ``list_sandboxes`` and ``delete`` work in any state.
* **delete** is idempotent: deleting an unknown or already-deleted Sandbox succeeds. After
  delete, ``get`` returns None and ``list_sandboxes`` omits it; every other call raises
  ``SandboxNotFoundError``.
* **Reaper ownership.** A ``pf-run-*`` name is necessary, not sufficient: the reaper deletes
  only Sandboxes whose ``sandbox_id`` this install recorded in Lakebase when it created them
  (the dispatcher persists the id right after ``create``). Another install, or a developer,
  may use the same identity in the same workspace.
* **aclose** releases the client's transports; ``bootstrap_runtime`` calls it on shutdown.
"""

from __future__ import annotations

import posixpath
import re
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol, runtime_checkable

from codaf.interfaces.credentials import SANDBOX_RUNTIME_CAP_SECONDS, CredentialKind

RUN_SANDBOX_PREFIX = "pf-run-"
SPIKE_SANDBOX_PREFIX = "pf-spike-"
EXEC_SYNC_MAX_SECONDS = 45
EXEC_SYNC_OUTPUT_LIMIT_BYTES = 512 * 1024
MAX_IDLE_TIMEOUT_SECONDS = SANDBOX_RUNTIME_CAP_SECONDS

_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,99}$")


def run_sandbox_name(run_id: str) -> str:
    """``pf-run-<run_id>``; ``run_id`` must be 1–100 chars of ``[A-Za-z0-9_-]``."""
    if not _ID_RE.match(run_id):
        raise ValueError(f"unsafe run_id for a Sandbox name: {run_id!r}")
    return f"{RUN_SANDBOX_PREFIX}{run_id}"


def is_reapable_sandbox_name(name: str) -> bool:
    """True only for ``pf-run-*``: the reaper never touches ``pf-spike-*`` or anything else."""
    return name.startswith(RUN_SANDBOX_PREFIX) and bool(
        _ID_RE.match(name[len(RUN_SANDBOX_PREFIX) :])
    )


def validate_remote_path(path: str) -> str:
    """Return ``path`` if it is absolute, normalized POSIX with no NUL; else ValueError."""
    if not path or "\x00" in path or not path.startswith("/"):
        raise ValueError(f"remote path must be absolute: {path!r}")
    if posixpath.normpath(path) != path or path.startswith("//"):
        raise ValueError(f"remote path must be normalized (no '.', '..', '//'): {path!r}")
    return path


def validate_argv(argv: Sequence[str]) -> tuple[str, ...]:
    """Return ``argv`` as a tuple if it is a non-empty sequence of non-empty NUL-free strings."""
    if isinstance(argv, str | bytes):
        raise TypeError("argv must be a sequence of strings, not a shell string")
    items = tuple(argv)
    if not items or not items[0]:
        raise ValueError("argv must be non-empty with a non-empty program")
    for item in items:
        if not isinstance(item, str):
            raise TypeError(f"argv items must be str, got {type(item).__name__}")
        if "\x00" in item:
            raise ValueError("argv items must not contain NUL")
    return items


def validate_exec_timeout(timeout_seconds: float) -> float:
    """Return ``timeout_seconds`` if within ``(0, EXEC_SYNC_MAX_SECONDS]``; else ValueError."""
    if not 0 < timeout_seconds <= EXEC_SYNC_MAX_SECONDS:
        raise ValueError(
            f"exec timeout must be in (0, {EXEC_SYNC_MAX_SECONDS}] s; use exec_stream for "
            "long work"
        )
    return timeout_seconds


class SandboxState(StrEnum):
    """Normalized Sandbox lifecycle state (deleted Sandboxes are not returned at all)."""

    PROVISIONING = "PROVISIONING"
    RUNNING = "RUNNING"
    STOPPED = "STOPPED"
    FAILED = "FAILED"


@dataclass(frozen=True, slots=True)
class SandboxSpec:
    """What to create. Validated on construction so no caller can build a bad request."""

    name: str
    idle_timeout_seconds: int
    persistence_enabled: bool = False

    def __post_init__(self) -> None:
        if self.persistence_enabled:
            raise ValueError("PartyFact Sandboxes always run with persistence off")
        prefixes = (RUN_SANDBOX_PREFIX, SPIKE_SANDBOX_PREFIX)
        prefix = next((p for p in prefixes if self.name.startswith(p)), None)
        if prefix is None or not _ID_RE.match(self.name[len(prefix) :]):
            raise ValueError(f"Sandbox name must be pf-run-<id> or pf-spike-<id>: {self.name!r}")
        if isinstance(self.idle_timeout_seconds, bool) or not isinstance(
            self.idle_timeout_seconds, int
        ):
            raise TypeError("idle_timeout_seconds must be an int")
        if not 0 < self.idle_timeout_seconds <= MAX_IDLE_TIMEOUT_SECONDS:
            raise ValueError(
                f"idle_timeout_seconds must be in (0, {MAX_IDLE_TIMEOUT_SECONDS}]: "
                f"{self.idle_timeout_seconds}"
            )


@dataclass(frozen=True, slots=True)
class SandboxInfo:
    """A live Sandbox as seen by the client. ``created_with`` is the creator credential kind."""

    sandbox_id: str
    name: str
    state: SandboxState
    idle_timeout_seconds: int
    created_at: float
    created_with: CredentialKind | None = None


@dataclass(frozen=True, slots=True)
class ExecResult:
    """Result of a synchronous ``exec``. ``truncated`` means output hit the 512 KiB limit."""

    exit_code: int
    stdout: str
    stderr: str
    truncated: bool = False


class ExecEventKind(StrEnum):
    STDOUT = "stdout"
    STDERR = "stderr"
    EXIT = "exit"


@dataclass(frozen=True, slots=True)
class ExecEvent:
    """One streamed event: an output line (``data``), or the final EXIT (``exit_code``)."""

    kind: ExecEventKind
    data: str = ""
    exit_code: int | None = None


class SandboxClientError(RuntimeError):
    """Base error for Sandbox operations. Messages never include tokens."""


class SandboxNotFoundError(SandboxClientError):
    """The Sandbox does not exist or was deleted."""


class SandboxNotRunningError(SandboxClientError):
    """The Sandbox exists but is not RUNNING (stopped, failed or still provisioning)."""


class SandboxFileNotFoundError(SandboxClientError, FileNotFoundError):
    """The remote file does not exist."""


class SandboxFileTooLargeError(SandboxClientError):
    """A download exceeded its ``max_bytes`` cap."""


@runtime_checkable
class SandboxClient(Protocol):
    """Create/exec/stream/upload/download/delete Databricks Sandboxes. See module docstring."""

    async def create(self, spec: SandboxSpec) -> SandboxInfo:
        """Create a Sandbox and return it RUNNING, persistence off, idle timeout applied."""
        ...

    async def get(self, sandbox_id: str) -> SandboxInfo | None:
        """The Sandbox, or None when unknown or deleted."""
        ...

    async def list_sandboxes(self, *, name_prefix: str) -> list[SandboxInfo]:
        """Live Sandboxes whose name starts with the (non-empty) ``name_prefix``."""
        ...

    async def exec(
        self,
        sandbox_id: str,
        argv: Sequence[str],
        *,
        timeout_seconds: float = EXEC_SYNC_MAX_SECONDS,
        cwd: str | None = None,
    ) -> ExecResult:
        """Short synchronous command (≤45 s, 512 KiB output). Runs as ``sandbox-agent``."""
        ...

    def exec_stream(
        self, sandbox_id: str, argv: Sequence[str], *, cwd: str | None = None
    ) -> AsyncIterator[ExecEvent]:
        """Uncapped streaming command: output lines, then exactly one EXIT event."""
        ...

    async def upload(
        self, sandbox_id: str, remote_path: str, data: bytes, *, mode: int = 0o644
    ) -> None:
        """Write ``data`` to ``remote_path`` (parents created) with permission ``mode``."""
        ...

    async def download(self, sandbox_id: str, remote_path: str, *, max_bytes: int) -> bytes:
        """Read a file, refusing more than ``max_bytes`` (> 0). Treat the bytes as hostile."""
        ...

    async def delete(self, sandbox_id: str) -> None:
        """Delete the Sandbox. Idempotent."""
        ...

    async def aclose(self) -> None:
        """Release transports. Idempotent; called once at runtime shutdown."""
        ...
