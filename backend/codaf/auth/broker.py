"""DB-serialized single-refresh DatabricksCredentialBroker and expiry state machine."""

from __future__ import annotations

import asyncio
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

import httpx
import psycopg

from codaf.auth.cred_store import EncryptedCredentialStore
from codaf.db.pool import DbTarget, acquire_connection

CREDENTIAL_ROW_KEY = "databricks_oauth"
WARNING_LEAD_SECONDS = 7200  # Warn 2 full hours BEFORE launches stop at max_wall_clock
ACCESS_REFRESH_SKEW_SECONDS = 60


class AuthState(StrEnum):
    UNAUTHENTICATED = "UNAUTHENTICATED"
    INTERACTIVE_OBO_ONLY = "INTERACTIVE_OBO_ONLY"
    RUNNING = "RUNNING"
    EXPIRING_SOON = "EXPIRING_SOON"
    PAUSED_AUTH = "PAUSED_AUTH"


@dataclass(frozen=True, slots=True)
class OAuthTokenBundle:
    access_token: str
    refresh_token: str
    access_expires_at: float
    session_expires_at: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "access_token": self.access_token,
            "refresh_token": self.refresh_token,
            "access_expires_at": self.access_expires_at,
            "session_expires_at": self.session_expires_at,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> OAuthTokenBundle:
        return cls(
            access_token=str(data["access_token"]),
            refresh_token=str(data["refresh_token"]),
            access_expires_at=float(data["access_expires_at"]),
            session_expires_at=float(data["session_expires_at"]),
        )


def compute_auth_state(
    *,
    has_session: bool,
    remaining_ttl_seconds: int,
    max_wall_clock_seconds: int,
    obo_available: bool = False,
) -> AuthState:
    """Compute global auth state; warning fires at T-(max_wall_clock + 2h)."""
    if not has_session:
        return AuthState.INTERACTIVE_OBO_ONLY if obo_available else AuthState.UNAUTHENTICATED
    if remaining_ttl_seconds <= 0:
        return AuthState.PAUSED_AUTH
    warn_threshold = max_wall_clock_seconds + WARNING_LEAD_SECONDS
    if remaining_ttl_seconds < warn_threshold:
        return AuthState.EXPIRING_SOON
    return AuthState.RUNNING


class DatabricksCredentialBroker:
    """Single-refresh owner for Databricks device-code OAuth tokens with persist-before-use."""

    def __init__(
        self,
        *,
        conn: DbTarget,
        cred_store: EncryptedCredentialStore,
        token_endpoint: str,
        client_id: str = "",
        max_wall_clock_seconds: int = 14400,
        obo_available: bool = True,
        enable_offline_oauth: bool = True,
        transport: httpx.AsyncBaseTransport | httpx.BaseTransport | None = None,
        clock: Callable[[], float] | None = None,
        invalid_grant_backoff_seconds: float = 0.5,
        credential_key: str = CREDENTIAL_ROW_KEY,
    ) -> None:
        self._conn = conn
        self._credential_key = credential_key
        self._store = cred_store
        self._token_endpoint = token_endpoint
        self._client_id = client_id
        self._max_wall_clock_seconds = max_wall_clock_seconds
        self._obo_available = obo_available
        self._enable_offline_oauth = enable_offline_oauth
        self._transport = transport
        self._clock = time.time if clock is None else clock
        self._invalid_grant_backoff = invalid_grant_backoff_seconds
        self._local_lock = asyncio.Lock()
        self._in_memory_bundle: OAuthTokenBundle | None = None
        self._model_serving_token: tuple[str, float] | None = None
        self._paused_due_to_error = False
        # A rotated single-use bundle the IdP issued but Postgres hasn't committed yet. It is
        # authoritative (the IdP already consumed the stored refresh token), so it is persisted
        # before anything else touches the session.
        self._unpersisted: OAuthTokenBundle | None = None

    async def remaining_ttl_seconds(self) -> int:
        if not self._enable_offline_oauth:
            return 0
        if self._paused_due_to_error:
            return 0
        raw, _ = await self._store.load(self._credential_key)
        bundle = OAuthTokenBundle.from_dict(raw) if raw is not None else self._in_memory_bundle
        if bundle is None:
            return 0
        return max(0, int(bundle.session_expires_at - self._clock()))

    async def auth_state(self) -> str:
        if not self._enable_offline_oauth:
            return (
                AuthState.INTERACTIVE_OBO_ONLY.value
                if self._obo_available
                else AuthState.UNAUTHENTICATED.value
            )
        if self._paused_due_to_error:
            return AuthState.PAUSED_AUTH.value
        raw, _ = await self._store.load(self._credential_key)
        has_session = raw is not None or self._in_memory_bundle is not None
        ttl = await self.remaining_ttl_seconds()
        return compute_auth_state(
            has_session=has_session,
            remaining_ttl_seconds=ttl,
            max_wall_clock_seconds=self._max_wall_clock_seconds,
            obo_available=self._obo_available,
        ).value

    async def get_access_token(
        self, *, min_valid_seconds: float = ACCESS_REFRESH_SKEW_SECONDS
    ) -> str:
        """Return a valid short-lived access token, serializing refresh via Postgres FOR UPDATE."""
        return (await self._valid_bundle(min_valid_seconds)).access_token

    async def get_access_bearer(
        self, *, min_valid_seconds: float = ACCESS_REFRESH_SKEW_SECONDS
    ) -> tuple[str, float]:
        """`(access_token, access_expires_at)` valid for at least ``min_valid_seconds``.

        A background refresher asks for more than the default skew so the single-use refresh
        token rotates *before* any consumer cache could outlive the access token.
        """
        bundle = await self._valid_bundle(min_valid_seconds)
        return bundle.access_token, bundle.access_expires_at

    async def forget_session(self) -> bool:
        """Wipe the stored refresh-token row and every in-memory copy. True if a row existed."""
        async with self._local_lock:
            deleted = await self._store.delete(self._credential_key)
            self._unpersisted = None
            self._in_memory_bundle = None
            self._model_serving_token = None
            self._paused_due_to_error = False
            return deleted

    async def adopt_session(self, bundle: OAuthTokenBundle) -> int:
        """Store a freshly issued session (a new sign-in), replacing any earlier one.

        The row is saved before the broker hands out the new access token, and a PAUSED_AUTH left
        by the previous session is cleared. Returns the stored row version.
        """
        async with self._local_lock:
            version = await self._store.save(self._credential_key, bundle.to_dict())
            self._unpersisted = None
            self._model_serving_token = None
            self._in_memory_bundle = bundle
            self._paused_due_to_error = False
            return version

    async def _valid_bundle(self, min_valid_seconds: float) -> OAuthTokenBundle:
        if not self._enable_offline_oauth:
            raise RuntimeError(
                "Offline OAuth broker is disabled (INTERACTIVE_OBO_ONLY); use request OBO token"
            )
        min_valid = max(float(ACCESS_REFRESH_SKEW_SECONDS), float(min_valid_seconds))
        async with self._local_lock:
            now = self._clock()
            async with acquire_connection(self._conn) as tx_conn, tx_conn.transaction():
                load_kwargs: dict[str, Any] = {"for_update": True}
                if tx_conn is not self._conn:
                    load_kwargs["conn"] = tx_conn
                raw, version = await self._store.load(self._credential_key, **load_kwargs)
                if raw is None and self._in_memory_bundle is None:
                    raise RuntimeError("No Databricks OAuth session configured (UNAUTHENTICATED)")
                bundle = (
                    OAuthTokenBundle.from_dict(raw) if raw is not None else self._in_memory_bundle
                )
                assert bundle is not None
                pending = self._unpersisted
                if pending is not None and raw is not None:
                    # Finish the commit an earlier rotation lost, before using or refreshing.
                    version = await self._persist_with_retry(
                        pending, expected_version=version, conn=tx_conn
                    )
                    self._unpersisted = None
                    bundle = pending

                if bundle.session_expires_at <= now:
                    self._paused_due_to_error = True
                    raise RuntimeError("Databricks OAuth session expired (PAUSED_AUTH)")

                if bundle.access_expires_at > now + min_valid:
                    self._paused_due_to_error = False
                    self._in_memory_bundle = bundle
                    return bundle

                # Refresh single-use rotating refresh token under DB row lock
                refreshed = await self._refresh_with_idp(bundle)
                if refreshed is None:
                    # invalid_grant: release tx, backoff, re-read in case sibling refreshed
                    pass
                else:
                    # Retain immediately in memory so a failed or cancelled DB write never
                    # drops the only copy of the new single-use refresh token.
                    self._in_memory_bundle = refreshed
                    self._unpersisted = refreshed
                    self._paused_due_to_error = False
                    await self._persist_with_retry(
                        refreshed,
                        expected_version=version,
                        conn=tx_conn,
                    )
                    self._unpersisted = None
                    return refreshed

            # Backoff & re-read after invalid_grant before marking PAUSED_AUTH
            await asyncio.sleep(self._invalid_grant_backoff)
            reread, _ = await self._store.load(self._credential_key)
            if reread is not None:
                candidate = OAuthTokenBundle.from_dict(reread)
                if candidate.access_expires_at > self._clock() + min_valid:
                    self._in_memory_bundle = candidate
                    self._paused_due_to_error = False
                    return candidate

            # The refresh token is dead: never hand out the old access token again.
            self._in_memory_bundle = None
            self._paused_due_to_error = True
            raise RuntimeError("Databricks refresh rejected with invalid_grant (PAUSED_AUTH)")

    async def get_model_serving_token(self, *, max_ttl_seconds: int = 3600) -> str:
        """Issue a short-lived (<= 1h) model-serving-scoped token for apiKeyHelper (#35)."""
        capped_ttl = max(60, min(max_ttl_seconds, 3600))
        async with self._local_lock:
            now = self._clock()
            if (
                self._model_serving_token is not None
                and self._model_serving_token[1] > now + ACCESS_REFRESH_SKEW_SECONDS
            ):
                return self._model_serving_token[0]

            async with acquire_connection(self._conn) as tx_conn, tx_conn.transaction():
                load_kwargs: dict[str, Any] = {"for_update": True}
                if tx_conn is not self._conn:
                    load_kwargs["conn"] = tx_conn
                raw, version = await self._store.load(self._credential_key, **load_kwargs)
                if raw is None and self._in_memory_bundle is None:
                    raise RuntimeError("No Databricks OAuth session configured (UNAUTHENTICATED)")
                bundle = (
                    OAuthTokenBundle.from_dict(raw) if raw is not None else self._in_memory_bundle
                )
                assert bundle is not None
                if bundle.session_expires_at <= now:
                    self._paused_due_to_error = True
                    raise RuntimeError("Databricks OAuth session expired (PAUSED_AUTH)")

                scoped = await self._refresh_with_idp(bundle, scope="model-serving")
                if scoped is None:
                    self._paused_due_to_error = True
                    raise RuntimeError("Scoped model-serving token refresh rejected")

                # Persist rotated refresh token while keeping main access_token intact
                rotated = OAuthTokenBundle(
                    access_token=bundle.access_token,
                    refresh_token=scoped.refresh_token,
                    access_expires_at=bundle.access_expires_at,
                    session_expires_at=bundle.session_expires_at,
                )
                self._in_memory_bundle = rotated
                self._unpersisted = rotated
                await self._persist_with_retry(rotated, expected_version=version, conn=tx_conn)
                self._unpersisted = None
                expires_at = min(scoped.access_expires_at, now + capped_ttl)
                self._model_serving_token = (scoped.access_token, expires_at)
                return scoped.access_token

    async def _refresh_with_idp(
        self,
        bundle: OAuthTokenBundle,
        *,
        scope: str | None = None,
    ) -> OAuthTokenBundle | None:
        form: dict[str, str] = {
            "grant_type": "refresh_token",
            "client_id": self._client_id,
            "refresh_token": bundle.refresh_token,
        }
        if scope:
            form["scope"] = scope
        async with httpx.AsyncClient(transport=self._transport, timeout=30.0) as client:
            resp = await client.post(self._token_endpoint, data=form)
        if resp.status_code == 400:
            try:
                if resp.json().get("error") == "invalid_grant":
                    return None
            except Exception:  # noqa: S110
                pass
        if resp.status_code >= 400:
            # Never echo the IdP body: it reaches every broker consumer's exception text.
            try:
                err = str(resp.json().get("error") or "")
            except Exception:
                err = ""
            code = err if re.fullmatch(r"[a-z_]{1,40}", err) else "unknown"
            raise RuntimeError(f"Databricks OIDC refresh failed ({resp.status_code}, {code})")
        data = resp.json()
        now = self._clock()
        expires_in = int(data.get("expires_in", 3600))
        return OAuthTokenBundle(
            access_token=str(data["access_token"]),
            refresh_token=str(data.get("refresh_token") or bundle.refresh_token),
            access_expires_at=now + expires_in,
            session_expires_at=bundle.session_expires_at,
        )

    async def _persist_with_retry(
        self,
        bundle: OAuthTokenBundle,
        *,
        expected_version: int,
        conn: psycopg.AsyncConnection | None = None,
        attempts: int = 3,
    ) -> int:
        last_exc: Exception | None = None
        for _ in range(attempts):
            try:
                if conn is not None and conn is not self._conn:
                    return await self._store.save(
                        self._credential_key,
                        bundle.to_dict(),
                        expected_version=expected_version,
                        conn=conn,
                    )
                return await self._store.save(
                    self._credential_key,
                    bundle.to_dict(),
                    expected_version=expected_version,
                )
            except Exception as exc:  # psycopg errors are not OSError: retry those too
                last_exc = exc
                await asyncio.sleep(0.01)
        assert last_exc is not None
        raise last_exc
