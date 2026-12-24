"""Databricks Python SDK implementations behind PartyFact's Sandbox seams (spec §7, #139).

* ``SdkSandboxClient`` implements ``codaf.interfaces.sandbox.SandboxClient`` over
  ``WorkspaceClient.sandbox`` (``databricks-sdk[sandbox]``; ``execute_command`` streams over the
  gRPC extra).
* ``WorkspaceRunFolderReader`` reads run results from the Workspace run folder
  (``/Workspace/Users/<u>/.partyfact/runs/<id>/``, spec §7.5) over the Workspace API.

Both ask their ``CredentialProvider`` for a fresh access token on **every** call and build a
short-lived SDK client from it. The token is never stored on ``self``, never logged and never
sent into the Sandbox; error messages are built from the exception type and a redacted message.
The SDK is synchronous (``requests``/gRPC), so each call runs in a worker thread.
"""

from __future__ import annotations

import asyncio
import io
import re
import secrets
import threading
import time
from collections.abc import AsyncIterator, Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, timedelta
from typing import Any, Literal, Protocol, TypeVar

from codaf.interfaces.credentials import CredentialProvider, CredentialUnavailableError
from codaf.interfaces.sandbox import (
    EXEC_SYNC_MAX_SECONDS,
    EXEC_SYNC_OUTPUT_LIMIT_BYTES,
    ExecEvent,
    ExecEventKind,
    ExecResult,
    SandboxClientError,
    SandboxFileNotFoundError,
    SandboxFileTooLargeError,
    SandboxInfo,
    SandboxNotFoundError,
    SandboxNotRunningError,
    SandboxSpec,
    SandboxState,
    is_reusable_sandbox_name,
    refuse_reusable_delete,
    require_reusable,
    validate_argv,
    validate_exec_timeout,
    validate_remote_path,
)

T = TypeVar("T")

SandboxApiFactory = Callable[[str], Any]
"""``token -> w.sandbox``-like object. The default builds a fresh ``WorkspaceClient``."""

WorkspaceApiFactory = Callable[[str], Any]
"""``token -> w.workspace``-like object. The default builds a fresh ``WorkspaceClient``."""

EXIT_TIMED_OUT = 124
EXIT_FAILED_TO_START = 127

REACHABILITY_MAX_AGE_SECONDS = 300.0
"""How long the last Sandbox call answers "are Sandboxes reachable?" before a probe (#163)."""
REACHABILITY_PROBE_TIMEOUT_SECONDS = 4.0

_CWD_SCRIPT = 'cd -- "$1" || exit 125; shift; exec "$@"'
_SANDBOX_ID_BAD_CHARS = re.compile(r"[^a-z0-9-]+")


def _workspace_client(host: str, token: str) -> Any:
    # Imported lazily: building the provider at boot must stay cheap and offline.
    from databricks.sdk import WorkspaceClient

    # ``auth_type="pat"`` pins bearer-token auth so ambient env credentials (the app service
    # principal's client id/secret) can never be mixed in or win.
    return WorkspaceClient(host=host, token=token, auth_type="pat")


def default_sandbox_api_factory(host: str) -> SandboxApiFactory:
    return lambda token: _workspace_client(host, token).sandbox


def default_workspace_api_factory(host: str) -> WorkspaceApiFactory:
    return lambda token: _workspace_client(host, token).workspace


def _is_not_found(exc: BaseException) -> bool:
    from databricks.sdk.errors import NotFound

    return isinstance(exc, NotFound)


def _out_of_reach(exc: BaseException) -> bool:
    """Whether an SDK call's failure says the Sandboxes API is out of reach (#163).

    Transport failures (anything that is not an API error reply), identity refusals and
    server-side outages count. Any other API error (a bad request, a conflict on a stopping
    Sandbox) is an answer: the API is reachable, so the cached state is left alone.
    """
    from databricks.sdk import errors

    if not isinstance(exc, errors.DatabricksError):
        return True
    return isinstance(
        exc,
        (
            errors.PermissionDenied,
            errors.Unauthenticated,
            errors.NotImplemented,
            errors.InternalError,
            errors.TemporarilyUnavailable,
            errors.DeadlineExceeded,
        ),
    )


def _redact(text: str, token: str) -> str:
    return text.replace(token, "[redacted]") if token else text


def new_sandbox_id(name: str) -> str:
    """A platform-valid ``sandbox_id`` (``[a-z][a-z0-9-]*[a-z0-9]``, ≤ 63) derived from ``name``.

    ``pf-run-<run_id>`` is the display name; run ids may hold ``_`` and capitals, which the
    platform id grammar forbids, so the id is a slug of the name plus a random suffix (a retried
    create never collides with an earlier attempt's Sandbox).
    """
    slug = _SANDBOX_ID_BAD_CHARS.sub("-", name.lower()).strip("-")[:48].rstrip("-")
    if not slug or not slug[0].isalpha():
        slug = f"pf-{slug}".rstrip("-")
    return f"{slug}-{secrets.token_hex(5)}"


def _duration(seconds: float) -> Any:
    from google.protobuf.duration_pb2 import Duration

    value = Duration()
    value.FromTimedelta(timedelta(seconds=seconds))
    return value


def _cut(text: str, limit: int) -> tuple[str, bool]:
    raw = text.encode()
    if len(raw) <= limit:
        return text, False
    return raw[:limit].decode(errors="ignore"), True


def _state(sandbox: Any) -> SandboxState:
    from databricks.sdk.service.sandbox import SandboxState as SdkState

    raw = getattr(getattr(sandbox, "status", None), "state", None)
    if raw is SdkState.SANDBOX_STATE_RUNNING:
        return SandboxState.RUNNING
    if raw is SdkState.SANDBOX_STATE_STOPPING:
        return SandboxState.STOPPING
    if raw is SdkState.SANDBOX_STATE_STOPPED:
        return SandboxState.STOPPED
    if raw is SdkState.SANDBOX_STATE_PENDING or raw is None:
        return SandboxState.PROVISIONING
    return SandboxState.FAILED


def _resource(sandbox_id: str) -> str:
    if not sandbox_id or "/" in sandbox_id:
        raise SandboxNotFoundError(f"sandbox {sandbox_id!r} not found")
    return f"sandboxes/{sandbox_id}"


@dataclass(frozen=True, slots=True)
class SandboxReachability:
    """What the Sandboxes API last answered, for the Launch readout (#163).

    ``error`` is the SDK error's type name only (never its message, which may echo request
    detail). ``checked_at`` is epoch seconds.
    """

    state: Literal["reachable", "unreachable", "needs_sign_in"]
    checked_at: float | None = None
    error: str | None = None


_NEEDS_SIGN_IN = SandboxReachability(state="needs_sign_in")


class SdkSandboxClient:
    """``SandboxClient`` over ``w.sandbox.*``. See ``codaf.interfaces.sandbox`` for the contract.

    Every SDK call also records whether the Sandboxes API answered (``reachability``), so the
    Launch readout reuses real calls and probes only when the last one is stale.
    """

    def __init__(
        self,
        *,
        workspace_host: str,
        credential_provider: CredentialProvider,
        api_factory: SandboxApiFactory | None = None,
        create_timeout_seconds: float = 120.0,
        create_poll_interval_seconds: float = 1.0,
    ) -> None:
        self._host = workspace_host.rstrip("/")
        self._provider = credential_provider
        self._api_factory = api_factory or default_sandbox_api_factory(self._host)
        self._create_timeout = create_timeout_seconds
        self._create_poll = create_poll_interval_seconds
        self.closed = False
        self._last: SandboxReachability | None = None
        self._last_at = 0.0  # monotonic
        self._probe: asyncio.Task[SandboxReachability] | None = None

    @property
    def credential_provider(self) -> CredentialProvider:
        return self._provider

    # --- plumbing ------------------------------------------------------------------------------

    async def _call(
        self,
        op: str,
        fn: Callable[[Any], T],
        *,
        on_not_found: Callable[[], Exception] | None = None,
    ) -> T:
        """Run ``fn(api)`` in a thread with an API built from a fresh token.

        SDK ``NotFound`` becomes ``on_not_found()`` when given; every other SDK error becomes
        ``SandboxClientError`` with the token redacted and no exception chaining.
        """
        token = await self._provider.access_token()

        def run() -> T:
            return fn(self._api_factory(token))

        try:
            result = await asyncio.to_thread(run)
        except SandboxClientError:
            raise
        except Exception as exc:
            if on_not_found is not None and _is_not_found(exc):
                self._record(None)  # the API answered: that Sandbox is gone
                raise on_not_found() from None
            if _out_of_reach(exc):
                self._record(type(exc).__name__)
            message = _redact(str(exc), token)
            raise SandboxClientError(
                f"sandbox {op} failed: {type(exc).__name__}: {message}"
            ) from None
        self._record(None)
        return result

    # --- reachability (#163) -------------------------------------------------------------------

    def _record(self, error: str | None) -> None:
        self._last = SandboxReachability(
            state="unreachable" if error else "reachable", checked_at=time.time(), error=error
        )
        self._last_at = time.monotonic()

    async def _run_probe(self, timeout_seconds: float) -> SandboxReachability:
        # The token is fetched outside any deadline: it may be a single-use refresh at the IdP,
        # and cancelling that mid-flight would lose the rotated token (and the sign-in).
        try:
            token = await self._provider.access_token()
        except CredentialUnavailableError:
            if not await self._provider.is_available():
                return _NEEDS_SIGN_IN
            return SandboxReachability(
                state="unreachable", checked_at=time.time(), error="CredentialUnavailableError"
            )
        except Exception as exc:  # noqa: BLE001 - a stale read never awaits this task
            return SandboxReachability(
                state="unreachable", checked_at=time.time(), error=type(exc).__name__
            )

        def run() -> None:
            # One page of one Sandbox: a read, never a create
            next(iter(self._api_factory(token).list_sandboxes(page_size=1)), None)

        try:
            await asyncio.wait_for(asyncio.to_thread(run), timeout_seconds)
        except TimeoutError:
            self._record("TimeoutError")
        except Exception as exc:  # any failure to list is "could not list"; type name only
            self._record(type(exc).__name__)
        else:
            self._record(None)
        return self._last or SandboxReachability(state="unreachable", checked_at=time.time())

    async def reachability(
        self,
        *,
        max_age_seconds: float = REACHABILITY_MAX_AGE_SECONDS,
        timeout_seconds: float = REACHABILITY_PROBE_TIMEOUT_SECONDS,
    ) -> SandboxReachability:
        """Whether the Sandboxes API answers this install's secure-code identity.

        * Signed out: ``needs_sign_in`` and no call (v1 has no OBO Sandbox path), whatever is
          cached.
        * The last SDK call's outcome while it is at most ``max_age_seconds`` old.
        * Stale: the last outcome at once, while one background list probe (shared by every
          caller) refreshes it, so no page load waits for it.
        * Nothing yet: wait for that probe, at most ``timeout_seconds``. The probe itself is
          shielded and keeps going, so its answer is cached for the next read.
        """
        if not await self._provider.is_available():
            return _NEEDS_SIGN_IN
        last = self._last
        if last is not None and time.monotonic() - self._last_at <= max_age_seconds:
            return last
        if self._probe is None or self._probe.done():
            self._probe = asyncio.ensure_future(self._run_probe(timeout_seconds))
        if last is not None:
            return last
        try:
            return await asyncio.wait_for(asyncio.shield(self._probe), timeout_seconds)
        except TimeoutError:
            return SandboxReachability(
                state="unreachable", checked_at=time.time(), error="TimeoutError"
            )

    def _info(self, sandbox: Any, *, idle_timeout_seconds: int | None = None) -> SandboxInfo:
        spec = getattr(sandbox, "spec", None)
        idle = idle_timeout_seconds
        if idle is None:
            timeout = getattr(getattr(spec, "compute", None), "inactivity_timeout", None)
            idle = int(timeout.seconds) if timeout is not None else 0
        created = getattr(sandbox, "create_time", None)
        created_at = (
            created.ToDatetime(tzinfo=UTC).timestamp() if created is not None else time.time()
        )
        updated = getattr(sandbox, "update_time", None)
        return SandboxInfo(
            sandbox_id=str(sandbox.name or "").removeprefix("sandboxes/"),
            name=str(sandbox.display_name or ""),
            state=_state(sandbox),
            idle_timeout_seconds=idle,
            created_at=created_at,
            created_with=self._provider.kind,
            updated_at=updated.ToJsonString() if updated is not None else None,
        )

    async def _require_running(self, sandbox_id: str) -> None:
        info = await self.get(sandbox_id)
        if info is None:
            raise SandboxNotFoundError(f"sandbox {sandbox_id!r} not found")
        if info.state is not SandboxState.RUNNING:
            raise SandboxNotRunningError(f"sandbox {sandbox_id!r} is {info.state.value}")

    @staticmethod
    def _command(argv: tuple[str, ...], cwd: str | None) -> tuple[str, list[str]]:
        if cwd is None:
            return argv[0], list(argv[1:])
        # ``cwd`` travels as a positional parameter, never inside the script text.
        return "/bin/sh", ["-c", _CWD_SCRIPT, "pf-cwd", cwd, *argv]

    # --- SandboxClient -------------------------------------------------------------------------

    async def create(self, spec: SandboxSpec) -> SandboxInfo:
        from databricks.sdk.service import sandbox as sdk

        if not isinstance(spec, SandboxSpec):
            raise TypeError("create needs a SandboxSpec")
        sandbox_id = spec.sandbox_id or new_sandbox_id(spec.name)
        body = sdk.Sandbox(
            display_name=spec.name,
            spec=sdk.SandboxSpec(
                compute=sdk.ComputeSpec(inactivity_timeout=_duration(spec.idle_timeout_seconds)),
                # The platform default is persistence ON (verified): always send it. Only a
                # reusable Sandbox (#290) or a spike asks for True.
                storage=sdk.StorageSpec(persistence_enabled=spec.persistence_enabled),
            ),
        )
        try:
            # Inside the try: a create that errors after the platform accepted it (client
            # timeout, 5xx after commit) still leaves a Sandbox under our client-chosen id.
            await self._call("create", lambda api: api.create_sandbox(body, sandbox_id))
            info = await self._wait_running(spec, sandbox_id)
        except BaseException:
            # Never leave an unreturned (so unrecordable, so unreapable) Sandbox behind. A
            # reusable one (#290) was recorded under this id before it was created, so it stays
            # for its owner to delete: no PartyFact path deletes a reusable Sandbox by itself.
            if not is_reusable_sandbox_name(sandbox_id):
                try:
                    await self.delete(sandbox_id)
                except Exception:  # noqa: S110 - the original failure is what the caller needs
                    pass
            raise
        return info

    async def _wait_running(self, spec: SandboxSpec, sandbox_id: str) -> SandboxInfo:
        deadline = time.monotonic() + self._create_timeout
        state = SandboxState.PROVISIONING
        while True:
            current = await self.get(sandbox_id)
            state = current.state if current is not None else SandboxState.FAILED
            if current is not None and state is SandboxState.RUNNING:
                return SandboxInfo(
                    sandbox_id=current.sandbox_id,
                    name=spec.name,
                    state=state,
                    idle_timeout_seconds=spec.idle_timeout_seconds,
                    created_at=current.created_at,
                    created_with=self._provider.kind,
                )
            if state is not SandboxState.PROVISIONING or time.monotonic() >= deadline:
                break
            await asyncio.sleep(self._create_poll)
        raise SandboxClientError(
            f"sandbox {spec.name} did not reach RUNNING (last state {state.value}); deleted"
        )

    async def get(self, sandbox_id: str) -> SandboxInfo | None:
        try:
            name = _resource(sandbox_id)
            sandbox = await self._call(
                "get", lambda api: api.get_sandbox(name), on_not_found=SandboxNotFoundError
            )
        except SandboxNotFoundError:
            return None
        return self._info(sandbox)

    async def list_sandboxes(self, *, name_prefix: str) -> list[SandboxInfo]:
        if not name_prefix:
            raise ValueError("name_prefix is required")
        boxes = await self._call("list", lambda api: list(api.list_sandboxes(page_size=100)))
        return [self._info(b) for b in boxes if str(b.display_name or "").startswith(name_prefix)]

    async def exec(
        self,
        sandbox_id: str,
        argv: Sequence[str],
        *,
        timeout_seconds: float = EXEC_SYNC_MAX_SECONDS,
        cwd: str | None = None,
    ) -> ExecResult:
        from databricks.sdk.service.sandbox import ExecuteCommandStatus

        items = validate_argv(argv)
        validate_exec_timeout(timeout_seconds)
        if cwd is not None:
            validate_remote_path(cwd)
        await self._require_running(sandbox_id)
        name = _resource(sandbox_id)
        cmd, args = self._command(items, cwd)
        res = await self._call(
            "exec",
            lambda api: api.execute_command_sync(
                name, cmd, args=args, execution_timeout=_duration(timeout_seconds)
            ),
            on_not_found=lambda: SandboxNotFoundError(f"sandbox {sandbox_id!r} not found"),
        )
        stdout, cut_out = _cut(res.stdout or "", EXEC_SYNC_OUTPUT_LIMIT_BYTES)
        stderr, cut_err = _cut(res.stderr or "", EXEC_SYNC_OUTPUT_LIMIT_BYTES)
        code = res.exit_code
        if code is None:
            timed_out = res.status is ExecuteCommandStatus.EXECUTE_COMMAND_STATUS_TIMED_OUT
            code = EXIT_TIMED_OUT if timed_out else EXIT_FAILED_TO_START
        return ExecResult(
            exit_code=int(code),
            stdout=stdout,
            stderr=stderr,
            truncated=bool(res.truncated) or cut_out or cut_err,
        )

    async def exec_stream(
        self, sandbox_id: str, argv: Sequence[str], *, cwd: str | None = None
    ) -> AsyncIterator[ExecEvent]:
        items = validate_argv(argv)
        if cwd is not None:
            validate_remote_path(cwd)
        await self._require_running(sandbox_id)
        name = _resource(sandbox_id)
        cmd, args = self._command(items, cwd)
        proc = await self._call(
            "exec_stream",
            lambda api: api.execute_command(name, cmd, args=args),
            on_not_found=lambda: SandboxNotFoundError(f"sandbox {sandbox_id!r} not found"),
        )
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[tuple[ExecEventKind, str | None]] = asyncio.Queue()

        def pump(stream: Any, kind: ExecEventKind) -> None:
            try:
                for line in stream:
                    text = line.decode(errors="replace") if isinstance(line, bytes) else line
                    loop.call_soon_threadsafe(queue.put_nowait, (kind, text))
            except Exception:  # noqa: S110 - a broken stream ends the pump; wait() reports it
                pass
            finally:
                loop.call_soon_threadsafe(queue.put_nowait, (kind, None))

        for stream, kind in (
            (proc.stdout, ExecEventKind.STDOUT),
            (proc.stderr, ExecEventKind.STDERR),
        ):
            threading.Thread(target=pump, args=(stream, kind), daemon=True).start()
        try:
            open_streams = 2
            while open_streams:
                kind, text = await queue.get()
                if text is None:
                    open_streams -= 1
                    continue
                yield ExecEvent(kind, text.rstrip("\r\n"))
            try:
                code = await asyncio.to_thread(proc.wait)
            except Exception as exc:
                raise SandboxClientError(
                    f"sandbox exec_stream failed: {type(exc).__name__}"
                ) from None
            yield ExecEvent(ExecEventKind.EXIT, exit_code=int(code))
        finally:
            # Client side only: the command keeps running in the Sandbox.
            await asyncio.to_thread(proc.close)

    async def open_pty(
        self, sandbox_id: str, argv: Sequence[str], *, cols: int, rows: int
    ) -> Any:
        """Start ``argv`` in a pseudo-terminal of ``cols`` x ``rows`` over streaming exec and
        return the SDK's ``CommandProcess`` (bytes; #351's terminal bridge).

        Only a RUNNING Sandbox: an exec on a stopped one would start it. Never ``envs``: every
        same-uid process can read an exec's env (R3, live). The caller owns the handle, and its
        ``close()`` leaves the command running in the Sandbox (live, R1).
        """
        from databricks.sdk.mixins.sandbox import PtySize

        items = validate_argv(argv)
        if not (1 <= cols <= 500 and 1 <= rows <= 500):  # the size a start accepts (SDK)
            raise ValueError("a PTY starts at 1-500 columns and rows")
        await self._require_running(sandbox_id)
        name = _resource(sandbox_id)
        return await self._call(
            "exec_pty",
            lambda api: api.execute_command(
                name, items[0], args=list(items[1:]), text=False, pty=PtySize(cols, rows)
            ),
            on_not_found=lambda: SandboxNotFoundError(f"sandbox {sandbox_id!r} not found"),
        )

    async def upload(
        self, sandbox_id: str, remote_path: str, data: bytes, *, mode: int = 0o644
    ) -> None:
        path = validate_remote_path(remote_path)
        if not 0 <= mode <= 0o7777:
            raise ValueError(f"invalid mode {mode:o}")
        await self._require_running(sandbox_id)
        name = _resource(sandbox_id)
        payload = bytes(data)
        await self._call(
            "upload",
            lambda api: api.upload_file(name, io.BytesIO(payload), path, overwrite=True),
            on_not_found=lambda: SandboxNotFoundError(f"sandbox {sandbox_id!r} not found"),
        )
        res = await self.exec(sandbox_id, ["/bin/chmod", f"{mode:o}", "--", path])
        if res.exit_code != 0:
            raise SandboxClientError(f"chmod {mode:o} failed for {path}")

    async def download(self, sandbox_id: str, remote_path: str, *, max_bytes: int) -> bytes:
        from databricks.sdk.service.sandbox import SandboxFileType

        path = validate_remote_path(remote_path)
        if max_bytes <= 0:
            raise ValueError("max_bytes must be > 0")
        await self._require_running(sandbox_id)
        name = _resource(sandbox_id)
        missing = lambda: SandboxFileNotFoundError(f"{path} not found in sandbox")  # noqa: E731
        meta = await self._call(
            "stat", lambda api: api.get_metadata(name, path), on_not_found=missing
        )
        info = meta.file
        # O_NOFOLLOW equivalent: get_metadata does not follow a final symlink; refuse anything
        # that is not a regular file before the (link-following) download.
        if info is None or info.file_type is not SandboxFileType.SANDBOX_FILE_TYPE_FILE:
            raise SandboxClientError(f"{path} is not a regular file; refusing to download")
        if info.size is not None and info.size > max_bytes:
            raise SandboxFileTooLargeError(f"{path} exceeds {max_bytes} bytes")

        def fetch(api: Any) -> bytes:
            res = api.download_file(name, path, byte_range=f"bytes=0-{max_bytes}")
            stream = res.contents
            if stream is None:
                return b""
            try:
                return stream.read(max_bytes + 1)
            finally:
                close = getattr(stream, "close", None)
                if callable(close):
                    close()

        data = await self._call("download", fetch, on_not_found=missing)
        if len(data) > max_bytes:
            raise SandboxFileTooLargeError(f"{path} exceeds {max_bytes} bytes")
        return data

    async def delete(self, sandbox_id: str) -> None:
        refuse_reusable_delete(sandbox_id)
        await self._delete(sandbox_id)

    async def delete_reusable(self, sandbox_id: str) -> None:
        await self._delete(require_reusable(sandbox_id))

    async def stop(self, sandbox_id: str) -> None:
        name = _resource(sandbox_id)
        await self._call("stop", lambda api: api.stop_sandbox(name))

    async def start(self, sandbox_id: str) -> SandboxInfo:
        name = _resource(sandbox_id)
        await self._call("start", lambda api: api.start_sandbox(name))
        deadline = time.monotonic() + self._create_timeout
        while True:
            current = await self.get(sandbox_id)
            if current is None:
                raise SandboxNotFoundError(f"sandbox {sandbox_id!r} not found")
            if current.state is SandboxState.RUNNING:
                return current
            if current.state is SandboxState.FAILED or time.monotonic() >= deadline:
                raise SandboxClientError(
                    f"sandbox {sandbox_id} did not start (last state {current.state.value})"
                )
            await asyncio.sleep(self._create_poll)

    async def _delete(self, sandbox_id: str) -> None:
        try:
            name = _resource(sandbox_id)
            await self._call(
                "delete", lambda api: api.delete_sandbox(name), on_not_found=SandboxNotFoundError
            )
        except SandboxNotFoundError:
            return

    async def aclose(self) -> None:
        # Every call builds and drops its own SDK client, so there is no transport to release.
        self.closed = True


class RunFolderReader(Protocol):
    """Reads one file of a run folder as hostile input (spec §7.5)."""

    async def read_file(self, path: str, *, max_bytes: int) -> bytes | None:
        """The file's bytes; None when absent. Raises for non-files and beyond ``max_bytes``."""
        ...


_EVIDENCE_PATH_RE = re.compile(
    r"^/Workspace/Users/[^/]+/\.partyfact/runs/[A-Za-z0-9][A-Za-z0-9_-]{0,99}/evidence/[^/]+$"
)


class WorkspaceRunFolderReader:
    """``RunFolderReader`` over the Workspace API (``get_status`` then ``download``).

    ``write_file`` (#181) stores the app-built evidence pack in ``<run folder>/evidence/``. It
    refuses every other path: the app never writes anything else into a run folder.
    """

    def __init__(
        self,
        *,
        workspace_host: str,
        credential_provider: CredentialProvider,
        api_factory: WorkspaceApiFactory | None = None,
    ) -> None:
        self._host = workspace_host.rstrip("/")
        self._provider = credential_provider
        self._api_factory = api_factory or default_workspace_api_factory(self._host)

    async def read_file(self, path: str, *, max_bytes: int) -> bytes | None:
        from databricks.sdk.service.workspace import ExportFormat, ObjectType

        validate_remote_path(path)
        if not path.startswith("/Workspace/"):
            raise ValueError(f"run folder files live under /Workspace: {path!r}")
        if max_bytes <= 0:
            raise ValueError("max_bytes must be > 0")
        token = await self._provider.access_token()
        api_path = path.removeprefix("/Workspace")

        def run() -> bytes | None:
            api = self._api_factory(token)
            try:
                status = api.get_status(api_path)
            except Exception as exc:
                if _is_not_found(exc):
                    return None
                raise
            if status.object_type is not ObjectType.FILE:
                raise SandboxClientError(f"{path} is not a regular workspace file; refusing it")
            if status.size is not None and status.size > max_bytes:
                raise SandboxFileTooLargeError(f"{path} exceeds {max_bytes} bytes")
            try:
                stream = api.download(api_path, format=ExportFormat.AUTO)
            except Exception as exc:
                if _is_not_found(exc):
                    return None
                raise
            try:
                data = stream.read(max_bytes + 1)
            finally:
                close = getattr(stream, "close", None)
                if callable(close):
                    close()
            if len(data) > max_bytes:
                raise SandboxFileTooLargeError(f"{path} exceeds {max_bytes} bytes")
            return data

        try:
            return await asyncio.to_thread(run)
        except SandboxClientError:
            raise
        except Exception as exc:
            message = _redact(str(exc), token)
            raise SandboxClientError(
                f"run folder read failed: {type(exc).__name__}: {message}"
            ) from None

    async def write_file(self, path: str, data: bytes) -> None:
        """Write one evidence file (``<run folder>/evidence/<name>``) as a raw workspace file."""
        from databricks.sdk.service.workspace import ImportFormat

        validate_remote_path(path)
        if not _EVIDENCE_PATH_RE.match(path) or path.rsplit("/", 1)[-1] in {".", ".."}:
            raise ValueError(f"the app writes only <run folder>/evidence/<file>: {path!r}")
        token = await self._provider.access_token()
        api_path = path.removeprefix("/Workspace")
        payload = bytes(data)

        def run() -> None:
            api = self._api_factory(token)
            api.mkdirs(api_path.rsplit("/", 1)[0])
            api.upload(api_path, io.BytesIO(payload), format=ImportFormat.RAW, overwrite=True)

        try:
            await asyncio.to_thread(run)
        except Exception as exc:
            message = _redact(str(exc), token)
            raise SandboxClientError(
                f"run folder write failed: {type(exc).__name__}: {message}"
            ) from None
