"""InAppWorktreeTarget: isolated git worktree fallback (hard cap 2) + ephemeral apiKeyHelper."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any

from codaf.execution.base import RunArtifacts, TargetHandle, TargetStatus
from codaf.execution.wrapper import run_foreground_wrapper
from codaf.gate.evaluator import IN_APP_HARD_CONCURRENCY_CAP
from codaf.protocols import CredentialBroker

HarnessArgvFactory = Callable[[dict[str, Any]], list[str]]


class InAppConcurrencyError(RuntimeError):
    """Raised when the hard in_app concurrency cap (2) is exceeded."""


class InAppDisabledError(RuntimeError):
    """Raised when in_app execution is disabled (default in Marketplace) or unhardened."""


def _default_harness_argv(manifest: dict[str, Any]) -> list[str]:
    prompt = str(manifest.get("instructions_text") or "").strip()
    if manifest.get("harness") == "codex":
        return ["codex", "exec", "--json", prompt] if prompt else ["codex", "exec", "--json"]
    if prompt:
        return ["claude", "-p", prompt, "--output-format", "stream-json"]
    return ["claude", "-p", "--output-format", "stream-json"]


def _git_exec(cwd: Path, *args: str) -> None:
    git_bin = shutil.which("git") or "/usr/bin/git"
    subprocess.run(  # noqa: S603
        [git_bin, *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        env={
            "PATH": "/usr/bin:/bin:/usr/local/bin",
            "HOME": str(cwd),
            "GIT_CONFIG_GLOBAL": "/dev/null",
            "GIT_CONFIG_NOSYSTEM": "1",
        },
    )


class InAppWorktreeTarget:
    """Implements ExecutionTarget using isolated local git worktrees (hard cap 2)."""

    def __init__(
        self,
        *,
        origin_repo_path: Path,
        scratch_root: Path,
        broker: CredentialBroker,
        harness_argv_factory: HarnessArgvFactory | None = None,
        enabled: bool = False,
        require_process_hardening: bool = True,
        process_hardened: bool = False,
    ) -> None:
        self._origin = origin_repo_path
        self._scratch = scratch_root
        self._broker = broker
        self._argv_factory = harness_argv_factory or _default_harness_argv
        self._enabled = enabled
        self._require_hardening = require_process_hardening
        self._process_hardened = process_hardened
        self._active: dict[str, TargetHandle] = {}
        self._exit_codes: dict[str, int] = {}
        self._run_folders: dict[str, Path] = {}

    @classmethod
    def from_settings(
        cls,
        settings: Any,
        *,
        origin_repo_path: Path,
        scratch_root: Path,
        broker: CredentialBroker,
        harness_argv_factory: HarnessArgvFactory | None = None,
        process_hardened: bool = False,
    ) -> InAppWorktreeTarget:
        """Construct InAppWorktreeTarget honoring Marketplace default-off & prctl isolation."""
        return cls(
            origin_repo_path=origin_repo_path,
            scratch_root=scratch_root,
            broker=broker,
            harness_argv_factory=harness_argv_factory,
            enabled=bool(settings.enable_in_app),
            require_process_hardening=not bool(settings.dev_mode),
            process_hardened=process_hardened,
        )

    def api_key_helper_path(self, handle: TargetHandle) -> Path:
        assert handle.work_dir is not None
        return handle.work_dir.parent / "api_key_helper.sh"

    async def create(self, *, run_id: str, factory_id: str, base_sha: str) -> TargetHandle:
        if not self._enabled:
            raise InAppDisabledError(
                "in_app execution target is disabled by default in Marketplace builds "
                "(set CODAF_ENABLE_IN_APP=true to opt in)"
            )
        if self._require_hardening and not self._process_hardened:
            raise InAppDisabledError(
                "Process isolation (prctl PR_SET_DUMPABLE=0 & non-root UID) failed for in_app"
            )
        if len(self._active) >= IN_APP_HARD_CONCURRENCY_CAP:
            msg = f"in_app hard concurrency cap ({IN_APP_HARD_CONCURRENCY_CAP}) reached"
            raise InAppConcurrencyError(msg)

        run_root = self._scratch / run_id
        work_dir = run_root / "repo"
        run_root.mkdir(parents=True, exist_ok=True, mode=0o700)
        _git_exec(run_root, "clone", str(self._origin), str(work_dir))
        _git_exec(work_dir, "checkout", base_sha)

        # Write 0700 ephemeral apiKeyHelper backed by short-lived model-serving-scoped token
        scoped_fn = getattr(self._broker, "get_model_serving_token", None)
        token = (
            await scoped_fn() if callable(scoped_fn) else await self._broker.get_access_token()
        )
        token_file = run_root / ".oauth_access_token"
        token_file.write_text(token, encoding="utf-8")
        os.chmod(token_file, 0o600)

        helper = run_root / "api_key_helper.sh"
        helper.write_text(f"#!/bin/sh\ncat '{token_file}'\n", encoding="utf-8")
        os.chmod(helper, 0o700)

        handle = TargetHandle(target="in_app", run_id=run_id, work_dir=work_dir)
        self._active[run_id] = handle
        return handle

    async def start(
        self,
        handle: TargetHandle,
        *,
        run_bundle_dir: Path,
        repo_bundle_path: Path | None,
        run_folder: Path,
    ) -> TargetHandle:
        assert handle.work_dir is not None
        manifest = json.loads((run_bundle_dir / "manifest.json").read_text(encoding="utf-8"))
        instr_path = run_bundle_dir / str(manifest.get("instructions_file") or "instructions.md")
        if instr_path.exists():
            manifest["instructions_text"] = instr_path.read_text(encoding="utf-8")
        branch = str(manifest["branch"])
        base_sha = str(manifest["base_sha"])
        _git_exec(handle.work_dir, "checkout", "-B", branch, base_sha)

        argv = self._argv_factory(manifest)
        self._run_folders[handle.run_id] = run_folder
        exit_code = await run_foreground_wrapper(
            work_dir=handle.work_dir,
            run_folder=run_folder,
            base_sha=base_sha,
            branch=branch,
            harness_argv=argv,
            wall_clock_limit_seconds=int(manifest.get("wall_clock_limit_seconds", 14400)),
            extra_env={"CODAF_API_KEY_HELPER": str(self.api_key_helper_path(handle))},
        )
        self._exit_codes[handle.run_id] = exit_code
        return handle

    async def poll(self, handle: TargetHandle) -> TargetStatus:
        if handle.run_id in self._exit_codes:
            return TargetStatus(alive=False, exit_code=self._exit_codes[handle.run_id])
        return TargetStatus(alive=handle.run_id in self._active, exit_code=None)

    async def stream(self, handle: TargetHandle) -> AsyncIterator[str]:
        rf = self._run_folders.get(handle.run_id)
        if rf is None:
            return
        ev = rf / "events.jsonl"
        if ev.exists():
            for line in ev.read_text(encoding="utf-8").splitlines():
                yield line

    async def download_artifacts(self, handle: TargetHandle, dest_dir: Path) -> RunArtifacts:
        rf = self._run_folders[handle.run_id]
        dest_dir.mkdir(parents=True, exist_ok=True)

        def _copy(name: str) -> Path | None:
            src = rf / name
            if not src.exists():
                return None
            dst = dest_dir / name
            shutil.copy2(src, dst)
            return dst

        return RunArtifacts(
            result_json_path=_copy("result.json"),
            bundle_path=_copy("result.bundle"),
            events_path=_copy("events.jsonl"),
            input_request_path=_copy("input_request.json"),
            report_json_path=_copy("report.json"),
        )

    async def cancel(self, handle: TargetHandle) -> None:
        await self.cleanup(handle)

    async def cleanup(self, handle: TargetHandle) -> None:
        self._active.pop(handle.run_id, None)
        if handle.work_dir is not None:
            shutil.rmtree(handle.work_dir.parent, ignore_errors=True)
