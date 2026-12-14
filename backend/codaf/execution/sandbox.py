"""Databricks SandboxTarget execution adapter (CLI create + SDK lifecycle + snapshot resume)."""

from __future__ import annotations

import json
import shutil
import subprocess
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from codaf.auth.databricks_oidc import ephemeral_cli_env
from codaf.execution.base import RunArtifacts, TargetHandle, TargetStatus
from codaf.execution.wrapper import ASK_HUMAN_EXIT_CODE
from codaf.protocols import CredentialBroker


class SandboxError(RuntimeError):
    """Raised when Databricks Sandbox CLI or SDK operations fail."""


@runtime_checkable
class SandboxSDKAdapter(Protocol):
    """Minimal SDK surface wrapping w.sandbox & Workspace Files API for clean testability."""

    async def upload_file(self, sandbox_id: str, local_path: Path, remote_path: str) -> None: ...

    async def execute_command(self, sandbox_id: str, command: str) -> str: ...

    async def list_commands(self, sandbox_id: str) -> list[dict[str, Any]]: ...

    def connect_command(self, sandbox_id: str, command_id: str) -> AsyncIterator[str]: ...

    async def download_workspace_file(self, workspace_path: str, dest_path: Path) -> bool: ...

    async def delete_sandbox(self, sandbox_id: str) -> None: ...


class SandboxCLIAdapter:
    """Invokes `databricks sandbox` CLI v1.31+ with ephemeral short-lived token handoff."""

    def __init__(self, *, workspace_host: str, broker: CredentialBroker) -> None:
        self._host = workspace_host
        self._broker = broker

    async def _run(self, *args: str) -> dict[str, Any] | list[Any] | str:
        dbx = shutil.which("databricks") or "/usr/local/bin/databricks"
        token = await self._broker.get_access_token()
        with ephemeral_cli_env(workspace_host=self._host, access_token=token) as env:
            proc = subprocess.run(  # noqa: S603
                [dbx, "sandbox", *args, "-o", "json"],
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
        if proc.returncode != 0:
            raise SandboxError(f"databricks sandbox {' '.join(args)} failed: {proc.stderr.strip()}")
        out = proc.stdout.strip()
        if not out:
            return {}
        try:
            return json.loads(out)
        except json.JSONDecodeError:
            return out

    async def list_sandboxes(self) -> list[dict[str, Any]]:
        res = await self._run("list")
        return list(res) if isinstance(res, list) else list((res or {}).get("sandboxes", []))

    async def create_sandbox(self, *, display_name: str, idle_timeout_minutes: int) -> str:
        res = await self._run("create", "--name", display_name, "--persistence-enabled=false")
        sandbox_id = str(res["id"] if isinstance(res, dict) and "id" in res else res)
        await self._run("config", sandbox_id, "--idle-timeout", f"{idle_timeout_minutes}m")
        return sandbox_id


class SandboxTarget:
    """Implements ExecutionTarget for ephemeral Databricks Sandboxes (zero GitHub creds)."""

    def __init__(
        self,
        *,
        cli: Any,
        sdk: SandboxSDKAdapter,
        owner_workspace_user: str,
        idle_timeout_minutes: int = 260,
    ) -> None:
        self._cli = cli
        self._sdk = sdk
        self._owner_ws_user = owner_workspace_user
        self._idle_timeout = idle_timeout_minutes
        self._run_folders: dict[str, str] = {}

    def workspace_run_folder(self, run_id: str) -> str:
        return f"/Workspace/Users/{self._owner_ws_user}/codaf/runs/{run_id}"

    async def create(self, *, run_id: str, factory_id: str, base_sha: str) -> TargetHandle:
        """Idempotently provision a Sandbox: list-by-label first, else create ephemeral."""
        label = f"codaf-{run_id}"
        existing = await self._cli.list_sandboxes()
        for item in existing:
            if item.get("name") == label and item.get("state") not in {"DELETED", "DELETING"}:
                return TargetHandle(
                    target="sandbox",
                    run_id=run_id,
                    sandbox_id=str(item["id"]),
                    sandbox_name=label,
                )

        sandbox_id = await self._cli.create_sandbox(
            display_name=label,
            idle_timeout_minutes=self._idle_timeout,
        )
        return TargetHandle(
            target="sandbox",
            run_id=run_id,
            sandbox_id=sandbox_id,
            sandbox_name=label,
        )

    async def start(
        self,
        handle: TargetHandle,
        *,
        run_bundle_dir: Path,
        repo_bundle_path: Path | None,
        run_folder: Path,
    ) -> TargetHandle:
        assert handle.sandbox_id is not None
        ws_run_folder = self.workspace_run_folder(handle.run_id)
        self._run_folders[handle.run_id] = ws_run_folder

        remote_dir = "/workspace/codaf"
        for fname in ("manifest.json", "instructions.md", "mcp.json"):
            fpath = run_bundle_dir / fname
            if fpath.exists():
                await self._sdk.upload_file(handle.sandbox_id, fpath, f"{remote_dir}/{fname}")
        wrapper_path = Path(__file__).resolve().with_name("codaf_wrapper.py")
        if wrapper_path.exists():
            await self._sdk.upload_file(
                handle.sandbox_id, wrapper_path, f"{remote_dir}/codaf_wrapper.py"
            )
        if repo_bundle_path is not None and repo_bundle_path.exists():
            await self._sdk.upload_file(
                handle.sandbox_id, repo_bundle_path, f"{remote_dir}/repo.bundle"
            )

        # Foreground wrapper invocation (never detached `tmux new -d`)
        cmd = (
            f"CODAF_RUN_FOLDER='{ws_run_folder}' "
            f"python3 {remote_dir}/codaf_wrapper.py --manifest {remote_dir}/manifest.json"
        )
        cmd_id = await self._sdk.execute_command(handle.sandbox_id, cmd)
        return TargetHandle(
            target="sandbox",
            run_id=handle.run_id,
            sandbox_id=handle.sandbox_id,
            sandbox_name=handle.sandbox_name,
            command_id=cmd_id,
        )

    async def poll(self, handle: TargetHandle) -> TargetStatus:
        """Use list_commands for liveness; exit code 42 triggers immediate teardown for resume."""
        assert handle.sandbox_id is not None
        try:
            cmds = await self._sdk.list_commands(handle.sandbox_id)
        except Exception:
            return TargetStatus(alive=False, exit_code=None, lost=True)

        for c in cmds:
            if c.get("command_id") == handle.command_id:
                state = str(c.get("state") or "").upper()
                if state in {"RUNNING", "PENDING"}:
                    return TargetStatus(alive=True, exit_code=None)
                exit_code = c.get("exit_code")
                parsed_code = int(exit_code) if exit_code is not None else None
                if parsed_code == ASK_HUMAN_EXIT_CODE:
                    # Snapshot already written to run folder -> tear down immediately (no idle burn)
                    await self.cleanup(handle)
                return TargetStatus(alive=False, exit_code=parsed_code)
        return TargetStatus(alive=False, exit_code=None, lost=True)

    async def stream(self, handle: TargetHandle) -> AsyncIterator[str]:
        assert handle.sandbox_id is not None and handle.command_id is not None
        async for line in self._sdk.connect_command(handle.sandbox_id, handle.command_id):
            yield line

    async def download_artifacts(self, handle: TargetHandle, dest_dir: Path) -> RunArtifacts:
        dest_dir.mkdir(parents=True, exist_ok=True)
        ws_dir = self._run_folders.get(handle.run_id) or self.workspace_run_folder(handle.run_id)

        async def _pull(name: str) -> Path | None:
            dst = dest_dir / name
            ok = await self._sdk.download_workspace_file(f"{ws_dir}/{name}", dst)
            return dst if ok and dst.exists() else None

        # Check result.json FIRST (written LAST by wrapper as primary completion signal)
        result_json = await _pull("result.json")
        bundle = await _pull("result.bundle")
        events = await _pull("events.jsonl")
        input_req = await _pull("input_request.json")
        report_json = await _pull("report.json")
        return RunArtifacts(
            result_json_path=result_json,
            bundle_path=bundle,
            events_path=events,
            input_request_path=input_req,
            report_json_path=report_json,
        )

    async def cancel(self, handle: TargetHandle) -> None:
        await self.cleanup(handle)

    async def cleanup(self, handle: TargetHandle) -> None:
        if handle.sandbox_id:
            await self._sdk.delete_sandbox(handle.sandbox_id)
