"""Production runtime bootstrapper wiring Lakebase Postgres, worker, orchestrator & Path A."""

from __future__ import annotations

import asyncio
import contextlib
import os
import secrets
from collections.abc import AsyncIterator, Mapping
from dataclasses import dataclass, field
from typing import Any

import httpx2
from psycopg.conninfo import make_conninfo
from psycopg_pool import AsyncConnectionPool

from codaf.a2ui.engine import A2UIEngine
from codaf.auth.broker import DatabricksCredentialBroker
from codaf.auth.cred_store import (
    EncryptedCredentialStore,
    derive_keyring,
    derive_legacy_sha256_keys,
)
from codaf.config import ConfigurationError, Settings
from codaf.db.lakebase import (
    LakebaseOAuthCredentialProvider,
    enforce_tls_conninfo,
    redact_dsn,
)
from codaf.db.leader import WORKER_ADVISORY_LOCK_KEY, PostgresLeaderLease
from codaf.db.migrations import run_migrations
from codaf.db.webauthn_store import PostgresWebAuthnStore
from codaf.genie.client import GenieOneClient
from codaf.github.vault import GitHubTokenVault
from codaf.llm.orchestrator import AnthropicOrchestrator
from codaf.omnigent.supervisor import OmnigentHostSupervisor
from codaf.protocols import CredentialBroker
from codaf.worker.loop import FactoryWorker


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

    async def run_worker_loop(
        self,
        stop_event: asyncio.Event,
        *,
        tick_interval_seconds: float = 60.0,
    ) -> None:
        """Run the fenced single-writer background worker loop with immediate wake_event."""
        await self.worker.start_leader(WORKER_ADVISORY_LOCK_KEY)
        try:
            while not stop_event.is_set():
                self.worker.wake_event.clear()
                await self.worker.tick()
                stop_wait = asyncio.create_task(stop_event.wait())
                wake_wait = asyncio.create_task(self.worker.wake_event.wait())
                try:
                    await asyncio.wait(
                        [stop_wait, wake_wait],
                        timeout=tick_interval_seconds,
                        return_when=asyncio.FIRST_COMPLETED,
                    )
                finally:
                    stop_wait.cancel()
                    wake_wait.cancel()
                    with contextlib.suppress(asyncio.CancelledError):
                        await stop_wait
                    with contextlib.suppress(asyncio.CancelledError):
                        await wake_wait
        finally:
            await self.worker.stop()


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
    ).rstrip("/")
    raw_key = (
        cred_key
        or os.environ.get("CODAF_CRED_KEY")
        or (secrets.token_hex(32) if settings.dev_mode else "")
    )
    if not raw_key:
        raise ValueError("CODAF_CRED_KEY must be set in production for codaf.credentials")

    gh_client_id = github_client_id or os.environ.get("CODAF_GITHUB_CLIENT_ID") or "codaf-app"
    active_key_id, aead_keys, hmac_keys = derive_keyring(raw_key)
    legacy_aead_keys = derive_legacy_sha256_keys(raw_key)
    row_hmac_key = hmac_keys[active_key_id]
    effective_dsn = enforce_tls_conninfo(dsn, dev_mode=settings.dev_mode)

    # Optional short-lived App SP OAuth credential refresh for Lakebase Postgres
    sp_client_id = (os.environ.get("DATABRICKS_CLIENT_ID") or "").strip()
    sp_client_secret = (os.environ.get("DATABRICKS_CLIENT_SECRET") or "").strip()
    sp_provider = (
        LakebaseOAuthCredentialProvider(
            workspace_host=ws_host,
            client_id=sp_client_id,
            client_secret=sp_client_secret,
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
        broker: CredentialBroker = broker_override or DatabricksCredentialBroker(
            conn=pool,
            cred_store=cred_store,
            token_endpoint=f"{ws_host}/oidc/v1/token",
            client_id=settings.oauth_client_id or "",
            obo_available=True,
            enable_offline_oauth=settings.enable_offline_oauth,
        )
        github_vault = GitHubTokenVault(client_id=gh_client_id)
        a2ui_engine = A2UIEngine(workspace_host=settings.app_host, db=pool)
        genie = GenieOneClient(
            conn=pool,
            workspace_host=ws_host,
            broker=broker,
            hmac_keys=hmac_keys,
            active_hmac_key_id=active_key_id,
        )
        orchestrator = AnthropicOrchestrator(
            conn=pool,
            workspace_host=ws_host,
            a2ui_engine=a2ui_engine,
            broker=broker,
            genie=genie,
            transport=orchestrator_transport,
        )
        worker = FactoryWorker(
            conn=pool,
            lease=PostgresLeaderLease(dsn_source),
            broker=broker,
        )
        omni_sup = (
            OmnigentHostSupervisor(
                enabled=True,
                server_url=f"{ws_host}/omnigent",
                lease=PostgresLeaderLease(dsn_source),
                broker=broker,
            )
            if enable_omnigent_host
            else None
        )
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
        )
