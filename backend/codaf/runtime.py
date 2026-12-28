"""Production runtime bootstrapper: Lakebase Postgres, the shared services and the main agent.

What only one app runs is started and stopped by its part (``codaf.part``, #394).
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from dataclasses import dataclass, field, replace
from typing import Any

import httpx2
from psycopg import AsyncConnection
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
from codaf.auth.obo_cache import OboTokenCache
from codaf.config import ConfigurationError, Settings
from codaf.db.lakebase import (
    LakebaseOAuthCredentialProvider,
    enforce_tls_conninfo,
    redact_dsn,
)
from codaf.db.migrations import refuse_schema_of_another_install, run_migrations
from codaf.editions import load_parts
from codaf.genie.client import GenieOneClient
from codaf.interfaces.components import (
    COMPONENT_PROVIDER_MODULES,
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
from codaf.interfaces.main_agent import DEFAULT_MAIN_AGENT_MODEL, MainAgent
from codaf.part import CoreServices, PartRuntime
from codaf.protocols import CredentialBroker

logger = logging.getLogger(__name__)

POOL_CHECK_SECONDS = 5.0  # a connection that was cut without a word never answers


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


def make_pool(conninfo: Any) -> AsyncConnectionPool:
    """The app's pool, not yet open. It asks a connection whether it still works before it lends it.

    Nothing is asked while nobody borrows, so an idle app stays silent.
    """

    async def check(conn: AsyncConnection[Any]) -> None:
        try:
            async with asyncio.timeout(POOL_CHECK_SECONDS):
                await AsyncConnectionPool.check_connection(conn)
        except Exception:
            # A restart or a sleep ends them all. One by one, the pool would wait twice as long
            # after each, and give up after about six.
            await pool.drain()
            raise

    pool = AsyncConnectionPool(
        conninfo=conninfo,
        min_size=2,
        max_size=12,
        open=False,
        kwargs={"autocommit": True},
        check=check,
    )
    return pool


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


def _no_target_resolver(ctx: ComponentContext) -> Any:
    raise ValueError("no target_resolver is registered: only the developer app starts runs")


def _no_component(ctx: ComponentContext) -> None:
    return None


def build_component_registry() -> ComponentRegistry:
    """A fresh registry holding today's default factory for every slot."""
    return ComponentRegistry(
        {
            SLOT_BROKER: _default_broker,
            SLOT_SANDBOX_CLIENT: _no_component,
            SLOT_PREPARE_WORKER: _no_component,
            SLOT_TARGET_RESOLVER: _no_target_resolver,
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
    genie: GenieOneClient
    a2ui_engine: A2UIEngine
    obo_token_cache: OboTokenCache
    main_agent: MainAgent | None
    parts: Mapping[str, PartRuntime]  # by part name, in the order they started
    workspace_host: str = ""

    def attach_to(self, main_app: Any, path_a_app: Any | None) -> None:
        """Attach all live services to the main TCP app and, in developer mode, the Path A app."""
        for app in (main_app, path_a_app):
            if app is None:  # #373: the validation app serves no Path A
                continue
            app.state.db_pool = self.pool
            app.state.broker = self.broker
            app.state.a2ui_engine = self.a2ui_engine
            app.state.genie_client = self.genie
        main_app.state.workspace_host = self.workspace_host
        # #182: the chat main agent serves the main TCP app only, never the Path A socket.
        main_app.state.main_agent = self.main_agent
        main_app.state.obo_token_cache = self.obo_token_cache
        for part in self.parts.values():
            part.attach(main_app, path_a_app)

    @property
    def background(self) -> dict[str, Callable[[asyncio.Event], Awaitable[None]]]:
        """What each part runs beside the web server, by task name."""
        return {p.task_name: p.run for p in self.parts.values() if p.task_name is not None}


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
    credential-encryption key can be found or created (#195), and
    ``codaf.db.migrations.SchemaOfAnotherInstallError`` when the database belongs to another
    install (#448); ``codaf.server`` then boots locked.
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
    pool = make_pool(dsn_source)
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
        # #448: before the key, which cannot help on another install's database (run_migrations
        # checks again under its lock). With no key and no database either, this ends the start
        # with the database's message: a locked screen would pass the health check
        async with pool.connection() as conn:
            await refuse_schema_of_another_install(conn)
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
        parts = load_parts(settings)
        components.load_providers(
            (*(m for part in parts for m in part.providers), *COMPONENT_PROVIDER_MODULES)
        )
        component_ctx = ComponentContext(
            settings=settings,
            workspace_host=ws_host,
            pool=pool,
            cred_store=cred_store,
            owner_workspace_user=owner_ws_user,
            model=(
                os.environ.get("CODAF_ORCHESTRATOR_MODEL") or DEFAULT_MAIN_AGENT_MODEL
            ).strip(),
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
        a2ui_engine = A2UIEngine(workspace_host=settings.app_host, db=pool)
        genie = GenieOneClient(
            conn=pool,
            workspace_host=ws_host,
            broker=broker,
            hmac_keys=hmac_keys,
            active_hmac_key_id=active_key_id,
        )
        obo_token_cache = OboTokenCache()
        core = CoreServices(
            context=replace(component_ctx, a2ui_engine=a2ui_engine, genie=genie),
            components=components,
            lease_dsn=dsn_source,
            bearer=obo_token_cache,
            github_client_id=gh_client_id,
            enable_omnigent_host=enable_omnigent_host,
            llm_transport=anthropic_transport,
        )
        running: dict[str, PartRuntime] = {}
        main_agent: MainAgent | None = None
        try:
            agent_ctx = core.context
            for part in parts:
                running[part.name] = part.runtime(core)
                agent_ctx = running[part.name].build() or agent_ctx
            main_agent = components.build(SLOT_MAIN_AGENT, agent_ctx)
            for part_runtime in running.values():
                await part_runtime.start()
            yield BootstrappedRuntime(
                dsn=effective_dsn,
                redacted_dsn=redact_dsn(effective_dsn),
                settings=settings,
                pool=pool,
                install_owner=install_owner,
                cred_store=cred_store,
                broker=broker,
                genie=genie,
                a2ui_engine=a2ui_engine,
                obo_token_cache=obo_token_cache,
                main_agent=main_agent,
                parts=running,
                workspace_host=ws_host,
            )
        finally:
            if main_agent is not None:
                with contextlib.suppress(Exception):
                    await main_agent.aclose()
            async with contextlib.AsyncExitStack() as closing:  # one failure skips no other
                for part_runtime in running.values():
                    closing.push_async_callback(part_runtime.stop)
