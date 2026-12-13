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
