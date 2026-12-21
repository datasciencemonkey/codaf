"""TDD (#139): ``SdkSandboxClient`` maps the SandboxClient contract onto ``w.sandbox.*``.

No network: the SDK surface is replaced by ``_FakeSdkSandbox``, which speaks the real
``databricks.sdk.service.sandbox`` dataclasses and raises the real SDK error types.
"""

from __future__ import annotations

import io
import re
import threading
from collections.abc import Iterator
from typing import Any

import pytest
from databricks.sdk.errors import NotFound
from databricks.sdk.service import sandbox as sdk

from codaf.execution.sandbox_sdk import SdkSandboxClient
from codaf.interfaces.credentials import BrokerCredentialProvider, CredentialKind
from codaf.interfaces.sandbox import (
    EXEC_SYNC_OUTPUT_LIMIT_BYTES,
    ExecEventKind,
    SandboxClient,
    SandboxClientError,
    SandboxFileNotFoundError,
    SandboxFileTooLargeError,
    SandboxNotFoundError,
    SandboxNotRunningError,
    SandboxSpec,
    SandboxState,
)
from codaf.protocols import FakeCredentialBroker

HOST = "https://ws-139.cloud.databricks.com"
TOKEN = "tok-139-short-lived"  # noqa: S105


class _FakeProcess:
    def __init__(self, stdout: list[str], stderr: list[str], code: int) -> None:
        self.stdout = iter(stdout)
        self.stderr = iter(stderr)
        self._code = code
        self.closed = False

    def wait(self, timeout: float | None = None) -> int:
        return self._code

    def close(self) -> None:
        self.closed = True


class _FakeSdkSandbox:
    """The subset of ``SandboxExt`` the client uses, over in-memory state."""

    def __init__(self, *, pending_polls: int = 0, fail_provision: bool = False) -> None:
        self.boxes: dict[str, sdk.Sandbox] = {}
        self.files: dict[tuple[str, str], tuple[bytes, sdk.SandboxFileType]] = {}
        self.created: list[tuple[str, sdk.Sandbox]] = []
        self.deleted: list[str] = []
        self.sync_calls: list[dict[str, Any]] = []
        self.stream_calls: list[dict[str, Any]] = []
        self.uploads: list[tuple[str, str, bytes, bool | None]] = []
        self.downloads: list[dict[str, Any]] = []
        self.sync_response: sdk.ExecuteCommandSyncResponse | None = None
        self.stream_process: _FakeProcess | None = None
        self.pending_polls = pending_polls
        self.fail_provision = fail_provision
        self._polls: dict[str, int] = {}

    # lifecycle
    def create_sandbox(self, sandbox: sdk.Sandbox, sandbox_id: str) -> sdk.Sandbox:
        name = f"sandboxes/{sandbox_id}"
        stored = sdk.Sandbox(
            name=name,
            display_name=sandbox.display_name,
            spec=sandbox.spec,
            status=sdk.SandboxStatus(state=sdk.SandboxState.SANDBOX_STATE_PENDING),
        )
        self.created.append((sandbox_id, sandbox))
        self.boxes[name] = stored
        self._polls[name] = 0
        return stored

    def get_sandbox(self, name: str) -> sdk.Sandbox:
        box = self.boxes.get(name)
        if box is None:
            raise NotFound(f"{name} not found")
        if box.status and box.status.state is sdk.SandboxState.SANDBOX_STATE_PENDING:
            self._polls[name] += 1
            if self._polls[name] > self.pending_polls:
                state = (
                    sdk.SandboxState.SANDBOX_STATE_STOPPED
                    if self.fail_provision
                    else sdk.SandboxState.SANDBOX_STATE_RUNNING
                )
                box.status = sdk.SandboxStatus(state=state)
        return box

    def list_sandboxes(self, *, page_size: int | None = None) -> Iterator[sdk.Sandbox]:
        yield from list(self.boxes.values())

    def delete_sandbox(self, name: str) -> None:
        self.deleted.append(name)
        if name not in self.boxes:
            raise NotFound(f"{name} not found")
        del self.boxes[name]

    # exec
    def execute_command_sync(
        self, name: str, cmd: str, **kw: Any
    ) -> sdk.ExecuteCommandSyncResponse:
        self.sync_calls.append({"name": name, "cmd": cmd, **kw})
        return self.sync_response or sdk.ExecuteCommandSyncResponse(
            exit_code=0,
            status=sdk.ExecuteCommandStatus.EXECUTE_COMMAND_STATUS_COMPLETED,
            stdout="",
            stderr="",
        )

    def execute_command(self, name: str, cmd: str, **kw: Any) -> _FakeProcess:
        self.stream_calls.append({"name": name, "cmd": cmd, **kw})
        assert self.stream_process is not None
        return self.stream_process

    # files
    def upload_file(self, parent: str, contents: Any, path: str, *, overwrite: bool | None = None):
        data = contents.read()
        self.uploads.append((parent, path, data, overwrite))
        self.files[(parent, path)] = (data, sdk.SandboxFileType.SANDBOX_FILE_TYPE_FILE)

    def get_metadata(self, parent: str, path: str) -> sdk.GetMetadataResponse:
        entry = self.files.get((parent, path))
        if entry is None:
            raise NotFound(f"{path} not found")
        return sdk.GetMetadataResponse(
            file=sdk.SandboxFileInfo(path=path, size=len(entry[0]), file_type=entry[1])
        )

    def download_file(self, parent: str, path: str, **kw: Any) -> sdk.DownloadFileResponse:
        self.downloads.append({"parent": parent, "path": path, **kw})
        entry = self.files.get((parent, path))
        if entry is None:
            raise NotFound(f"{path} not found")
        return sdk.DownloadFileResponse(contents=io.BytesIO(entry[0]))


class _Factory:
    """``api_factory`` double: records every token it is built with."""

    def __init__(self, api: _FakeSdkSandbox) -> None:
        self.api = api
        self.tokens: list[str] = []
        self.threads: set[int] = set()

    def __call__(self, token: str) -> _FakeSdkSandbox:
        self.tokens.append(token)
        self.threads.add(threading.get_ident())
        return self.api


def _client(api: _FakeSdkSandbox | None = None, **kw: Any) -> tuple[SdkSandboxClient, _Factory]:
    factory = _Factory(api or _FakeSdkSandbox())
    provider = BrokerCredentialProvider(FakeCredentialBroker(token=TOKEN))
    client = SdkSandboxClient(
        workspace_host=HOST,
        credential_provider=provider,
        api_factory=factory,
        create_poll_interval_seconds=0,
        **kw,
    )
    return client, factory


async def _running(client: SdkSandboxClient, name: str = "pf-run-r1") -> str:
    info = await client.create(SandboxSpec(name=name, idle_timeout_seconds=900))
    return info.sandbox_id


def test_satisfies_the_protocol() -> None:
    client, _ = _client()
    assert isinstance(client, SandboxClient)


async def test_create_sends_persistence_off_idle_timeout_and_display_name() -> None:
    api = _FakeSdkSandbox(pending_polls=2)
    client, _ = _client(api)
    info = await client.create(SandboxSpec(name="pf-run-run_AB12", idle_timeout_seconds=900))
    sandbox_id, body = api.created[0]
    assert body.spec is not None and body.spec.storage is not None
    assert body.spec.storage.persistence_enabled is False
    assert body.spec.compute is not None and body.spec.compute.inactivity_timeout is not None
    assert body.spec.compute.inactivity_timeout.seconds == 900
    assert body.display_name == "pf-run-run_AB12"
    assert body.spec.identity is None  # full creator scopes (spec §7.1); never narrowed in v1
    # The platform's sandbox_id grammar: lowercase letter first, [a-z0-9-], <= 63 chars.
    assert re.fullmatch(r"[a-z][a-z0-9-]{0,61}[a-z0-9]", sandbox_id)
    assert info.sandbox_id == sandbox_id
    assert info.name == "pf-run-run_AB12"
    assert info.state is SandboxState.RUNNING
    assert info.idle_timeout_seconds == 900
    assert info.created_with is CredentialKind.SECURE_CODE


async def test_create_ids_are_unique_per_call() -> None:
    api = _FakeSdkSandbox()
    client, _ = _client(api)
    a = await _running(client)
    await client.delete(a)
    b = await _running(client)
    assert a != b


async def test_create_that_never_runs_is_deleted_and_raises() -> None:
    api = _FakeSdkSandbox(fail_provision=True)
    client, _ = _client(api)
    with pytest.raises(SandboxClientError, match="did not reach RUNNING"):
        await _running(client)
    assert api.boxes == {}
    assert api.deleted


async def test_create_times_out_when_provisioning_hangs() -> None:
    api = _FakeSdkSandbox(pending_polls=10_000)
    client, _ = _client(api, create_timeout_seconds=0)
    with pytest.raises(SandboxClientError, match="did not reach RUNNING"):
        await _running(client)
    assert api.boxes == {}


class _CountingBroker(FakeCredentialBroker):
    def __init__(self) -> None:
        super().__init__(token=TOKEN)
        self.calls = 0

    async def get_access_token(self) -> str:
        self.calls += 1
        return await super().get_access_token()


async def test_every_sdk_call_gets_a_fresh_token_off_the_event_loop() -> None:
    broker = _CountingBroker()
    factory = _Factory(_FakeSdkSandbox())
    client = SdkSandboxClient(
        workspace_host=HOST,
        credential_provider=BrokerCredentialProvider(broker),
        api_factory=factory,
        create_poll_interval_seconds=0,
    )
    sandbox_id = await _running(client)
    await client.get(sandbox_id)
    await client.exec(sandbox_id, ["true"])
    assert broker.calls == len(factory.tokens) >= 3
    assert set(factory.tokens) == {TOKEN}
    assert threading.get_ident() not in factory.threads
    assert TOKEN not in repr(vars(client))


async def test_get_maps_state_and_returns_none_when_missing() -> None:
    api = _FakeSdkSandbox()
    client, _ = _client(api)
    sandbox_id = await _running(client)
    api.boxes[f"sandboxes/{sandbox_id}"].status = sdk.SandboxStatus(
        state=sdk.SandboxState.SANDBOX_STATE_STOPPING
    )
    info = await client.get(sandbox_id)
    # #290: a stopping Sandbox cannot be started yet, so it is told apart from a stopped one
    assert info is not None and info.state is SandboxState.STOPPING
    assert await client.get("nope") is None


async def test_list_filters_on_the_display_name_prefix() -> None:
    api = _FakeSdkSandbox()
    client, _ = _client(api)
    run = await _running(client, "pf-run-a")
    await _running(client, "pf-spike-b")
    api.boxes["sandboxes/someone-else"] = sdk.Sandbox(
        name="sandboxes/someone-else", display_name="omni-box"
    )
    assert [s.sandbox_id for s in await client.list_sandboxes(name_prefix="pf-run-")] == [run]
    with pytest.raises(ValueError):
        await client.list_sandboxes(name_prefix="")


async def test_exec_passes_argv_without_a_shell_and_caps_the_timeout() -> None:
    api = _FakeSdkSandbox()
    client, _ = _client(api)
    sandbox_id = await _running(client)
    api.sync_response = sdk.ExecuteCommandSyncResponse(
        exit_code=3,
        status=sdk.ExecuteCommandStatus.EXECUTE_COMMAND_STATUS_COMPLETED,
        stdout="out",
        stderr="err",
    )
    res = await client.exec(sandbox_id, ["echo", "a; rm -rf /"], timeout_seconds=30)
    call = api.sync_calls[-1]
    assert call["name"] == f"sandboxes/{sandbox_id}"
    assert call["cmd"] == "echo" and call["args"] == ["a; rm -rf /"]
    assert call["execution_timeout"].seconds == 30
    assert (res.exit_code, res.stdout, res.stderr, res.truncated) == (3, "out", "err", False)
    with pytest.raises(ValueError):
        await client.exec(sandbox_id, ["true"], timeout_seconds=46)
    with pytest.raises(TypeError):
        await client.exec(sandbox_id, "echo hi")  # type: ignore[arg-type]


async def test_exec_cwd_uses_positional_args_never_interpolation() -> None:
    api = _FakeSdkSandbox()
    client, _ = _client(api)
    sandbox_id = await _running(client)
    await client.exec(sandbox_id, ["ls", "-la"], cwd="/home/sandbox-agent/x y")
    call = api.sync_calls[-1]
    assert call["cmd"] == "/bin/sh"
    assert call["args"][0] == "-c"
    assert "/home/sandbox-agent/x y" not in call["args"][1]
    assert call["args"][3:] == ["/home/sandbox-agent/x y", "ls", "-la"]


async def test_exec_timeouts_and_truncation_are_reported() -> None:
    api = _FakeSdkSandbox()
    client, _ = _client(api)
    sandbox_id = await _running(client)
    big = "x" * (EXEC_SYNC_OUTPUT_LIMIT_BYTES + 10)
    api.sync_response = sdk.ExecuteCommandSyncResponse(
        status=sdk.ExecuteCommandStatus.EXECUTE_COMMAND_STATUS_TIMED_OUT,
        stdout=big,
        stderr="",
        truncated=False,
    )
    res = await client.exec(sandbox_id, ["sleep", "99"])
    assert res.exit_code == 124
    assert res.truncated is True
    assert len(res.stdout.encode()) == EXEC_SYNC_OUTPUT_LIMIT_BYTES


async def test_exec_needs_a_running_sandbox() -> None:
    api = _FakeSdkSandbox()
    client, _ = _client(api)
    sandbox_id = await _running(client)
    api.boxes[f"sandboxes/{sandbox_id}"].status = sdk.SandboxStatus(
        state=sdk.SandboxState.SANDBOX_STATE_STOPPED
    )
    with pytest.raises(SandboxNotRunningError):
        await client.exec(sandbox_id, ["true"])
    with pytest.raises(SandboxNotFoundError):
        await client.exec("missing", ["true"])


async def test_exec_stream_yields_lines_then_exactly_one_exit() -> None:
    api = _FakeSdkSandbox()
    client, _ = _client(api)
    sandbox_id = await _running(client)
    api.stream_process = _FakeProcess(["a\n", "b\r\n"], ["warn\n"], 7)
    events = [e async for e in client.exec_stream(sandbox_id, ["agent", "--x"])]
    out = [e.data for e in events if e.kind is ExecEventKind.STDOUT]
    err = [e.data for e in events if e.kind is ExecEventKind.STDERR]
    exits = [e for e in events if e.kind is ExecEventKind.EXIT]
    assert out == ["a", "b"] and err == ["warn"]
    assert len(exits) == 1 and exits[0].exit_code == 7 and events[-1] is exits[0]
    assert api.stream_calls[-1]["cmd"] == "agent"
    assert api.stream_calls[-1]["args"] == ["--x"]
    assert api.stream_process.closed


async def test_upload_writes_bytes_then_sets_the_mode() -> None:
    api = _FakeSdkSandbox()
    client, _ = _client(api)
    sandbox_id = await _running(client)
    await client.upload(sandbox_id, "/home/sandbox-agent/run/launch.sh", b"#!/bin/sh\n", mode=0o755)
    parent, path, data, overwrite = api.uploads[-1]
    assert (parent, path, data, overwrite) == (
        f"sandboxes/{sandbox_id}",
        "/home/sandbox-agent/run/launch.sh",
        b"#!/bin/sh\n",
        True,
    )
    chmod = api.sync_calls[-1]
    assert chmod["cmd"] == "/bin/chmod"
    assert chmod["args"] == ["755", "--", "/home/sandbox-agent/run/launch.sh"]
    with pytest.raises(ValueError):
        await client.upload(sandbox_id, "relative.txt", b"")


async def test_download_refuses_symlinks_oversize_and_missing_files() -> None:
    api = _FakeSdkSandbox()
    client, _ = _client(api)
    sandbox_id = await _running(client)
    parent = f"sandboxes/{sandbox_id}"
    api.files[(parent, "/r/ok.json")] = (b'{"a":1}', sdk.SandboxFileType.SANDBOX_FILE_TYPE_FILE)
    api.files[(parent, "/r/link")] = (b"x", sdk.SandboxFileType.SANDBOX_FILE_TYPE_SYMLINK)
    api.files[(parent, "/r/big")] = (b"x" * 100, sdk.SandboxFileType.SANDBOX_FILE_TYPE_FILE)
    assert await client.download(sandbox_id, "/r/ok.json", max_bytes=64) == b'{"a":1}'
    assert api.downloads[-1]["byte_range"] == "bytes=0-64"
    with pytest.raises(SandboxClientError, match="regular file"):
        await client.download(sandbox_id, "/r/link", max_bytes=64)
    with pytest.raises(SandboxFileTooLargeError):
        await client.download(sandbox_id, "/r/big", max_bytes=64)
    with pytest.raises(SandboxFileNotFoundError):
        await client.download(sandbox_id, "/r/none", max_bytes=64)
    with pytest.raises(ValueError):
        await client.download(sandbox_id, "/r/ok.json", max_bytes=0)


async def test_download_caps_the_bytes_read_even_if_metadata_lies() -> None:
    api = _FakeSdkSandbox()
    client, _ = _client(api)
    sandbox_id = await _running(client)
    parent = f"sandboxes/{sandbox_id}"
    api.files[(parent, "/r/grow")] = (b"x" * 10, sdk.SandboxFileType.SANDBOX_FILE_TYPE_FILE)
    original = api.download_file

    def grown(parent: str, path: str, **kw: Any) -> sdk.DownloadFileResponse:
        original(parent, path, **kw)
        return sdk.DownloadFileResponse(contents=io.BytesIO(b"y" * 1000))

    api.download_file = grown  # type: ignore[method-assign]
    with pytest.raises(SandboxFileTooLargeError):
        await client.download(sandbox_id, "/r/grow", max_bytes=64)


async def test_delete_is_idempotent_and_hides_the_sandbox() -> None:
    api = _FakeSdkSandbox()
    client, _ = _client(api)
    sandbox_id = await _running(client)
    await client.delete(sandbox_id)
    await client.delete(sandbox_id)
    await client.delete("never-existed")
    assert await client.get(sandbox_id) is None


async def test_errors_never_carry_the_token() -> None:
    api = _FakeSdkSandbox()
    client, _ = _client(api)

    def boom(name: str) -> sdk.Sandbox:
        raise RuntimeError(f"transport failed for Bearer {TOKEN}")

    api.get_sandbox = boom  # type: ignore[method-assign]
    with pytest.raises(SandboxClientError) as info:
        await client.get("x")
    assert TOKEN not in str(info.value)
    assert info.value.__cause__ is None


async def test_aclose_is_idempotent() -> None:
    client, _ = _client()
    await client.aclose()
    await client.aclose()


# --- WorkspaceRunFolderReader ------------------------------------------------------------------


class _FakeWorkspace:
    def __init__(self) -> None:
        self.objects: dict[str, tuple[Any, bytes]] = {}
        self.downloads: list[str] = []
        self.made: list[str] = []
        self.uploads: list[tuple[str, bytes, Any, bool]] = []

    def mkdirs(self, path: str) -> None:
        self.made.append(path)

    def upload(
        self, path: str, content: Any, *, format: Any = None, overwrite: bool = False
    ) -> None:
        self.uploads.append((path, content.read(), format, overwrite))

    def get_status(self, path: str) -> Any:
        from databricks.sdk.service.workspace import ObjectInfo

        entry = self.objects.get(path)
        if entry is None:
            raise NotFound(f"{path} does not exist")
        return ObjectInfo(path=path, object_type=entry[0], size=len(entry[1]))

    def download(self, path: str, *, format: Any = None) -> Any:
        self.downloads.append(path)
        return io.BytesIO(self.objects[path][1])


def _reader(ws: _FakeWorkspace) -> Any:
    from codaf.execution.sandbox_sdk import WorkspaceRunFolderReader

    return WorkspaceRunFolderReader(
        workspace_host=HOST,
        credential_provider=BrokerCredentialProvider(FakeCredentialBroker(token=TOKEN)),
        api_factory=lambda token: ws,
    )


async def test_run_folder_reader_reads_files_and_maps_missing_to_none() -> None:
    from databricks.sdk.service.workspace import ObjectType

    ws = _FakeWorkspace()
    ws.objects["/Users/u@x.com/.partyfact/runs/r1/result.json"] = (ObjectType.FILE, b"{}")
    reader = _reader(ws)
    base = "/Workspace/Users/u@x.com/.partyfact/runs/r1"
    assert await reader.read_file(f"{base}/result.json", max_bytes=64) == b"{}"
    assert await reader.read_file(f"{base}/missing.json", max_bytes=64) is None


async def test_run_folder_reader_refuses_non_files_oversize_and_bad_paths() -> None:
    from databricks.sdk.service.workspace import ObjectType

    ws = _FakeWorkspace()
    root = "/Users/u@x.com/.partyfact/runs/r1"
    ws.objects[f"{root}/result.json"] = (ObjectType.DIRECTORY, b"")
    ws.objects[f"{root}/result.bundle"] = (ObjectType.FILE, b"x" * 100)
    ws.objects[f"{root}/nb"] = (ObjectType.NOTEBOOK, b"print(1)")
    reader = _reader(ws)
    base = "/Workspace" + root
    with pytest.raises(SandboxClientError, match="regular workspace file"):
        await reader.read_file(f"{base}/result.json", max_bytes=64)
    with pytest.raises(SandboxClientError, match="regular workspace file"):
        await reader.read_file(f"{base}/nb", max_bytes=64)
    with pytest.raises(SandboxFileTooLargeError):
        await reader.read_file(f"{base}/result.bundle", max_bytes=64)
    assert ws.downloads == []
    for bad in ("/etc/passwd", f"{base}/../x", "relative"):
        with pytest.raises(ValueError):
            await reader.read_file(bad, max_bytes=64)


async def test_run_folder_writer_puts_evidence_files_only_under_a_run_evidence_dir() -> None:
    from databricks.sdk.service.workspace import ImportFormat

    ws = _FakeWorkspace()
    reader = _reader(ws)
    base = "/Workspace/Users/u@x.com/.partyfact/runs/r1/evidence"
    await reader.write_file(f"{base}/04 — acme — Integration Overview.md", b"# hi")
    assert ws.made == ["/Users/u@x.com/.partyfact/runs/r1/evidence"]
    assert ws.uploads == [
        ("/Users/u@x.com/.partyfact/runs/r1/evidence/04 — acme — Integration Overview.md",
         b"# hi", ImportFormat.RAW, True)
    ]
    for bad in (
        "/Workspace/Users/u@x.com/.partyfact/runs/r1/result.json",
        "/Workspace/Users/u@x.com/notes/evidence/x.md",
        f"{base}/../result.json",
        f"{base}/sub/x.md",
    ):
        with pytest.raises(ValueError):
            await reader.write_file(bad, b"x")


async def test_a_failing_running_poll_still_deletes_the_new_sandbox() -> None:
    api = _FakeSdkSandbox(pending_polls=10)
    client, _ = _client(api)
    calls = {"n": 0}
    original = api.get_sandbox

    def flaky(name: str) -> sdk.Sandbox:
        calls["n"] += 1
        if calls["n"] == 2:
            raise RuntimeError("transport reset")
        return original(name)

    api.get_sandbox = flaky  # type: ignore[method-assign]
    with pytest.raises(SandboxClientError):
        await _running(client)
    assert api.boxes == {} and api.deleted


async def test_sdk_value_errors_are_redacted_too() -> None:
    api = _FakeSdkSandbox()
    client, _ = _client(api)

    def bad(name: str) -> sdk.Sandbox:
        raise ValueError(f"bad config with {TOKEN}")

    api.get_sandbox = bad  # type: ignore[method-assign]
    with pytest.raises(SandboxClientError) as info:
        await client.get("x")
    assert TOKEN not in str(info.value)


async def test_created_at_is_read_as_utc() -> None:
    from datetime import UTC, datetime

    from google.protobuf.timestamp_pb2 import Timestamp

    api = _FakeSdkSandbox()
    client, _ = _client(api)
    sandbox_id = await _running(client)
    ts = Timestamp()
    ts.FromDatetime(datetime(2026, 12, 19, 12, 0, tzinfo=UTC))
    api.boxes[f"sandboxes/{sandbox_id}"].create_time = ts
    info = await client.get(sandbox_id)
    assert info is not None
    assert info.created_at == datetime(2026, 12, 19, 12, 0, tzinfo=UTC).timestamp()


async def test_a_create_that_errors_after_the_platform_accepted_it_is_deleted() -> None:
    api = _FakeSdkSandbox()
    client, _ = _client(api)
    original = api.create_sandbox

    def accepted_then_timeout(sandbox: sdk.Sandbox, sandbox_id: str) -> sdk.Sandbox:
        original(sandbox, sandbox_id)
        raise TimeoutError("read timed out")

    api.create_sandbox = accepted_then_timeout  # type: ignore[method-assign]
    with pytest.raises(SandboxClientError):
        await _running(client)
    assert api.boxes == {} and api.deleted
