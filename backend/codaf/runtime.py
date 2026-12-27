"""Production runtime bootstrapper wiring Lakebase Postgres, worker, main agent & Path A."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
from collections.abc import AsyncIterator, Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import httpx2
from psycopg.conninfo import make_conninfo
from psycopg_pool import AsyncConnectionPool

from codaf.a2ui.engine import A2UIEngine
from codaf.auth.broker import DatabricksCredentialBroker
from codaf.auth.cred_key import (
    SdkSecretsBackend,
    SecretsBackend,
    postgres_advisory_lock,
    resolve_cred_key,
    verify_key_checks,
)
from codaf.auth.cred_store import (
    EncryptedCredentialStore,
    derive_csrf_secret,
    derive_keyring,
    derive_legacy_sha256_keys,
)
from codaf.auth.install_owner import (
    CreatorLookup,
    InstallOwnerBinding,
    app_service_principal_client,
)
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
from codaf.execution.sandbox import build_default_target_resolver
from codaf.genie.client import GenieOneClient
from codaf.github.vault import GitHubTokenVault
from codaf.interfaces.components import (
    SLOT_BROKER,
    SLOT_MAIN_AGENT,
    SLOT_PREPARE_WORKER,
    SLOT_PUBLISHER,
    SLOT_SANDBOX_CLIENT,
    SLOT_TARGET_RESOLVER,
    ComponentContext,
    ComponentFactory,
    ComponentRegistry,
)
from codaf.interfaces.main_agent import MainAgent
from codaf.interfaces.sandbox import SandboxClient
from codaf.interfaces.worker import PrepareWorker
from codaf.llm.ticket_drafter import TicketDrafter
from codaf.omnigent.supervisor import OmnigentHostSupervisor
from codaf.protocols import CredentialBroker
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
        client_id="",
        obo_available=True,
        # OBO only: the `broker` provider (auth/secure_code.py) is the offline session
        enable_offline_oauth=False,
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
            SLOT_MAIN_AGENT: _no_component,
        }
    )


COMPONENTS: ComponentRegistry = build_component_registry()


def register_component(name: str, factory: ComponentFactory) -> None:
    """Register ``factory`` for slot ``name`` (``broker``, ``sandbox_client``, ``prepare_worker``,
    ``target_resolver``, ``publisher``, ``main_agent``) in the process registry used by
    ``bootstrap_runtime``.

    Provider modules should prefer ``register_components(registry)`` (see
    ``codaf.interfaces.components``) so they never import this module.
    """
    COMPONENTS.register(name, factory)


@dataclass(slots=True)
class BootstrappedRuntime:
    """Container holding all wired production services backed by Lakebase Postgres pool."""

    dsn: str = field(repr=False)
    redacted_dsn: str
    # The settings to serve with: the CSRF secret derived from the credential key (#336)
    settings: Settings
    pool: AsyncConnectionPool
    install_owner: InstallOwnerBinding
    cred_store: EncryptedCredentialStore
    broker: CredentialBroker
    # #373: None in the validation app (developer mode off), as is every slot built for runs
    github_vault: GitHubTokenVault | None
    genie: GenieOneClient
    a2ui_engine: A2UIEngine
    ticket_drafter: TicketDrafter
    worker: FactoryWorker | None
    omnigent_supervisor: OmnigentHostSupervisor | None
    obo_token_cache: OboTokenCache | None = None
    bearer_sidecar: TerminalBearerSidecar | None = None
    terminal_bearer_source: TerminalBearerSource | None = None
    metadata_service: TerminalMetadataService | None = None
    ug_provisioner: UgTerminalProvisioner | None = None
    terminal_manager: PtySessionManager | None = None
    sandbox_client: SandboxClient | None = None
    prepare_worker: PrepareWorker | None = None
    main_agent: MainAgent | None = None
    workspace_host: str = ""

    def attach_to(self, main_app: Any, path_a_app: Any | None) -> None:
        """Attach all live services to the main TCP app and, in developer mode, the Path A app."""
        for app in (main_app, path_a_app):
            if app is None:  # #373: the validation app serves no Path A
                continue
            app.state.db_pool = self.pool
            app.state.broker = self.broker
            app.state.a2ui_engine = self.a2ui_engine
            app.state.ticket_drafter = self.ticket_drafter
            app.state.genie_client = self.genie
        main_app.state.workspace_host = self.workspace_host
        main_app.state.github_vault = self.github_vault
        main_app.state.worker = self.worker
        main_app.state.omnigent_supervisor = self.omnigent_supervisor
        # The install readout (#163): /api/setup/status and AgentView.install (#278)
        main_app.state.sandbox_client = self.sandbox_client
        main_app.state.prepare_worker = self.prepare_worker
        # #182: the chat main agent serves the main TCP app only, never the Path A socket.
        main_app.state.main_agent = self.main_agent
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

    async def run_worker_loop(
        self,
        stop_event: asyncio.Event,
        *,
        tick_interval_seconds: float = 60.0,
        retry_backoff_seconds: float = 1.0,
    ) -> None:
        """Supervised worker + Omnigent loop with standby, backoff & automatic lease recovery."""
        if self.worker is None:
            raise RuntimeError("this build has no worker (developer mode is off)")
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
    anthropic_transport: httpx2.AsyncBaseTransport | None = None,
    creator_lookup: CreatorLookup | None = None,
    secrets_backend: SecretsBackend | None = None,
) -> AsyncIterator[BootstrappedRuntime]:
    """Connect AsyncConnectionPool to Postgres, run migrations, and yield BootstrappedRuntime.

    Raises ``codaf.auth.cred_key.CredKeyUnavailableError`` before anything is served when no
    credential-encryption key can be found or created (#195); ``codaf.server`` then boots locked.
    """
    ws_host = (
        workspace_host or os.environ.get("DATABRICKS_HOST") or f"https://{settings.app_host}"
    ).strip().rstrip("/")
    if ws_host and not ws_host.startswith(("http://", "https://")):
        ws_host = f"https://{ws_host}"
    gh_client_id = (github_client_id or os.environ.get("CODAF_GITHUB_CLIENT_ID") or "").strip()
    app_name = (os.environ.get("DATABRICKS_APP_NAME") or "").strip()
    if secrets_backend is None and app_name:
        sp_client = app_service_principal_client()
        if sp_client is not None:
            secrets_backend = SdkSecretsBackend(sp_client, app_name)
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
        # #195 / §6.5: the key lives in a secret scope (or the env), never in Lakebase; the pool
        # only serialises its first-boot creation across instances.
        resolved_key = await resolve_cred_key(
            app_name=app_name,
            backend=secrets_backend,
            explicit=cred_key,
            dev_mode=settings.dev_mode,
            lock=lambda: postgres_advisory_lock(pool),
        )
        raw_key = resolved_key.spec
        active_key_id, aead_keys, hmac_keys = derive_keyring(raw_key)
        legacy_aead_keys = derive_legacy_sha256_keys(raw_key)
        row_hmac_key = hmac_keys[active_key_id]
        logger.info("Credential-encryption key source: %s", resolved_key.source)
        if not settings.csrf_secret_pinned:
            # #336: from the persisted key, so a restart keeps every open page's CSRF token
            # valid (a dev key, new on every start, still gives a new secret each time)
            settings = replace(settings, csrf_secret=derive_csrf_secret(raw_key, app_name))
        async with pool.connection() as mig_conn:
            await run_migrations(
                mig_conn,
                app_sp_role=app_sp_role if not settings.dev_mode else None,
                hmac_backfill=(active_key_id, row_hmac_key),
            )
            if resolved_key.source != "dev":  # a dev key is new on every start
                # A key that cannot open the sealed rows locks the install (raises before serving)
                await verify_key_checks(mig_conn, raw_key)
        cred_store = EncryptedCredentialStore(
            pool,
            active_key_id=active_key_id,
            keys=aead_keys,
            legacy_keys=legacy_aead_keys,
        )
        # #189: the configured owner, else the stored claim, else the Apps API creator (the
        # only identity that can claim).
        install_owner = await InstallOwnerBinding.boot(
            settings, db=pool, creator_lookup=creator_lookup
        )
        owner_ws_user = install_owner.workspace_user or "owner"
        components = COMPONENTS
        components.load_providers()
        component_ctx = ComponentContext(
            settings=settings,
            workspace_host=ws_host,
            pool=pool,
            cred_store=cred_store,
            owner_workspace_user=owner_ws_user,
        )
        # #373: the validation app has no secure-code sign-in, so its broker is OBO only: a
        # session an earlier version stored is never read or used, as nobody could sign it out.
        broker: CredentialBroker = broker_override or (
            components.build(SLOT_BROKER, component_ctx)
            if settings.developer_mode
            else _default_broker(component_ctx)
        )
        if not settings.developer_mode and getattr(broker, "uses_stored_sign_in", False):
            raise ConfigurationError(
                "The app was built with a stored sign-in service while developer mode is off. The "
                "validation app has no way to sign it out, so it does not start."
            )
        component_ctx = replace(component_ctx, broker=broker)
        github_vault = GitHubTokenVault(client_id=gh_client_id) if settings.developer_mode else None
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
        ticket_drafter = TicketDrafter(
            conn=pool,
            workspace_host=ws_host,
            broker=broker,
            model=orchestrator_model,
            transport=anthropic_transport,
        )
        sandbox_client: SandboxClient | None = None
        prepare_worker: PrepareWorker | None = None
        worker: FactoryWorker | None = None
        if settings.developer_mode:
            sandbox_client = components.build(SLOT_SANDBOX_CLIENT, component_ctx)
            component_ctx = replace(component_ctx, sandbox_client=sandbox_client)
            prepare_worker = components.build(SLOT_PREPARE_WORKER, component_ctx)
            component_ctx = replace(component_ctx, prepare_worker=prepare_worker)
            target_resolver = components.build(SLOT_TARGET_RESOLVER, component_ctx)
            worker = FactoryWorker(
                conn=pool,
                lease=PostgresLeaderLease(dsn_source),
                broker=broker,
                target_resolver=target_resolver,
                publisher=components.build(SLOT_PUBLISHER, component_ctx),
            )
        main_agent = components.build(
            SLOT_MAIN_AGENT,
            replace(
                component_ctx, a2ui_engine=a2ui_engine, genie=genie, ticket_drafter=ticket_drafter
            ),
        )
        omni_enabled = settings.developer_mode and bool(
            enable_omnigent_host or settings.enable_omnigent_host
        )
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
        if settings.enable_terminal:
            try:
                # One bearer seam (#121) for both terminal auth paths: the 0600 socket behind
                # DATABRICKS_BEARER_COMMAND (ug, claude, codex) and the loopback metadata-service
                # endpoint behind DATABRICKS_AUTH_TYPE=metadata-service (plain `databricks`, SDKs).
                obo_source = obo_bearer_source(obo_token_cache, broker)
                terminal_bearer = TerminalBearerSource(obo_source)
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
        try:
            yield BootstrappedRuntime(
                dsn=effective_dsn,
                redacted_dsn=redact_dsn(effective_dsn),
                settings=settings,
                pool=pool,
                install_owner=install_owner,
                cred_store=cred_store,
                broker=broker,
                github_vault=github_vault,
                genie=genie,
                a2ui_engine=a2ui_engine,
                ticket_drafter=ticket_drafter,
                worker=worker,
                omnigent_supervisor=omni_sup,
                obo_token_cache=obo_token_cache,
                bearer_sidecar=bearer_sidecar,
                terminal_bearer_source=terminal_bearer,
                metadata_service=metadata_service,
                ug_provisioner=ug_provisioner,
                terminal_manager=terminal_manager,
                sandbox_client=sandbox_client,
                prepare_worker=prepare_worker,
                main_agent=main_agent,
                workspace_host=ws_host,
            )
        finally:
            if main_agent is not None:
                with contextlib.suppress(Exception):
                    await main_agent.aclose()
            if ug_provisioner is not None:
                await ug_provisioner.aclose()
            if metadata_service is not None:
                await metadata_service.aclose()
            if bearer_sidecar is not None:
                await bearer_sidecar.aclose()
            if sandbox_client is not None:
                with contextlib.suppress(Exception):
                    await sandbox_client.aclose()
            await ticket_drafter.aclose()
