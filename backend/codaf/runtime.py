"""Production runtime bootstrapper wiring Lakebase Postgres, worker, orchestrator & Path A."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import secrets
from collections.abc import AsyncIterator, Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import httpx2
from psycopg.conninfo import make_conninfo
from psycopg_pool import AsyncConnectionPool

from codaf.a2ui.engine import A2UIEngine
from codaf.api.registry import load_auth_plugins
from codaf.auth.broker import DatabricksCredentialBroker
from codaf.auth.cred_store import (
    EncryptedCredentialStore,
    derive_keyring,
    derive_legacy_sha256_keys,
)
from codaf.auth.databricks_oidc import DatabricksDeviceCodeClient
from codaf.auth.plugin_context import AuthPluginContext
from codaf.config import ConfigurationError, Settings
from codaf.db.lakebase import (
    LakebaseOAuthCredentialProvider,
    enforce_tls_conninfo,
    redact_dsn,
)
from codaf.db.leader import (
    WORKER_ADVISORY_LOCK_KEY,
    FencingLostError,
    LeaderAcquisitionError,
    PostgresLeaderLease,
)
from codaf.db.migrations import run_migrations
from codaf.db.webauthn_store import PostgresWebAuthnStore
from codaf.execution.sandbox import build_default_target_resolver
from codaf.genie.client import GenieOneClient
from codaf.github.vault import GitHubTokenVault
from codaf.interfaces.components import (
    SLOT_BROKER,
    SLOT_PREPARE_WORKER,
    SLOT_PUBLISHER,
    SLOT_SANDBOX_CLIENT,
    SLOT_TARGET_RESOLVER,
    ComponentContext,
    ComponentFactory,
    ComponentRegistry,
)
from codaf.interfaces.sandbox import SandboxClient
from codaf.interfaces.worker import PrepareWorker
from codaf.llm.orchestrator import AnthropicOrchestrator
from codaf.omnigent.supervisor import OmnigentHostSupervisor
from codaf.protocols import CredentialBroker
from codaf.terminal.auth_modes import PostgresTerminalAuthModeStore, TerminalAuthModes
from codaf.terminal.bearer_sidecar import OboTokenCache, TerminalBearerSidecar
from codaf.terminal.bearer_source import TerminalBearerSource, obo_bearer_source
from codaf.terminal.manager import PtySessionManager
from codaf.terminal.metadata_service import TerminalMetadataService
from codaf.terminal.ug_wiring import UgTerminalProvisioner
from codaf.worker.loop import FactoryWorker

logger = logging.getLogger(__name__)


def resolve_pg_dsn(env: Mapping[str, str] | None = None) -> str | None:
    """Resolve Postgres DSN from CODAF_DATABASE_URL, DATABASE_URL, or standard PG* env vars."""
    src = os.environ if env is None else env
    direct = (src.get("CODAF_DATABASE_URL") or src.get("DATABASE_URL") or "").strip()
    if direct:
        return direct
    host = (src.get("PGHOST") or "").strip()
    if not host:
        return None
    params: dict[str, Any] = {
        "host": host,
        "port": (src.get("PGPORT") or "5432").strip(),
        "dbname": (src.get("PGDATABASE") or "databricks_postgres").strip(),
        "user": (src.get("PGUSER") or "postgres").strip(),
    }
    password = (src.get("PGPASSWORD") or "").strip()
    if password:
        params["password"] = password
    sslmode = (src.get("PGSSLMODE") or "").strip()
    if sslmode:
        params["sslmode"] = sslmode
    return make_conninfo(**params)


# --- Component registration hook (PartyFact spec §18, #137) -----------------------------------
# Later v1 issues change what bootstrap_runtime builds only through these named slots (see
# codaf.interfaces.components). The default factories below are the exact pre-#137 wiring.


def _default_broker(ctx: ComponentContext) -> CredentialBroker:
    return DatabricksCredentialBroker(
        conn=ctx.pool,
        cred_store=ctx.cred_store,
        token_endpoint=f"{ctx.workspace_host}/oidc/v1/token",
        client_id=ctx.settings.oauth_client_id or "",
        obo_available=True,
        enable_offline_oauth=ctx.settings.enable_offline_oauth,
    )


def _default_target_resolver(ctx: ComponentContext) -> Any:
    if ctx.broker is None:  # the broker slot is always built first (COMPONENT_SLOTS order)
        raise ValueError("target_resolver needs ComponentContext.broker")
    return build_default_target_resolver(
        workspace_host=ctx.workspace_host,
        broker=ctx.broker,
        owner_workspace_user=ctx.owner_workspace_user,
    )


def _no_component(ctx: ComponentContext) -> None:
    return None


def build_component_registry() -> ComponentRegistry:
    """A fresh registry holding today's default factory for every slot."""
    return ComponentRegistry(
        {
            SLOT_BROKER: _default_broker,
            SLOT_SANDBOX_CLIENT: _no_component,
            SLOT_PREPARE_WORKER: _no_component,
            SLOT_TARGET_RESOLVER: _default_target_resolver,
            SLOT_PUBLISHER: _no_component,
        }
    )


COMPONENTS: ComponentRegistry = build_component_registry()


def register_component(name: str, factory: ComponentFactory) -> None:
    """Register ``factory`` for slot ``name`` (``broker``, ``sandbox_client``, ``prepare_worker``,
    ``target_resolver``, ``publisher``) in the process registry used by ``bootstrap_runtime``.

    Provider modules should prefer ``register_components(registry)`` (see
    ``codaf.interfaces.components``) so they never import this module.
    """
    COMPONENTS.register(name, factory)


@dataclass(slots=True)
class BootstrappedRuntime:
    """Container holding all wired production services backed by Lakebase Postgres pool."""

    dsn: str = field(repr=False)
    redacted_dsn: str
    pool: AsyncConnectionPool
    webauthn_store: PostgresWebAuthnStore
    cred_store: EncryptedCredentialStore
    broker: CredentialBroker
    github_vault: GitHubTokenVault
    genie: GenieOneClient
    a2ui_engine: A2UIEngine
    orchestrator: AnthropicOrchestrator
    worker: FactoryWorker
    omnigent_supervisor: OmnigentHostSupervisor | None
    oidc_client: DatabricksDeviceCodeClient | None = None
    obo_token_cache: OboTokenCache | None = None
    bearer_sidecar: TerminalBearerSidecar | None = None
    terminal_bearer_source: TerminalBearerSource | None = None
    metadata_service: TerminalMetadataService | None = None
    ug_provisioner: UgTerminalProvisioner | None = None
    terminal_manager: PtySessionManager | None = None
    terminal_auth_modes: TerminalAuthModes | None = None
    auth_plugins: list[Any] = field(default_factory=list)
    sandbox_client: SandboxClient | None = None
    prepare_worker: PrepareWorker | None = None

    def attach_to(self, main_app: Any, path_a_app: Any) -> None:
        """Attach all live services to both the main TCP app and Path A Unix-socket app."""
        for app in (main_app, path_a_app):
            app.state.db_pool = self.pool
            app.state.broker = self.broker
            app.state.a2ui_engine = self.a2ui_engine
            app.state.orchestrator = self.orchestrator
            app.state.genie_client = self.genie
        main_app.state.github_vault = self.github_vault
        main_app.state.worker = self.worker
        main_app.state.omnigent_supervisor = self.omnigent_supervisor
        main_app.state.oidc_client = self.oidc_client
        if self.obo_token_cache is not None:
            main_app.state.obo_token_cache = self.obo_token_cache
        if self.bearer_sidecar is not None:
            main_app.state.bearer_sidecar = self.bearer_sidecar
        if self.terminal_bearer_source is not None:
            main_app.state.terminal_bearer_source = self.terminal_bearer_source
        if self.metadata_service is not None:
            main_app.state.metadata_service = self.metadata_service
        if self.ug_provisioner is not None:
            main_app.state.ug_provisioner = self.ug_provisioner
        if self.terminal_manager is not None:
            main_app.state.terminal_manager = self.terminal_manager
        if self.terminal_auth_modes is not None and self.terminal_auth_modes.has_modes:
            # Only when a plugin contributed a mode: otherwise the knob routes stay 404.
            main_app.state.terminal_auth_modes = self.terminal_auth_modes

    async def run_worker_loop(
        self,
        stop_event: asyncio.Event,
        *,
        tick_interval_seconds: float = 60.0,
        retry_backoff_seconds: float = 1.0,
    ) -> None:
        """Supervised worker + Omnigent loop with standby, backoff & automatic lease recovery."""
        backoff = max(0.02, retry_backoff_seconds)
        max_backoff = max(backoff, min(tick_interval_seconds, 10.0))

        async def _wait_or_wake(timeout_s: float) -> None:
            stop_wait = asyncio.create_task(stop_event.wait())
            wake_wait = asyncio.create_task(self.worker.wake_event.wait())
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
                self.worker.wake_event.clear()
                if not self.worker.is_leader:
                    try:
                        await self.worker.start_leader(WORKER_ADVISORY_LOCK_KEY)
                        self.worker.degraded_reason = None
                        backoff = max(0.02, retry_backoff_seconds)
                    except LeaderAcquisitionError:
                        # Standby mode: another instance holds the advisory lock
                        self.worker.degraded_reason = None
                        await _wait_or_wake(backoff)
                        backoff = min(backoff * 2.0, max_backoff)
                        continue
                    except Exception as exc:
                        self.worker.degraded_reason = f"leader_acquire_error:{type(exc).__name__}"
                        logger.warning("Worker leader acquisition error: %s", exc)
                        await _wait_or_wake(backoff)
                        backoff = min(backoff * 2.0, max_backoff)
                        continue

                try:
                    tick_res = await self.worker.tick()
                    if tick_res.get("status") == "lease_lost":
                        self.worker.degraded_reason = "lease_lost"
                        await self.worker.stop()
                        await _wait_or_wake(backoff)
                        backoff = min(backoff * 2.0, max_backoff)
                        continue
                    self.worker.degraded_reason = None
                    backoff = max(0.02, retry_backoff_seconds)
                except FencingLostError:
                    # Only tear down lease/active runs when fencing/advisory lease is actually lost
                    self.worker.degraded_reason = "fencing_lost"
                    with contextlib.suppress(Exception):
                        await self.worker.stop()
                    await _wait_or_wake(backoff)
                    backoff = min(backoff * 2.0, max_backoff)
                    continue
                except Exception as exc:
                    # B7: Transient tick error MUST NOT kill in-flight runs or drop the lease!
                    self.worker.degraded_reason = f"tick_error:{type(exc).__name__}"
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
                    await asyncio.wait_for(self.omnigent_supervisor.stop(), timeout=5.0)
            with contextlib.suppress(Exception):
                await asyncio.wait_for(self.worker.stop(), timeout=5.0)


async def _start_auth_plugins(settings: Settings, ctx: AuthPluginContext) -> list[Any]:
    """Start optional `codaf.auth_plugins` (never in marketplace builds); a failure is not fatal."""
    started: list[Any] = []
    for name, plugin in load_auth_plugins(
        settings.build_variant, plugin_paths=settings.auth_plugin_paths
    ):
        start = getattr(plugin, "start", None)
        if not callable(start):
            continue
        try:
            await start(ctx)
        except Exception:
            logger.exception("Auth plugin %s failed to start; continuing without it", name)
            continue
        started.append(plugin)
        logger.info("Auth plugin %s started", name)
    return started


async def _close_auth_plugins(plugins: list[Any]) -> None:
    for plugin in reversed(plugins):
        aclose = getattr(plugin, "aclose", None)
        if callable(aclose):
            with contextlib.suppress(Exception):
                await asyncio.wait_for(aclose(), timeout=5.0)


@contextlib.asynccontextmanager
async def bootstrap_runtime(
    settings: Settings,
    *,
    dsn: str,
    workspace_host: str | None = None,
    cred_key: str | None = None,
    github_client_id: str | None = None,
    enable_omnigent_host: bool = False,
    broker_override: CredentialBroker | None = None,
    orchestrator_transport: httpx2.AsyncBaseTransport | None = None,
) -> AsyncIterator[BootstrappedRuntime]:
    """Connect AsyncConnectionPool to Postgres, run migrations, and yield BootstrappedRuntime."""
    ws_host = (
        workspace_host or os.environ.get("DATABRICKS_HOST") or f"https://{settings.app_host}"
    ).strip().rstrip("/")
    if ws_host and not ws_host.startswith(("http://", "https://")):
        ws_host = f"https://{ws_host}"
    raw_key = (
        cred_key
        or os.environ.get("CODAF_CRED_KEY")
        or (secrets.token_hex(32) if settings.dev_mode else "")
    )
    if not raw_key:
        raise ValueError("CODAF_CRED_KEY must be set in production for codaf.credentials")

    gh_client_id = (github_client_id or os.environ.get("CODAF_GITHUB_CLIENT_ID") or "").strip()
    active_key_id, aead_keys, hmac_keys = derive_keyring(raw_key)
    legacy_aead_keys = derive_legacy_sha256_keys(raw_key)
    row_hmac_key = hmac_keys[active_key_id]
    effective_dsn = enforce_tls_conninfo(dsn, dev_mode=settings.dev_mode)

    # Optional short-lived App SP OAuth credential refresh for Lakebase Autoscaling Postgres
    sp_client_id = (os.environ.get("DATABRICKS_CLIENT_ID") or "").strip()
    sp_client_secret = (os.environ.get("DATABRICKS_CLIENT_SECRET") or "").strip()
    lakebase_endpoint = (os.environ.get("LAKEBASE_ENDPOINT") or "").strip() or None
    sp_provider = (
        LakebaseOAuthCredentialProvider(
            workspace_host=ws_host,
            client_id=sp_client_id,
            client_secret=sp_client_secret,
            endpoint=lakebase_endpoint,
        )
        if sp_client_id and sp_client_secret and not settings.dev_mode
        else None
    )

    async def _conninfo_factory() -> str:
        if sp_provider is None:
            return effective_dsn
        from psycopg.conninfo import conninfo_to_dict

        params = conninfo_to_dict(effective_dsn)
        params["password"] = await sp_provider.get_password()
        return make_conninfo(**params)

    dsn_source: Any = _conninfo_factory if sp_provider is not None else effective_dsn
    pool = AsyncConnectionPool(
        conninfo=dsn_source,
        min_size=2,
        max_size=12,
        open=False,
        kwargs={"autocommit": True},
    )
    in_databricks_apps = any(
        bool(os.environ.get(k)) for k in ("DATABRICKS_APP_NAME", "DATABRICKS_APP_PORT")
    )
    app_sp_role = (
        os.environ.get("CODAF_APP_SP_ROLE") or os.environ.get("DATABRICKS_CLIENT_ID") or ""
    ).strip() or None
    if in_databricks_apps and not settings.dev_mode and not app_sp_role:
        raise ConfigurationError(
            "CODAF_APP_SP_ROLE (or DATABRICKS_CLIENT_ID) is required in Databricks Apps "
            "production to enforce Lakebase app-SP-only grants."
        )
    async with pool:
        async with pool.connection() as mig_conn:
            await run_migrations(
                mig_conn,
                app_sp_role=app_sp_role if not settings.dev_mode else None,
                hmac_backfill=(active_key_id, row_hmac_key),
            )
        webauthn_store = PostgresWebAuthnStore(
            pool,
            hmac_keys=hmac_keys,
            active_hmac_key_id=active_key_id,
        )
        cred_store = EncryptedCredentialStore(
            pool,
            active_key_id=active_key_id,
            keys=aead_keys,
            legacy_keys=legacy_aead_keys,
        )
        owner_ws_user = (
            (settings.jwks_subject or settings.owner_user or "owner").strip()
        )
        components = COMPONENTS
        components.load_providers()
        component_ctx = ComponentContext(
            settings=settings,
            workspace_host=ws_host,
            pool=pool,
            cred_store=cred_store,
            owner_workspace_user=owner_ws_user,
        )
        broker: CredentialBroker = broker_override or components.build(
            SLOT_BROKER, component_ctx
        )
        component_ctx = replace(component_ctx, broker=broker)
        oidc_client = (
            DatabricksDeviceCodeClient(
                workspace_host=ws_host,
                cred_store=cred_store,
                client_id=settings.oauth_client_id,
            )
            if settings.enable_offline_oauth and settings.oauth_client_id
            else None
        )
        github_vault = GitHubTokenVault(client_id=gh_client_id)
        component_ctx = replace(component_ctx, github_vault=github_vault)
        a2ui_engine = A2UIEngine(workspace_host=settings.app_host, db=pool)
        genie = GenieOneClient(
            conn=pool,
            workspace_host=ws_host,
            broker=broker,
            hmac_keys=hmac_keys,
            active_hmac_key_id=active_key_id,
        )
        orchestrator_model = (
            os.environ.get("CODAF_ORCHESTRATOR_MODEL") or "system.ai.claude-opus-5-5"
        ).strip()
        orchestrator = AnthropicOrchestrator(
            conn=pool,
            workspace_host=ws_host,
            a2ui_engine=a2ui_engine,
            broker=broker,
            genie=genie,
            model=orchestrator_model,
            transport=orchestrator_transport,
            github_host=github_vault.host,
        )
        sandbox_client = components.build(SLOT_SANDBOX_CLIENT, component_ctx)
        component_ctx = replace(component_ctx, sandbox_client=sandbox_client)
        prepare_worker = components.build(SLOT_PREPARE_WORKER, component_ctx)
        component_ctx = replace(component_ctx, prepare_worker=prepare_worker)
        target_resolver = components.build(SLOT_TARGET_RESOLVER, component_ctx)
        worker = FactoryWorker(
            conn=pool,
            lease=PostgresLeaderLease(dsn_source),
            broker=broker,
            workspace_host=ws_host,
            target_resolver=target_resolver,
            publisher=components.build(SLOT_PUBLISHER, component_ctx),
        )
        omni_enabled = bool(enable_omnigent_host or settings.enable_omnigent_host)
        omni_server_url = (
            os.environ.get("OMNIGENT_SERVER_URL")
            or os.environ.get("CODAF_OMNIGENT_SERVER_URL")
            or f"{ws_host}/omnigent"
        ).strip()
        omni_skill_dir = Path(
            os.environ.get("CODAF_OMNIGENT_SKILL_DIR")
            or str(Path.home() / ".claude" / "skills")
        )
        omni_sup = (
            OmnigentHostSupervisor(
                enabled=True,
                server_url=omni_server_url,
                lease=PostgresLeaderLease(dsn_source),
                broker=broker,
                skill_install_dir=omni_skill_dir,
                path_a_socket=settings.path_a_socket,
            )
            if omni_enabled
            else None
        )
        obo_token_cache = OboTokenCache()
        bearer_sidecar: TerminalBearerSidecar | None = None
        terminal_bearer: TerminalBearerSource | None = None
        metadata_service: TerminalMetadataService | None = None
        ug_provisioner: UgTerminalProvisioner | None = None
        terminal_manager: PtySessionManager | None = None
        auth_modes: TerminalAuthModes | None = None
        if settings.enable_terminal:
            try:
                # One bearer seam (#121) for both terminal auth paths: the 0600 socket behind
                # DATABRICKS_BEARER_COMMAND (ug, claude, codex) and the loopback metadata-service
                # endpoint behind DATABRICKS_AUTH_TYPE=metadata-service (plain `databricks`, SDKs).
                obo_source = obo_bearer_source(obo_token_cache, broker)
                terminal_bearer = TerminalBearerSource(obo_source)
                # The OBO <-> plugin-mode knob (#122). Plugins register their modes below.
                auth_modes = TerminalAuthModes(
                    terminal_bearer,
                    obo_source=obo_source,
                    store=PostgresTerminalAuthModeStore(
                        pool, hmac_keys=hmac_keys, active_hmac_key_id=active_key_id
                    ),
                    owner_user=settings.owner_user,
                )
                bearer_sidecar = TerminalBearerSidecar(
                    obo_cache=obo_token_cache, broker=broker, bearer_source=terminal_bearer
                )
                sock_path = await bearer_sidecar.start()
                metadata_service = TerminalMetadataService(
                    workspace_host=ws_host, bearer_source=terminal_bearer
                )
                metadata_url = await metadata_service.start()
                auto_install_ug = os.environ.get("CODAF_AUTO_INSTALL_UG", "").strip().lower() in {
                    "1",
                    "true",
                    "yes",
                    "on",
                }
                ug_provisioner = UgTerminalProvisioner(
                    workspace_host=ws_host,
                    bearer_socket=sock_path,
                    metadata_service_url=metadata_url,
                    bearer_source=terminal_bearer,
                    auth_modes=auth_modes,
                    obo_cache=obo_token_cache,
                    claude_model=orchestrator_model,
                    bearer_probe=bearer_sidecar.has_bearer,
                    auto_provision=auto_install_ug,
                )
                terminal_manager = PtySessionManager(
                    extra_env_provider=ug_provisioner.build_pty_env
                )
                if auto_install_ug:
                    # Background, idempotent, rootless (#120): ug + Databricks CLI + claude + codex,
                    # then headless `ug configure` (deferred until the first owner bearer arrives).
                    ug_provisioner.kick()
                    logger.info("Background coding-agent provisioning started (system.ai)")
            except BaseException:
                # Never leak the 0600 socket or the loopback listener on a failed boot.
                if metadata_service is not None:
                    await metadata_service.aclose()
                if bearer_sidecar is not None:
                    await bearer_sidecar.aclose()
                raise
        started_plugins: list[Any] = []
        try:
            started_plugins = await _start_auth_plugins(
                settings,
                AuthPluginContext(
                    settings=settings,
                    workspace_host=ws_host,
                    db=pool,
                    cred_store=cred_store,
                    broker=broker,
                    device_code_client=oidc_client,
                    terminal_modes=auth_modes,
                ),
            )
            if auth_modes is not None:
                if auth_modes.has_modes:
                    # A plugin offers an explicit unattended mode, so OBO means OBO only: its
                    # broker fallback would otherwise keep serving that mode's stored credential
                    # after the owner turned it OFF.
                    auth_modes.use_obo_source(obo_bearer_source(obo_token_cache, None))
                # Unattended agents keep their mode across restarts and redeploys.
                await auth_modes.restore()
            yield BootstrappedRuntime(
                dsn=effective_dsn,
                redacted_dsn=redact_dsn(effective_dsn),
                pool=pool,
                webauthn_store=webauthn_store,
                cred_store=cred_store,
                broker=broker,
                github_vault=github_vault,
                genie=genie,
                a2ui_engine=a2ui_engine,
                orchestrator=orchestrator,
                worker=worker,
                omnigent_supervisor=omni_sup,
                oidc_client=oidc_client,
                obo_token_cache=obo_token_cache,
                bearer_sidecar=bearer_sidecar,
                terminal_bearer_source=terminal_bearer,
                metadata_service=metadata_service,
                ug_provisioner=ug_provisioner,
                terminal_manager=terminal_manager,
                terminal_auth_modes=auth_modes,
                auth_plugins=started_plugins,
                sandbox_client=sandbox_client,
                prepare_worker=prepare_worker,
            )
        finally:
            await _close_auth_plugins(started_plugins)
            if ug_provisioner is not None:
                await ug_provisioner.aclose()
            if metadata_service is not None:
                await metadata_service.aclose()
            if bearer_sidecar is not None:
                await bearer_sidecar.aclose()
            if sandbox_client is not None:
                with contextlib.suppress(Exception):
                    await sandbox_client.aclose()
            await orchestrator.aclose()
