"""TDD tests for Databricks SandboxTarget execution adapter (#14)."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from codaf.execution.base import ExecutionTarget
from codaf.execution.sandbox import SandboxTarget
from codaf.execution.wrapper import ASK_HUMAN_EXIT_CODE


class _FakeSandboxCLI:
    def __init__(self) -> None:
        self.sandboxes: list[dict[str, Any]] = []
        self.created_calls = 0

    async def list_sandboxes(self) -> list[dict[str, Any]]:
        return list(self.sandboxes)

    async def create_sandbox(self, *, display_name: str, idle_timeout_minutes: int) -> str:
        self.created_calls += 1
        sid = f"sbx-{self.created_calls}"
        self.sandboxes.append(
            {"id": sid, "name": display_name, "state": "RUNNING", "idle": idle_timeout_minutes}
        )
        return sid


class _FakeSandboxSDK:
    def __init__(self) -> None:
        self.uploads: list[tuple[str, str]] = []
        self.executed: list[tuple[str, str]] = []
        self.commands: dict[str, list[dict[str, Any]]] = {}
        self.workspace_files: dict[str, bytes] = {}
        self.deleted: list[str] = []

    async def upload_file(self, sandbox_id: str, local_path: Path, remote_path: str) -> None:
        self.uploads.append((sandbox_id, remote_path))

    async def execute_command(self, sandbox_id: str, command: str) -> str:
        cmd_id = "cmd-1"
        self.executed.append((sandbox_id, command))
        self.commands[sandbox_id] = [{"command_id": cmd_id, "state": "RUNNING", "exit_code": None}]
        return cmd_id

    async def list_commands(self, sandbox_id: str) -> list[dict[str, Any]]:
        if sandbox_id not in self.commands:
            raise RuntimeError("sandbox not found")
        return self.commands[sandbox_id]

    async def connect_command(self, sandbox_id: str, command_id: str) -> AsyncIterator[str]:
        yield json.dumps({"type": "assistant", "text": "running in sandbox"})

    async def download_workspace_file(self, workspace_path: str, dest_path: Path) -> bool:
        raw = self.workspace_files.get(workspace_path)
        if raw is None:
            return False
        dest_path.write_bytes(raw)
        return True

    async def delete_sandbox(self, sandbox_id: str) -> None:
        self.deleted.append(sandbox_id)
        self.commands.pop(sandbox_id, None)


async def test_sandbox_target_idempotent_create_ask_human_teardown_and_artifacts(
    tmp_path: Path,
) -> None:
    cli = _FakeSandboxCLI()
    sdk = _FakeSandboxSDK()
    target = SandboxTarget(cli=cli, sdk=sdk, owner_workspace_user="dev@example.com")
    assert isinstance(target, ExecutionTarget)

    # 1. Idempotent create (re-calling create for same run_id reuses existing sandbox_id!)
    h1 = await target.create(run_id="r1", factory_id="f1", base_sha="abc")
    h1_retry = await target.create(run_id="r1", factory_id="f1", base_sha="abc")
    assert h1.sandbox_id == h1_retry.sandbox_id == "sbx-1"
    assert cli.created_calls == 1

    # 2. Start uploads run bundle + private repo bundle (zero GitHub creds)
    bdir = tmp_path / "bundle"
    bdir.mkdir()
    (bdir / "manifest.json").write_text('{"run_id":"r1"}')
    repo_bundle = tmp_path / "repo.bundle"
    repo_bundle.write_bytes(b"BUNDLE")

    h1 = await target.start(
        h1,
        run_bundle_dir=bdir,
        repo_bundle_path=repo_bundle,
        run_folder=tmp_path / "local_rf",
    )
    assert ("sbx-1", "/workspace/codaf/repo.bundle") in sdk.uploads
    assert h1.command_id == "cmd-1"

    # Stream relays live events
    lines = [line async for line in target.stream(h1)]
    assert len(lines) == 1 and "running in sandbox" in lines[0]

    # 3. Exit 42 (ask_human) tears down sandbox immediately so no 2h idle burn occurs
    sdk.commands["sbx-1"] = [
        {"command_id": "cmd-1", "state": "FINISHED", "exit_code": ASK_HUMAN_EXIT_CODE}
    ]
    st = await target.poll(h1)
    assert st.alive is False and st.exit_code == ASK_HUMAN_EXIT_CODE
    assert "sbx-1" in sdk.deleted

    # 4. Artifacts downloaded from Workspace run folder even after sandbox deletion
    ws = target.workspace_run_folder("r1")
    sdk.workspace_files[f"{ws}/result.json"] = b'{"status":"awaiting_input","session_id":"s1"}'
    sdk.workspace_files[f"{ws}/input_request.json"] = b'{"question":"Approve plan?"}'
    art = await target.download_artifacts(h1, tmp_path / "dl")
    assert art.result_json_path is not None and art.result_json_path.exists()
    assert art.input_request_path is not None and art.input_request_path.exists()

    # 5. Lost sandbox detection
    st_lost = await target.poll(h1)
    assert st_lost.lost is True


async def test_sandbox_target_handles_live_cli_v1_31_schema_and_idempotency() -> None:
    """Matches exact Databricks CLI v1.31 `sandbox list -o json` schema from live 9cefok."""

    class _LiveSchemaCLI:
        def __init__(self) -> None:
            self.created: list[tuple[str, int]] = []
            self.items = [
                {
                    "display_name": "codaf-r-live",
                    "name": "sandboxes/curious-hawk-9394",
                    "status": {"state": "SANDBOX_STATE_RUNNING"},
                },
                {
                    "display_name": "codaf-r-deleted",
                    "name": "sandboxes/old-owl-1111",
                    "status": {"state": "SANDBOX_STATE_DELETED"},
                },
            ]

        async def list_sandboxes(self) -> list[dict[str, Any]]:
            return list(self.items)

        async def create_sandbox(self, *, display_name: str, idle_timeout_minutes: int) -> str:
            self.created.append((display_name, idle_timeout_minutes))
            return "fresh-fox-4242"

    cli = _LiveSchemaCLI()
    sdk = _FakeSandboxSDK()
    target = SandboxTarget(cli=cli, sdk=sdk, owner_workspace_user="dev@example.com")

    # Active sandbox matched by display_name; resource name prefix stripped cleanly
    h_existing = await target.create(run_id="r-live", factory_id="f1", base_sha="abc")
    assert h_existing.sandbox_id == "curious-hawk-9394"
    assert cli.created == []

    # SANDBOX_STATE_DELETED entry is ignored and a fresh sandbox is provisioned
    h_fresh = await target.create(run_id="r-deleted", factory_id="f1", base_sha="abc")
    assert h_fresh.sandbox_id == "fresh-fox-4242"
    assert cli.created == [("codaf-r-deleted", 260)]


async def test_sandbox_target_uploads_wip_bundle_and_resume_snapshot_for_fresh_sandbox_resume(
    tmp_path: Path,
) -> None:
    """Resuming after exit-42 teardown uploads wip.bundle + session_snapshot + resume_answer."""
    cli = _FakeSandboxCLI()
    sdk = _FakeSandboxSDK()
    target = SandboxTarget(cli=cli, sdk=sdk, owner_workspace_user="dev@example.com")
    h = await target.create(run_id="r-resume", factory_id="f1", base_sha="abc")

    bdir = tmp_path / "resume_bundle"
    bdir.mkdir()
    (bdir / "manifest.json").write_text('{"run_id":"r-resume"}')
    (bdir / "wip.bundle").write_bytes(b"WIP-COMMITS")
    (bdir / "session_snapshot.json").write_text('{"session_id":"sess-42"}')
    (bdir / "resume_answer.json").write_text('{"answer":"Use Lakebase"}')

    await target.start(
        h,
        run_bundle_dir=bdir,
        repo_bundle_path=None,
        run_folder=tmp_path / "rf",
    )
    uploaded_remote = {remote for _, remote in sdk.uploads}
    assert "/workspace/codaf/wip.bundle" in uploaded_remote
    assert "/workspace/codaf/session_snapshot.json" in uploaded_remote
    assert "/workspace/codaf/resume_answer.json" in uploaded_remote


async def test_sandbox_cli_adapter_parses_v1_31_create_json_and_applies_idle_timeout(
    monkeypatch: Any,
) -> None:
    """SandboxCLIAdapter parses `name: sandboxes/<id>` from create --json and configures idle."""
    from codaf.execution.sandbox import SandboxCLIAdapter

    class _Broker:
        async def get_access_token(self) -> str:
            return "tok_short"

        async def auth_state(self) -> str:
            return "AUTHENTICATED_OFFLINE"

    invocations: list[list[str]] = []

    class _FakeCompleted:
        def __init__(self, stdout: str) -> None:
            self.returncode = 0
            self.stdout = stdout
            self.stderr = ""

    def _fake_run(argv: list[str], **kwargs: Any) -> _FakeCompleted:
        invocations.append(argv)
        if "create" in argv:
            return _FakeCompleted(
                json.dumps(
                    {
                        "name": "sandboxes/fresh-fox-4242",
                        "display_name": "codaf-r9",
                        "status": {"state": "SANDBOX_STATE_RUNNING"},
                    }
                )
            )
        return _FakeCompleted("{}")

    monkeypatch.setattr("codaf.execution.sandbox.subprocess.run", _fake_run)
    cli = SandboxCLIAdapter(workspace_host="https://ws.cloud.databricks.com", broker=_Broker())
    sid = await cli.create_sandbox(display_name="codaf-r9", idle_timeout_minutes=260)
    assert sid == "fresh-fox-4242"
    assert any("create" in cmd and "--persistence-enabled=false" in cmd for cmd in invocations)
    assert any(
        "config" in cmd and "fresh-fox-4242" in cmd and "--idle-timeout" in cmd and "260m" in cmd
        for cmd in invocations
    )


async def test_databricks_cli_sandbox_adapter_upload_download_and_auto_approve_delete(
    monkeypatch: Any,
    tmp_path: Path,
) -> None:
    """DatabricksCLISandboxAdapter uses fs cp --overwrite, workspace export, & --auto-approve."""
    import httpx

    from codaf.execution.sandbox import DatabricksCLISandboxAdapter, SandboxSDKAdapter

    class _Broker:
        async def get_access_token(self) -> str:
            return "tok_live"

        async def auth_state(self) -> str:
            return "AUTHENTICATED_OFFLINE"

    cli_calls: list[list[str]] = []

    class _FakeCompleted:
        returncode = 0
        stdout = "{}"
        stderr = ""

    monkeypatch.setattr(
        "codaf.execution.sandbox.subprocess.run",
        lambda argv, **kw: (cli_calls.append(argv), _FakeCompleted())[1],
    )

    def _ws_handler(req: httpx.Request) -> httpx.Response:
        assert req.headers["Authorization"] == "Bearer tok_live"
        if "result.json" in str(req.url):
            return httpx.Response(200, content=b'{"exit_code":0}')
        return httpx.Response(404)

    adapter = DatabricksCLISandboxAdapter(
        workspace_host="https://ws.cloud.databricks.com",
        broker=_Broker(),
        http_transport=httpx.MockTransport(_ws_handler),
    )
    assert isinstance(adapter, SandboxSDKAdapter)

    src = tmp_path / "manifest.json"
    src.write_text('{"ok":true}')
    await adapter.upload_file("curious-hawk-9394", src, "/workspace/codaf/manifest.json")
    expected_remote = "curious-hawk-9394:/workspace/codaf/manifest.json"
    assert any(
        "fs" in c and "cp" in c and "--overwrite" in c and expected_remote in c
        for c in cli_calls
    )

    dst = tmp_path / "out" / "result.json"
    ws_res = "/Workspace/Users/u/codaf/runs/r1/result.json"
    assert await adapter.download_workspace_file(ws_res, dst) is True
    assert json.loads(dst.read_text()) == {"exit_code": 0}
    assert (
        await adapter.download_workspace_file(
            "/Workspace/Users/u/codaf/runs/r1/missing.json", tmp_path / "miss.json"
        )
        is False
    )

    await adapter.delete_sandbox("curious-hawk-9394")
    assert any(
        "delete" in c and "curious-hawk-9394" in c and "--auto-approve" in c
        for c in cli_calls
    )


def test_build_default_target_resolver_wires_sandbox_target() -> None:
    """build_default_target_resolver returns a live SandboxTarget for sandbox factories."""
    from codaf.execution.sandbox import build_default_target_resolver

    class _Broker:
        async def get_access_token(self) -> str:
            return "tok"

        async def auth_state(self) -> str:
            return "AUTHENTICATED_OFFLINE"

    resolver = build_default_target_resolver(
        workspace_host="https://ws.cloud.databricks.com",
        broker=_Broker(),
        owner_workspace_user="owner@example.com",
    )
    target = resolver("sandbox", {"execution_target": "sandbox", "idle_timeout_minutes": 180})
    assert isinstance(target, SandboxTarget)
    assert resolver("unknown_target", {}) is None
