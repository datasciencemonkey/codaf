"""ExecutionTarget protocol decoupled from concrete in_app (#6) and sandbox (#14) targets."""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, runtime_checkable


@dataclass(frozen=True, slots=True)
class TargetHandle:
    target: str
    run_id: str
    sandbox_id: str | None = None
    sandbox_name: str | None = None
    command_id: str | None = None
    work_dir: Path | None = None


@dataclass(frozen=True, slots=True)
class TargetStatus:
    alive: bool
    exit_code: int | None
    lost: bool = False


@dataclass(frozen=True, slots=True)
class RunArtifacts:
    result_json_path: Path | None
    bundle_path: Path | None
    events_path: Path | None
    input_request_path: Path | None = None
    report_json_path: Path | None = None
    # pf-guard / pf-judge logs from the run folder (#145): convenience, not audit.
    hook_events_path: Path | None = None
    approval_requests_path: Path | None = None


@runtime_checkable
class ExecutionTarget(Protocol):
    """Unified execution contract shared by InAppWorktreeTarget and SandboxTarget."""

    async def create(self, *, run_id: str, factory_id: str, base_sha: str) -> TargetHandle: ...

    async def start(
        self,
        handle: TargetHandle,
        *,
        run_bundle_dir: Path,
        repo_bundle_path: Path | None,
        run_folder: Path,
    ) -> TargetHandle: ...

    async def poll(self, handle: TargetHandle) -> TargetStatus: ...

    def stream(self, handle: TargetHandle) -> AsyncIterator[str]: ...

    async def download_artifacts(self, handle: TargetHandle, dest_dir: Path) -> RunArtifacts: ...

    async def cancel(self, handle: TargetHandle) -> None: ...

    async def cleanup(self, handle: TargetHandle) -> None: ...
