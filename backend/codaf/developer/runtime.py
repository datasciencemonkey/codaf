"""What the developer app starts and stops: the worker, Omnigent and the terminal (#394)."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
from dataclasses import replace
from pathlib import Path
from typing import Any

from codaf.db.leader import (
    WORKER_ADVISORY_LOCK_KEY,
    FencingLostError,
    LeaderAcquisitionError,
    PostgresLeaderLease,
)
from codaf.github.vault import GitHubTokenVault
from codaf.interfaces.components import (
    SLOT_PREPARE_WORKER,
    SLOT_PUBLISHER,
    SLOT_SANDBOX_CLIENT,
    SLOT_TARGET_RESOLVER,
    ComponentContext,
)
from codaf.interfaces.sandbox import SandboxClient
from codaf.interfaces.worker import PrepareWorker
from codaf.llm.ticket_drafter import TicketDrafter
from codaf.omnigent.supervisor import OmnigentHostSupervisor
from codaf.part import CoreServices, PartRuntime
from codaf.terminal.bearer_sidecar import TerminalBearerSidecar
from codaf.terminal.bearer_source import TerminalBearerSource, obo_bearer_source
from codaf.terminal.manager import PtySessionManager
from codaf.terminal.metadata_service import TerminalMetadataService
from codaf.terminal.ug_wiring import UgTerminalProvisioner
from codaf.worker.loop import FactoryWorker

logger = logging.getLogger(__name__)


class DeveloperRuntime(PartRuntime):
    task_name = "codaf-worker"

    def __init__(self, core: CoreServices) -> None:
        self._core = core
        self._ctx = core.context
        # Closed newest first, whatever step a boot got to
        self._open = contextlib.AsyncExitStack()
        self.github_vault: GitHubTokenVault | None = None
        self.ticket_drafter: TicketDrafter | None = None
        self.sandbox_client: SandboxClient | None = None
        self.prepare_worker: PrepareWorker | None = None
        self.worker: FactoryWorker | None = None
        self.omnigent_supervisor: OmnigentHostSupervisor | None = None
        self.bearer_sidecar: TerminalBearerSidecar | None = None
        self.terminal_bearer_source: TerminalBearerSource | None = None
        self.metadata_service: TerminalMetadataService | None = None
        self.ug_provisioner: UgTerminalProvisioner | None = None
        self.terminal_manager: PtySessionManager | None = None

    def build(self) -> ComponentContext:
        """The GitHub vault, the drafter, the Sandbox client and the worker over them."""
        core, components = self._core, self._core.components
        self.github_vault = GitHubTokenVault(client_id=core.github_client_id)
        self._ctx = replace(self._ctx, github_vault=self.github_vault)
        self.ticket_drafter = TicketDrafter(
            conn=self._ctx.pool,
            workspace_host=self._ctx.workspace_host,
            broker=self._ctx.broker,
            model=self._ctx.model,
            transport=core.llm_transport,
        )
        self._open.push_async_callback(self.ticket_drafter.aclose)
        self.sandbox_client = components.build(SLOT_SANDBOX_CLIENT, self._ctx)
        if self.sandbox_client is not None:
            self._open.push_async_callback(self._close_sandbox_client, self.sandbox_client)
        self._ctx = replace(self._ctx, sandbox_client=self.sandbox_client)
        self.prepare_worker = components.build(SLOT_PREPARE_WORKER, self._ctx)
        self._ctx = replace(self._ctx, prepare_worker=self.prepare_worker)
        self.worker = FactoryWorker(
            conn=self._ctx.pool,
            lease=PostgresLeaderLease(core.lease_dsn),
            broker=self._ctx.broker,
            target_resolver=components.build(SLOT_TARGET_RESOLVER, self._ctx),
            publisher=components.build(SLOT_PUBLISHER, self._ctx),
        )
        return replace(self._ctx, ticket_drafter=self.ticket_drafter)

    @staticmethod
    async def _close_sandbox_client(client: SandboxClient) -> None:
        with contextlib.suppress(Exception):
            await client.aclose()

    async def start(self) -> None:
        settings = self._ctx.settings
        if self._core.enable_omnigent_host or settings.enable_omnigent_host:
            self.omnigent_supervisor = self._build_omnigent_supervisor()
        if settings.enable_terminal:
            await self._start_terminal()

    def _build_omnigent_supervisor(self) -> OmnigentHostSupervisor:
        return OmnigentHostSupervisor(
            enabled=True,
            server_url=(
                os.environ.get("OMNIGENT_SERVER_URL")
                or os.environ.get("CODAF_OMNIGENT_SERVER_URL")
                or f"{self._ctx.workspace_host}/omnigent"
            ).strip(),
            lease=PostgresLeaderLease(self._core.lease_dsn),
            broker=self._ctx.broker,
            skill_install_dir=Path(
                os.environ.get("CODAF_OMNIGENT_SKILL_DIR")
                or str(Path.home() / ".claude" / "skills")
            ),
            path_a_socket=self._ctx.settings.path_a_socket,
        )

    async def _start_terminal(self) -> None:
        # One bearer seam (#121) for both terminal auth paths: the 0600 socket behind
        # DATABRICKS_BEARER_COMMAND (ug, claude, codex) and the loopback metadata-service
        # endpoint behind DATABRICKS_AUTH_TYPE=metadata-service (plain `databricks`, SDKs).
        # Each is registered to close before it starts, so a failed start leaks neither.
        ws_host, broker, obo_tokens = self._ctx.workspace_host, self._ctx.broker, self._core.bearer
        bearer_source = TerminalBearerSource(obo_bearer_source(obo_tokens, broker))
        self.terminal_bearer_source = bearer_source
        self.bearer_sidecar = TerminalBearerSidecar(
            obo_cache=obo_tokens, broker=broker, bearer_source=bearer_source
        )
        self._open.push_async_callback(self.bearer_sidecar.aclose)
        sock_path = await self.bearer_sidecar.start()
        self.metadata_service = TerminalMetadataService(
            workspace_host=ws_host, bearer_source=bearer_source
        )
        self._open.push_async_callback(self.metadata_service.aclose)
        metadata_url = await self.metadata_service.start()
        auto_install_ug = os.environ.get("CODAF_AUTO_INSTALL_UG", "").strip().lower() in {
            "1",
            "true",
            "yes",
            "on",
        }
        self.ug_provisioner = UgTerminalProvisioner(
            workspace_host=ws_host,
            bearer_socket=sock_path,
            metadata_service_url=metadata_url,
            bearer_source=bearer_source,
            obo_cache=obo_tokens,
            claude_model=self._ctx.model,
            bearer_probe=self.bearer_sidecar.has_bearer,
            auto_provision=auto_install_ug,
        )
        self._open.push_async_callback(self.ug_provisioner.aclose)
        self.terminal_manager = PtySessionManager(
            extra_env_provider=self.ug_provisioner.build_pty_env
        )
        if auto_install_ug:
            # Background, idempotent, rootless (#120): ug + Databricks CLI + claude + codex,
            # then headless `ug configure` (deferred until the first owner bearer arrives).
            self.ug_provisioner.kick()
            logger.info("Background coding-agent provisioning started (system.ai)")

    def attach(self, main_app: Any, path_a_app: Any | None) -> None:
        for app in (main_app, path_a_app):
            if app is not None:
                app.state.ticket_drafter = self.ticket_drafter
        state = main_app.state
        state.github_vault = self.github_vault
        state.worker = self.worker
        state.omnigent_supervisor = self.omnigent_supervisor
        # The install readout (#163): /api/setup/status and AgentView.install (#278)
        state.sandbox_client = self.sandbox_client
        state.prepare_worker = self.prepare_worker
        # The terminal's, only while it is on: its routes tell "off" from a missing attribute
        for name in (
            "bearer_sidecar",
            "terminal_bearer_source",
            "metadata_service",
            "ug_provisioner",
            "terminal_manager",
        ):
            if (service := getattr(self, name)) is not None:
                setattr(state, name, service)

    async def run(self, stop: asyncio.Event) -> None:
        try:
            await self.run_worker_loop(stop)
        except Exception as exc:
            assert self.worker is not None
            self.worker.degraded_reason = f"worker_crash:{type(exc).__name__}"
            raise

    async def run_worker_loop(
        self,
        stop_event: asyncio.Event,
        *,
        tick_interval_seconds: float = 60.0,
        retry_backoff_seconds: float = 1.0,
    ) -> None:
        """Supervised worker + Omnigent loop with standby, backoff & automatic lease recovery."""
        worker = self.worker
        assert worker is not None  # build() ran
        backoff = max(0.02, retry_backoff_seconds)
        max_backoff = max(backoff, min(tick_interval_seconds, 10.0))

        async def _wait_or_wake(timeout_s: float) -> None:
            stop_wait = asyncio.create_task(stop_event.wait())
            wake_wait = asyncio.create_task(worker.wake_event.wait())
            try:
                await asyncio.wait(
                    [stop_wait, wake_wait],
                    timeout=timeout_s,
                    return_when=asyncio.FIRST_COMPLETED,
                )
            finally:
                stop_wait.cancel()
                wake_wait.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await stop_wait
                with contextlib.suppress(asyncio.CancelledError):
                    await wake_wait

        try:
            while not stop_event.is_set():
                worker.wake_event.clear()
                if not worker.is_leader:
                    try:
                        await worker.start_leader(WORKER_ADVISORY_LOCK_KEY)
                        worker.degraded_reason = None
                        backoff = max(0.02, retry_backoff_seconds)
                    except LeaderAcquisitionError:
                        # Standby mode: another instance holds the advisory lock
                        worker.degraded_reason = None
                        await _wait_or_wake(backoff)
                        backoff = min(backoff * 2.0, max_backoff)
                        continue
                    except Exception as exc:
                        worker.degraded_reason = f"leader_acquire_error:{type(exc).__name__}"
                        logger.warning("Worker leader acquisition error: %s", exc)
                        await _wait_or_wake(backoff)
                        backoff = min(backoff * 2.0, max_backoff)
                        continue

                try:
                    tick_res = await worker.tick()
                    if tick_res.get("status") == "lease_lost":
                        worker.degraded_reason = "lease_lost"
                        await worker.stop()
                        await _wait_or_wake(backoff)
                        backoff = min(backoff * 2.0, max_backoff)
                        continue
                    worker.degraded_reason = None
                    backoff = max(0.02, retry_backoff_seconds)
                except FencingLostError:
                    # Only tear down lease/active runs when fencing/advisory lease is actually lost
                    worker.degraded_reason = "fencing_lost"
                    with contextlib.suppress(Exception):
                        await worker.stop()
                    await _wait_or_wake(backoff)
                    backoff = min(backoff * 2.0, max_backoff)
                    continue
                except Exception as exc:
                    # B7: Transient tick error MUST NOT kill in-flight runs or drop the lease!
                    worker.degraded_reason = f"tick_error:{type(exc).__name__}"
                    logger.exception("Supervised worker tick failed (keeping lease): %s", exc)
                    await _wait_or_wake(backoff)
                    backoff = min(backoff * 2.0, max_backoff)
                    continue

                if self.omnigent_supervisor is not None:
                    try:
                        await self.omnigent_supervisor.check_and_supervise_once()
                    except Exception as exc:
                        logger.warning("Omnigent supervision tick error: %s", exc)

                await _wait_or_wake(tick_interval_seconds)
        finally:
            if self.omnigent_supervisor is not None:
                with contextlib.suppress(Exception):
                    # Not wait_for: on Python 3.11 it can drop a cancel that lands as stop() ends
                    async with asyncio.timeout(5.0):
                        await self.omnigent_supervisor.stop()
            with contextlib.suppress(Exception):
                async with asyncio.timeout(5.0):
                    await worker.stop()

    async def stop(self) -> None:
        await self._open.aclose()
