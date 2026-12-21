"""In-memory ``SandboxClient`` for tests (spec §15). No network, no processes, no tokens kept.

It enforces the same contract as the real client (validated specs, argv and paths, the 45 s
exec cap, output truncation, ``max_bytes`` on download, idempotent delete, one credential
request per call) so code tested against it behaves the same against the SDK client.

Commands are scripted with ``add_exec_handler``: each handler gets the ``ExecCall`` and returns
an ``ExecResult`` or None to pass; the first non-None wins, else the call succeeds with no
output. ``exec_stream`` replays the same result as lines followed by one EXIT event.
"""

from __future__ import annotations

import itertools
import time
from collections.abc import AsyncIterator, Callable, Sequence
from dataclasses import dataclass, field, replace

from codaf.interfaces.credentials import CredentialProvider
from codaf.interfaces.sandbox import (
    EXEC_SYNC_MAX_SECONDS,
    EXEC_SYNC_OUTPUT_LIMIT_BYTES,
    ExecEvent,
    ExecEventKind,
    ExecResult,
    SandboxFileNotFoundError,
    SandboxFileTooLargeError,
    SandboxInfo,
    SandboxNotFoundError,
    SandboxNotRunningError,
    SandboxSpec,
    SandboxState,
    refuse_reusable_delete,
    require_reusable,
    validate_argv,
    validate_exec_timeout,
    validate_remote_path,
)


@dataclass(frozen=True, slots=True)
class ExecCall:
    """One recorded command: which Sandbox, the argv, the cwd, and whether it was streamed."""

    sandbox_id: str
    argv: tuple[str, ...]
    cwd: str | None
    streamed: bool


ExecHandler = Callable[[ExecCall], ExecResult | None]


@dataclass
class _FakeSandbox:
    info: SandboxInfo
    files: dict[str, tuple[bytes, int]] = field(default_factory=dict)


def _truncate(text: str, limit: int) -> tuple[str, bool]:
    raw = text.encode()
    if len(raw) <= limit:
        return text, False
    return raw[:limit].decode(errors="ignore"), True


class InMemorySandboxClient:
    """Deterministic ``SandboxClient`` fake. Inspect ``exec_calls`` and ``token_requests``."""

    def __init__(
        self,
        *,
        credential_provider: CredentialProvider | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._provider = credential_provider
        self._clock = clock
        self._ids = itertools.count(1)
        self._ticks = itertools.count(1)  # the platform's update_time: changes on stop and start
        self._sandboxes: dict[str, _FakeSandbox] = {}
        self._handlers: list[ExecHandler] = []
        self.exec_calls: list[ExecCall] = []
        self.stops: list[str] = []
        self.starts: list[str] = []
        self.deleted_reusable: list[str] = []
        self.token_requests = 0
        self.closed = False

    # --- test helpers ----------------------------------------------------------------------

    def add_exec_handler(self, handler: ExecHandler) -> None:
        """Script command results; handlers are consulted in registration order."""
        self._handlers.append(handler)

    def list_all(self) -> list[SandboxInfo]:
        """Every live Sandbox, regardless of name."""
        return [s.info for s in self._sandboxes.values()]

    def file_mode(self, sandbox_id: str, remote_path: str) -> int:
        """Permission bits recorded by ``upload`` for ``remote_path``."""
        return self._live(sandbox_id).files[validate_remote_path(remote_path)][1]

    def set_state(self, sandbox_id: str, state: SandboxState) -> None:
        """Simulate a platform state change (e.g. STOPPED after the idle timeout)."""
        box = self._live(sandbox_id)
        box.info = replace(box.info, state=state)

    # --- internals -------------------------------------------------------------------------

    async def _authorize(self) -> None:
        if self._provider is not None:
            self.token_requests += 1
            await self._provider.access_token()

    def _live(self, sandbox_id: str) -> _FakeSandbox:
        box = self._sandboxes.get(sandbox_id)
        if box is None:
            raise SandboxNotFoundError(f"sandbox {sandbox_id!r} not found")
        return box

    def _running(self, sandbox_id: str) -> _FakeSandbox:
        box = self._live(sandbox_id)
        if box.info.state is not SandboxState.RUNNING:
            raise SandboxNotRunningError(f"sandbox {sandbox_id!r} is {box.info.state.value}")
        return box

    def _run(self, call: ExecCall) -> ExecResult:
        self.exec_calls.append(call)
        for handler in self._handlers:
            result = handler(call)
            if result is not None:
                return result
        return ExecResult(exit_code=0, stdout="", stderr="")

    # --- SandboxClient ---------------------------------------------------------------------

    async def create(self, spec: SandboxSpec) -> SandboxInfo:
        await self._authorize()
        sandbox_id = spec.sandbox_id or f"fake-sbx-{next(self._ids)}"
        info = SandboxInfo(
            sandbox_id=sandbox_id,
            name=spec.name,
            state=SandboxState.RUNNING,
            idle_timeout_seconds=spec.idle_timeout_seconds,
            created_at=self._clock(),
            created_with=self._provider.kind if self._provider is not None else None,
            updated_at=f"t{next(self._ticks)}",
        )
        self._sandboxes[sandbox_id] = _FakeSandbox(info=info)
        return info

    async def get(self, sandbox_id: str) -> SandboxInfo | None:
        await self._authorize()
        box = self._sandboxes.get(sandbox_id)
        return box.info if box is not None else None

    async def list_sandboxes(self, *, name_prefix: str) -> list[SandboxInfo]:
        if not name_prefix:
            raise ValueError("name_prefix is required")
        await self._authorize()
        return [s.info for s in self._sandboxes.values() if s.info.name.startswith(name_prefix)]

    async def exec(
        self,
        sandbox_id: str,
        argv: Sequence[str],
        *,
        timeout_seconds: float = EXEC_SYNC_MAX_SECONDS,
        cwd: str | None = None,
    ) -> ExecResult:
        items = validate_argv(argv)
        validate_exec_timeout(timeout_seconds)
        if cwd is not None:
            validate_remote_path(cwd)
        await self._authorize()
        self._running(sandbox_id)
        result = self._run(ExecCall(sandbox_id, items, cwd, False))
        stdout, cut_out = _truncate(result.stdout, EXEC_SYNC_OUTPUT_LIMIT_BYTES)
        stderr, cut_err = _truncate(result.stderr, EXEC_SYNC_OUTPUT_LIMIT_BYTES)
        return ExecResult(
            exit_code=result.exit_code,
            stdout=stdout,
            stderr=stderr,
            truncated=result.truncated or cut_out or cut_err,
        )

    async def exec_stream(
        self, sandbox_id: str, argv: Sequence[str], *, cwd: str | None = None
    ) -> AsyncIterator[ExecEvent]:
        items = validate_argv(argv)
        if cwd is not None:
            validate_remote_path(cwd)
        await self._authorize()
        self._running(sandbox_id)
        result = self._run(ExecCall(sandbox_id, items, cwd, True))
        for line in result.stdout.splitlines():
            yield ExecEvent(ExecEventKind.STDOUT, line)
        for line in result.stderr.splitlines():
            yield ExecEvent(ExecEventKind.STDERR, line)
        yield ExecEvent(ExecEventKind.EXIT, exit_code=result.exit_code)

    async def upload(
        self, sandbox_id: str, remote_path: str, data: bytes, *, mode: int = 0o644
    ) -> None:
        path = validate_remote_path(remote_path)
        await self._authorize()
        self._running(sandbox_id).files[path] = (bytes(data), mode)

    async def download(self, sandbox_id: str, remote_path: str, *, max_bytes: int) -> bytes:
        path = validate_remote_path(remote_path)
        if max_bytes <= 0:
            raise ValueError("max_bytes must be > 0")
        await self._authorize()
        entry = self._running(sandbox_id).files.get(path)
        if entry is None:
            raise SandboxFileNotFoundError(f"{path} not found in sandbox {sandbox_id!r}")
        if len(entry[0]) > max_bytes:
            raise SandboxFileTooLargeError(f"{path} exceeds {max_bytes} bytes")
        return entry[0]

    async def delete(self, sandbox_id: str) -> None:
        refuse_reusable_delete(sandbox_id)
        await self._authorize()
        self._sandboxes.pop(sandbox_id, None)

    async def delete_reusable(self, sandbox_id: str) -> None:
        require_reusable(sandbox_id)
        await self._authorize()
        self._sandboxes.pop(sandbox_id, None)
        self.deleted_reusable.append(sandbox_id)

    async def stop(self, sandbox_id: str) -> None:
        """Stops at once. Like the platform (verified, #290), ``start`` then keeps only the
        uploaded files under ``/home/``; exec handlers model the rest (root reset, sudo back)."""
        await self._authorize()
        box = self._live(sandbox_id)
        box.info = replace(box.info, state=SandboxState.STOPPED, updated_at=f"t{next(self._ticks)}")
        self.stops.append(sandbox_id)

    async def start(self, sandbox_id: str) -> SandboxInfo:
        await self._authorize()
        box = self._live(sandbox_id)
        if box.info.state is not SandboxState.RUNNING:
            box.files = {p: f for p, f in box.files.items() if p.startswith("/home/")}
            box.info = replace(box.info, state=SandboxState.RUNNING,
                               updated_at=f"t{next(self._ticks)}")
            self.starts.append(sandbox_id)
        return box.info

    async def aclose(self) -> None:
        self.closed = True
