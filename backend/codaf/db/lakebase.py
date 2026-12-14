"""Lakebase Postgres TLS enforcement, DSN redaction, and App SP OAuth credential refresh (#41)."""

from __future__ import annotations

import asyncio
import ipaddress
import time
from collections.abc import Callable
from typing import Any

import certifi
import httpx
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from codaf.config import ConfigurationError

_LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1", ""})
_REFRESH_SKEW_SECONDS = 60.0


def _is_local_pg_host(host: str | None) -> bool:
    if not host:
        return True
    cleaned = host.strip().lower()
    if cleaned in _LOCAL_HOSTS or cleaned.startswith("/"):
        return True
    try:
        return ipaddress.ip_address(cleaned).is_loopback
    except ValueError:
        return False


_DISALLOWED_WEAK_SSLMODES = frozenset({"disable", "allow", "prefer"})


def enforce_tls_conninfo(dsn: str, *, dev_mode: bool = False) -> str:
    """Enforce sslmode=verify-full + sslrootcert=system for remote prod Postgres (#41)."""
    params = conninfo_to_dict(dsn)
    host = str(params.get("host") or "").strip()
    if dev_mode or _is_local_pg_host(host):
        return dsn
    raw_ssl = str(params.get("sslmode") or "").strip().lower()
    if raw_ssl in _DISALLOWED_WEAK_SSLMODES:
        raise ConfigurationError(
            f"Remote Lakebase Postgres requires sslmode=verify-full in production (got {raw_ssl!r})"
        )
    # Upgrade empty / Databricks Apps injected PGSSLMODE=require / verify-ca -> verify-full
    # Use certifi's CA bundle so manylinux psycopg-binary verifies Let's Encrypt / cloud CAs cleanly
    params["sslmode"] = "verify-full"
    if not str(params.get("sslrootcert") or "").strip():
        params["sslrootcert"] = certifi.where()
    return make_conninfo(**params)


def redact_dsn(dsn: str) -> str:
    """Return a safe, password-free representation of a Postgres DSN/conninfo string."""
    try:
        params = conninfo_to_dict(dsn)
    except Exception:
        return "<redacted-dsn>"
    if "password" in params:
        params["password"] = "***"  # noqa: S105
    return make_conninfo(**params)


class LakebaseOAuthCredentialProvider:
    """Mints and caches short-lived Databricks App SP OAuth tokens for Lakebase Postgres."""

    def __init__(
        self,
        *,
        workspace_host: str,
        client_id: str,
        client_secret: str,
        scope: str = "postgres",
        endpoint: str | None = None,
        transport: httpx.AsyncBaseTransport | httpx.BaseTransport | None = None,
        clock: Callable[[], float] | None = None,
    ) -> None:
        base = workspace_host.strip().rstrip("/")
        if base and not base.startswith(("http://", "https://")):
            base = f"https://{base}"
        self._workspace_host = base
        self._token_endpoint = f"{base}/oidc/v1/token"
        self._pg_cred_endpoint = f"{base}/api/2.0/postgres/credentials"
        self._client_id = client_id
        self._client_secret = client_secret
        self._scope = scope
        self._endpoint = (endpoint or "").strip() or None
        self._transport = transport
        self._clock = time.time if clock is None else clock
        self._lock = asyncio.Lock()
        self._cached_token: str | None = None
        self._expires_at: float = 0.0

    def __repr__(self) -> str:
        return (
            f"LakebaseOAuthCredentialProvider(token_endpoint={self._token_endpoint!r}, "
            f"client_id={self._client_id!r}, endpoint={self._endpoint!r})"
        )

    async def get_password(self) -> str:
        """Return a valid short-lived Lakebase Postgres OAuth credential for the App SP."""
        now = self._clock()
        if self._cached_token and now + _REFRESH_SKEW_SECONDS < self._expires_at:
            return self._cached_token
        async with self._lock:
            now = self._clock()
            if self._cached_token and now + _REFRESH_SKEW_SECONDS < self._expires_at:
                return self._cached_token
            async with httpx.AsyncClient(transport=self._transport, timeout=15.0) as client:
                resp = await client.post(
                    self._token_endpoint,
                    auth=(self._client_id, self._client_secret),
                    data={"grant_type": "client_credentials", "scope": self._scope},
                )
                if resp.status_code >= 400:
                    raise RuntimeError(
                        f"Lakebase SP OAuth token request failed ({resp.status_code})"
                    )
                data: dict[str, Any] = resp.json()
                token = str(data.get("access_token") or "").strip()
                if not token:
                    raise RuntimeError("Lakebase SP OAuth returned empty access_token")
                expires_in = int(data.get("expires_in", 3600))

                # Autoscaling Lakebase exchanges the SP bearer token for a scoped PG credential
                if self._endpoint:
                    pg_resp = await client.post(
                        self._pg_cred_endpoint,
                        headers={"Authorization": f"Bearer {token}"},
                        json={"endpoint": self._endpoint},
                    )
                    if pg_resp.status_code >= 400:
                        raise RuntimeError(
                            f"Lakebase generate_database_credential failed ({pg_resp.status_code})"
                        )
                    pg_data: dict[str, Any] = pg_resp.json()
                    pg_token = str(pg_data.get("token") or "").strip()
                    if not pg_token:
                        raise RuntimeError(
                            "Lakebase generate_database_credential returned empty token"
                        )
                    token = pg_token
                    expires_in = min(expires_in, 3000)

            self._cached_token = token
            self._expires_at = self._clock() + max(60, expires_in)
            return token
