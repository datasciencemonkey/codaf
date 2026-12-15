"""Databricks SandboxTarget execution adapter (CLI v1.31+ lifecycle, fs/ssh & snapshot resume)."""

from __future__ import annotations

import asyncio
import contextlib
import json
import posixpath
import shutil
import subprocess
import uuid
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

import httpx

from codaf.auth.databricks_oidc import ephemeral_cli_env
from codaf.execution.base import ExecutionTarget, RunArtifacts, TargetHandle, TargetStatus
from codaf.execution.wrapper import ASK_HUMAN_EXIT_CODE
from codaf.protocols import CredentialBroker

_DELETED_STATES: frozenset[str] = frozenset(
    {"DELETED", "DELETING", "SANDBOX_STATE_DELETED", "SANDBOX_STATE_DELETING"}
)


class SandboxError(RuntimeError):
    """Raised when Databricks Sandbox CLI or SDK operations fail."""


def _extract_sandbox_id(item: Any) -> str:
    """Extract canonical sandbox ID from CLI v1.31 (`name: sandboxes/<id>`) or legacy `id`."""
    if isinstance(item, dict):
        if item.get("id"):
            return str(item["id"]).strip()
        raw_name = str(item.get("name") or "").strip()
        if raw_name:
            return raw_name.removeprefix("sandboxes/")
    return str(item).strip().removeprefix("sandboxes/")


def _extract_sandbox_label(item: dict[str, Any]) -> str:
    """Return display label from CLI v1.31 (`display_name`) or legacy (`name`)."""
    disp = item.get("display_name")
    if isinstance(disp, str) and disp.strip():
        return disp.strip()
    return str(item.get("name") or "").strip()


def _extract_sandbox_state(item: dict[str, Any]) -> str:
    """Return normalized uppercase sandbox state from CLI v1.31 (`status.state`) or legacy."""
    status_obj = item.get("status")
    if isinstance(status_obj, dict) and status_obj.get("state"):
        return str(status_obj["state"]).strip().upper()
    return str(item.get("state") or "").strip().upper()


@runtime_checkable
class SandboxSDKAdapter(Protocol):
    """Minimal SDK/CLI surface wrapping Sandbox file transfer, execution & Workspace Files API."""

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
        res = await self._run(
            "create", "--name", display_name, "--persistence-enabled=false", "--json"
        )
        sandbox_id = _extract_sandbox_id(res)
        if not sandbox_id:
            raise SandboxError(f"databricks sandbox create returned empty id: {res!r}")
        await self._run("config", sandbox_id, "--idle-timeout", f"{idle_timeout_minutes}m")
        return sandbox_id


@dataclass
class _TrackedCommand:
    command_id: str
    sandbox_id: str
    proc: asyncio.subprocess.Process
    lines: list[str] = field(default_factory=list)
    updated: asyncio.Event = field(default_factory=asyncio.Event)
    done: bool = False
    exit_code: int | None = None
    reader_task: asyncio.Task[Any] | None = None


class DatabricksCLISandboxAdapter:
    """Production SandboxSDKAdapter backed by Databricks CLI v1.31+ & Workspace Files REST API."""

    def __init__(
        self,
        *,
        workspace_host: str,
        broker: CredentialBroker,
        http_transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._host = workspace_host.rstrip("/")
        self._broker = broker
        self._http_transport = http_transport
        self._commands: dict[str, dict[str, _TrackedCommand]] = {}

    async def _run_cli(self, *args: str) -> str:
        dbx = shutil.which("databricks") or "/usr/local/bin/databricks"
        token = await self._broker.get_access_token()
        with ephemeral_cli_env(workspace_host=self._host, access_token=token) as env:
            proc = subprocess.run(  # noqa: S603
                [dbx, "sandbox", *args],
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
        if proc.returncode != 0:
            raise SandboxError(f"databricks sandbox {' '.join(args)} failed: {proc.stderr.strip()}")
        return proc.stdout.strip()

    async def upload_file(self, sandbox_id: str, local_path: Path, remote_path: str) -> None:
        parent = posixpath.dirname(remote_path)
        if parent and parent != "/":
            with contextlib.suppress(SandboxError):
                await self._run_cli("fs", "mkdir", f"{sandbox_id}:{parent}")
        await self._run_cli(
            "fs", "cp", str(local_path), f"{sandbox_id}:{remote_path}", "--overwrite"
        )

    async def execute_command(self, sandbox_id: str, command: str) -> str:
        dbx = shutil.which("databricks") or "/usr/local/bin/databricks"
        token = await self._broker.get_access_token()
        cmd_id = f"cmd_{uuid.uuid4().hex[:12]}"
        # Hold ephemeral env vars in process environment (never written to ~/.databrickscfg)
        with ephemeral_cli_env(workspace_host=self._host, access_token=token) as env:
            proc = await asyncio.create_subprocess_exec(
                dbx,
                "sandbox",
                "ssh",
                sandbox_id,
                "--",
                "sh",
                "-lc",
                command,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
                env=dict(env),
            )
        tracked = _TrackedCommand(command_id=cmd_id, sandbox_id=sandbox_id, proc=proc)

        async def _pump() -> None:
            try:
                assert proc.stdout is not None
                while True:
                    raw = await proc.stdout.readline()
                    if not raw:
                        break
                    tracked.lines.append(raw.decode("utf-8", errors="replace").rstrip("\r\n"))
                    if len(tracked.lines) > 2000:
                        del tracked.lines[:500]
                    tracked.updated.set()
                tracked.exit_code = await proc.wait()
            finally:
                tracked.done = True
                tracked.updated.set()

        tracked.reader_task = asyncio.create_task(_pump(), name=f"codaf-sbx-{cmd_id}")
        self._commands.setdefault(sandbox_id, {})[cmd_id] = tracked
        return cmd_id

    async def list_commands(self, sandbox_id: str) -> list[dict[str, Any]]:
        tracked_map = self._commands.get(sandbox_id)
        if not tracked_map:
            # Verify sandbox still exists via CLI status
            raw = await self._run_cli("status", sandbox_id, "--json")
            data = json.loads(raw) if raw else {}
            if _extract_sandbox_state(data) in _DELETED_STATES:
                raise SandboxError(f"Sandbox {sandbox_id} is deleted")
            return []
        return [
            {
                "command_id": tc.command_id,
                "state": "FINISHED" if tc.done else "RUNNING",
                "exit_code": tc.exit_code,
            }
            for tc in tracked_map.values()
        ]

    async def connect_command(self, sandbox_id: str, command_id: str) -> AsyncIterator[str]:
        tc = (self._commands.get(sandbox_id) or {}).get(command_id)
        if tc is None:
            return
        cursor = 0
        while True:
            tc.updated.clear()
            while cursor < len(tc.lines):
                yield tc.lines[cursor]
                cursor += 1
            if tc.done:
                return
            await tc.updated.wait()

    async def download_workspace_file(self, workspace_path: str, dest_path: Path) -> bool:
        token = await self._broker.get_access_token()
        url = f"{self._host}/api/2.0/workspace/export"
        async with httpx.AsyncClient(transport=self._http_transport, timeout=30.0) as client:
            resp = await client.get(
                url,
                params={"path": workspace_path, "format": "AUTO", "direct_download": "true"},
                headers={"Authorization": f"Bearer {token}"},
            )
        if resp.status_code == 404:
            return False
        if resp.status_code >= 400:
            raise SandboxError(
                f"Workspace file download failed ({resp.status_code}) for {workspace_path}"
            )
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        dest_path.write_bytes(resp.content)
        return True

    async def delete_sandbox(self, sandbox_id: str) -> None:
        tracked_map = self._commands.pop(sandbox_id, None) or {}
        for tc in tracked_map.values():
            if not tc.done and tc.proc.returncode is None:
                with contextlib.suppress(ProcessLookupError, OSError):
                    tc.proc.terminate()
            if tc.reader_task is not None:
                tc.reader_task.cancel()
        await self._run_cli("delete", sandbox_id, "--auto-approve")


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
            if (
                isinstance(item, dict)
                and _extract_sandbox_label(item) == label
                and _extract_sandbox_state(item) not in _DELETED_STATES
            ):
                return TargetHandle(
                    target="sandbox",
                    run_id=run_id,
                    sandbox_id=_extract_sandbox_id(item),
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
        bundle_files = (
            "manifest.json",
            "instructions.md",
            "mcp.json",
            "wip.bundle",
            "session_snapshot.json",
            "resume_answer.json",
        )
        for fname in bundle_files:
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


def build_default_target_resolver(
    *,
    workspace_host: str,
    broker: CredentialBroker,
    owner_workspace_user: str,
    default_idle_timeout_minutes: int = 260,
) -> Callable[[str, dict[str, Any]], ExecutionTarget | None]:
    """Build default FactoryWorker target_resolver wiring live Databricks SandboxTarget."""
    cli = SandboxCLIAdapter(workspace_host=workspace_host, broker=broker)
    sdk = DatabricksCLISandboxAdapter(workspace_host=workspace_host, broker=broker)

    def _resolve(target_name: str, factory_cfg: dict[str, Any]) -> ExecutionTarget | None:
        if target_name == "sandbox":
            raw_idle = factory_cfg.get("idle_timeout_minutes")
            idle = int(raw_idle) if raw_idle is not None else default_idle_timeout_minutes
            return SandboxTarget(
                cli=cli,
                sdk=sdk,
                owner_workspace_user=owner_workspace_user,
                idle_timeout_minutes=max(1, min(idle, 1440)),
            )
        return None

    return _resolve
