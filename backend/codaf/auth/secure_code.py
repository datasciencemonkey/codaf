"""'Sign in with secure code': the owner's device-code login, held only by the backend (#138).

PartyFact spec §6.2, AGENTS.md invariant 5. This is the ONE identity module allowed to name the
public ``databricks-cli`` OAuth client and the ``all-apis`` scope; the Marketplace audit rejects
those strings in every other file under ``backend/codaf``.

Flow (Databricks variant of RFC 8628, no polling):

1. Discover ``device_authorization_endpoint`` from ``/oidc/.well-known/oauth-authorization-server``.
   A missing field means device code is not enabled on the workspace; the path is never guessed.
2. ``start()`` asks for a device code and returns only the user code and the verification URL.
   The device code stays in this process.
3. The owner approves in Databricks, which shows a confirmation code. ``confirm()`` sends
   ``device_code`` + ``confirmation_code`` in one token request, up to ``MAX_CONFIRM_TRIES`` times.
4. The tokens go into their own encrypted ``codaf.credentials`` row (``SECURE_CODE_ROW_KEY``)
   through ``DatabricksCredentialBroker.adopt_session``. The broker then serializes the single-use
   refresh-token rotation and saves each rotated token before it is used.

The refresh token never leaves the backend: no response body, browser, disk, subprocess env or
log line carries it (nor the device code, nor an access token).
"""

from __future__ import annotations

import asyncio
import logging
import re
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

import httpx

from codaf.auth.broker import DatabricksCredentialBroker, OAuthTokenBundle
from codaf.interfaces.components import SLOT_BROKER, ComponentContext, ComponentRegistry
from codaf.interfaces.credentials import BrokerCredentialProvider, CredentialProvider

logger = logging.getLogger(__name__)

SECURE_CODE_CLIENT_ID = "databricks-cli"
SECURE_CODE_SCOPES = "all-apis offline_access"
SECURE_CODE_ROW_KEY = "secure_code_user"
SESSION_SECONDS = 24 * 3600  # device-code session cap; then "Sign in again"
MAX_CONFIRM_TRIES = 3
DEVICE_GRANT_TYPE = "urn:ietf:params:oauth:grant-type:device_code"
DISCOVERY_PATH = "/oidc/.well-known/oauth-authorization-server"
NOT_ENABLED_MESSAGE = (
    "Device code sign-in isn't enabled on this workspace. A workspace admin can turn it on in "
    "Workspace settings → Previews → Device code authorization."
)

_SIGNED_IN_STATES = frozenset({"RUNNING", "EXPIRING_SOON"})
_HTTP_TIMEOUT_SECONDS = 20.0


class SecureCodeError(RuntimeError):
    """A sign-in step failed. ``message`` is safe to show; it never holds IdP text or tokens.

    ``restart`` True means the pending flow is gone and the owner must start over.
    """

    def __init__(
        self,
        code: str,
        message: str,
        *,
        tries_left: int | None = None,
        restart: bool = False,
        http_status: int = 400,
    ) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message
        self.tries_left = tries_left
        self.restart = restart
        self.http_status = http_status

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "message": self.message,
            "tries_left": self.tries_left,
            "restart": self.restart,
        }


@dataclass(slots=True)
class _PendingFlow:
    flow_id: str
    device_code: str
    token_endpoint: str
    expires_at: float
    tries_left: int
    user_code: str
    verification_uri: str


def _origin(url: str) -> tuple[str, str]:
    parts = urlsplit(url)
    return parts.scheme.lower(), parts.netloc.lower()


def _normalize_host(workspace_host: str) -> str:
    base = workspace_host.strip().rstrip("/")
    if not base.startswith(("http://", "https://")):
        base = f"https://{base}"
    return base


def _oauth_error(resp: httpx.Response) -> tuple[str, str]:
    try:
        body = resp.json()
    except ValueError:
        return "", ""
    if not isinstance(body, dict):
        return "", ""
    return str(body.get("error") or ""), str(body.get("error_description") or "")


_SERVICE_ATTR = "_secure_code_sign_in"
_PLAIN_OAUTH_CODE = re.compile(r"[a-z_]{1,40}")
_FLOW_ID = re.compile(r"[A-Za-z0-9_-]{8,64}")
_MIN_FLOW_SECONDS = 60
_MAX_FLOW_SECONDS = 1800


def _log_code(err: str) -> str:
    """An IdP ``error`` value safe for a log line (no newlines, bounded): else ``other``."""
    return err if _PLAIN_OAUTH_CODE.fullmatch(err) else ("unknown" if not err else "other")


def sign_in_for(broker: Any) -> SecureCodeSignIn | None:
    """The sign-in service bound to ``broker`` (the ``broker`` slot object), if any."""
    service = getattr(broker, _SERVICE_ATTR, None)
    return service if isinstance(service, SecureCodeSignIn) else None


def secure_code_credential_provider(broker: Any) -> CredentialProvider | None:
    """The ``SECURE_CODE`` CredentialProvider for the ``broker`` slot object, if it is ours.

    Its ``access_token()`` raises ``CredentialUnavailableError`` while signed out or expired and
    never falls back to OBO.
    """
    service = sign_in_for(broker)
    return None if service is None else service.credential_provider


def build_secure_code_broker(ctx: ComponentContext) -> DatabricksCredentialBroker:
    """``broker`` slot factory: the secure-code broker plus its sign-in service.

    Built directly with the public client and offline OAuth on; no setting configures it.
    """
    host = _normalize_host(ctx.workspace_host)
    broker = DatabricksCredentialBroker(
        conn=ctx.pool,
        cred_store=ctx.cred_store,
        token_endpoint=f"{host}/oidc/v1/token",
        client_id=SECURE_CODE_CLIENT_ID,
        obo_available=True,
        enable_offline_oauth=True,
        credential_key=SECURE_CODE_ROW_KEY,
    )
    SecureCodeSignIn(workspace_host=host, broker=broker)
    return broker


def register_components(registry: ComponentRegistry) -> None:
    """Provider hook (``codaf.interfaces.components``): this module owns the ``broker`` slot."""
    registry.register(SLOT_BROKER, build_secure_code_broker)


class SecureCodeSignIn:
    """The owner's secure-code sign-in over one ``DatabricksCredentialBroker``.

    Holds at most one pending flow (a single-owner app); a new ``start()`` replaces it.
    """

    def __init__(
        self,
        *,
        workspace_host: str,
        broker: DatabricksCredentialBroker,
        transport: httpx.AsyncBaseTransport | httpx.BaseTransport | None = None,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._host = _normalize_host(workspace_host)
        self._broker = broker
        self._transport = transport
        self._clock = time.time if clock is None else clock
        self._lock = asyncio.Lock()
        self._flow: _PendingFlow | None = None
        self.credential_provider: CredentialProvider = BrokerCredentialProvider(broker)
        # Bound on the broker so routes find it from ``app.state.broker`` without runtime edits.
        setattr(broker, _SERVICE_ATTR, self)

    @property
    def broker(self) -> DatabricksCredentialBroker:
        return self._broker

    @property
    def workspace_host(self) -> str:
        """The workspace this sign-in is for (the Skills view's UC calls go there, #187)."""
        return self._host

    # ------------------------------------------------------------------ discovery
    def _same_origin(self, url: str) -> bool:
        return bool(url) and _origin(url) == _origin(self._host)

    async def _discover(self, client: httpx.AsyncClient) -> tuple[str, str]:
        try:
            resp = await client.get(f"{self._host}{DISCOVERY_PATH}")
        except httpx.HTTPError as exc:
            raise SecureCodeError(
                "idp_error", "Couldn't reach the workspace sign-in service. Try again.",
                http_status=502,
            ) from exc
        if resp.status_code >= 400:
            raise SecureCodeError(
                "idp_error", "The workspace sign-in service is unavailable. Try again.",
                http_status=502,
            )
        try:
            meta = resp.json()
        except ValueError:
            meta = None
        if not isinstance(meta, dict):
            raise SecureCodeError(
                "idp_error", "The workspace sign-in service sent an unreadable reply.",
                http_status=502,
            )
        device_ep = str(meta.get("device_authorization_endpoint") or "").strip()
        if not device_ep:
            raise SecureCodeError("not_enabled", NOT_ENABLED_MESSAGE, http_status=409)
        token_ep = str(meta.get("token_endpoint") or "").strip()
        if not (self._same_origin(device_ep) and self._same_origin(token_ep)):
            logger.warning("Secure-code discovery named endpoints outside the workspace; refused")
            raise SecureCodeError(
                "idp_error", "The workspace sign-in service sent unexpected endpoints.",
                http_status=502,
            )
        return device_ep, token_ep

    # ------------------------------------------------------------------ flow
    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=self._transport, timeout=_HTTP_TIMEOUT_SECONDS)

    async def start(self) -> dict[str, Any]:
        """Begin a sign-in. Returns the user code and the verification URL only."""
        async with self._lock:
            self._flow = None
            async with self._client() as client:
                device_ep, token_ep = await self._discover(client)
                try:
                    resp = await client.post(
                        device_ep,
                        data={"client_id": SECURE_CODE_CLIENT_ID, "scope": SECURE_CODE_SCOPES},
                    )
                except httpx.HTTPError as exc:
                    raise SecureCodeError(
                        "idp_error", "Couldn't reach the workspace sign-in service. Try again.",
                        http_status=502,
                    ) from exc
            if resp.status_code >= 400:
                err, _ = _oauth_error(resp)
                logger.warning(
                    "Secure-code device authorization failed (%s, %s)",
                    resp.status_code, _log_code(err),
                )
                raise SecureCodeError(
                    "idp_error", "Databricks didn't start the sign-in. Try again.",
                    http_status=502,
                )
            try:
                data = resp.json()
                device_code = str(data["device_code"])
                user_code = str(data["user_code"])
                expires_in = int(data.get("expires_in") or 600)
            except (ValueError, KeyError, TypeError, AttributeError) as exc:
                raise SecureCodeError(
                    "idp_error", "The workspace sign-in service sent an unreadable reply.",
                    http_status=502,
                ) from exc
            verification_uri = str(data.get("verification_uri") or "").strip()
            if not self._same_origin(verification_uri):
                verification_uri = f"{self._host}/device/verification"
            expires_in = min(max(expires_in, _MIN_FLOW_SECONDS), _MAX_FLOW_SECONDS)
            flow = _PendingFlow(
                flow_id=secrets.token_urlsafe(16),
                device_code=device_code,
                token_endpoint=token_ep,
                expires_at=self._clock() + expires_in,
                tries_left=MAX_CONFIRM_TRIES,
                user_code=user_code,
                verification_uri=verification_uri,
            )
            self._flow = flow
            return {
                "state": "code_shown",
                "flow_id": flow.flow_id,
                "user_code": user_code,
                "verification_uri": verification_uri,
                "expires_in": expires_in,
                "tries_left": flow.tries_left,
            }

    def pending_flow(self) -> dict[str, Any] | None:
        """The sign-in waiting for its confirmation code, so a reloaded page can pick it up
        (#220): the opaque flow id, the user code, the verification URL and the expiry (epoch
        seconds). Never the device code."""
        flow = self._flow
        if flow is None or flow.expires_at <= self._clock():
            return None
        return {
            "flow_id": flow.flow_id,
            "user_code": flow.user_code,
            "verification_uri": flow.verification_uri,
            "expires_at": flow.expires_at,
        }

    def _pending(self, flow_id: str) -> _PendingFlow:
        flow = self._flow
        if (
            flow is None
            or not _FLOW_ID.fullmatch(flow_id)
            or not secrets.compare_digest(flow.flow_id, flow_id)
        ):
            raise SecureCodeError(
                "unknown_flow", "This sign-in is no longer active. Start again.", restart=True
            )
        if flow.expires_at <= self._clock():
            self._flow = None
            raise SecureCodeError(
                "flow_expired", "The sign-in code expired. Start again.", restart=True
            )
        return flow

    async def confirm(self, flow_id: str, confirmation_code: str) -> dict[str, Any]:
        """Finish a sign-in with the confirmation code Databricks showed the owner."""
        code = confirmation_code.strip()
        async with self._lock:
            flow = self._pending(flow_id)
            if not code:
                raise SecureCodeError(
                    "invalid_confirmation_code", "Enter the confirmation code.",
                    tries_left=flow.tries_left,
                )
            try:
                async with self._client() as client:
                    resp = await client.post(
                        flow.token_endpoint,
                        data={
                            "grant_type": DEVICE_GRANT_TYPE,
                            "client_id": SECURE_CODE_CLIENT_ID,
                            "device_code": flow.device_code,
                            "confirmation_code": code,
                        },
                    )
            except httpx.HTTPError as exc:
                raise SecureCodeError(
                    "idp_error", "Couldn't reach the workspace sign-in service. Try again.",
                    tries_left=flow.tries_left, http_status=502,
                ) from exc
            if resp.status_code >= 400:
                raise self._confirm_failure(flow, resp)
            self._flow = None
            try:
                data = resp.json()
                access_token = str(data["access_token"])
                refresh_token = str(data.get("refresh_token") or "")
                expires_in = int(data.get("expires_in") or 3600)
            except (ValueError, KeyError, TypeError) as exc:
                raise SecureCodeError(
                    "idp_error", "The workspace sign-in service sent an unreadable reply.",
                    restart=True, http_status=502,
                ) from exc
            if not refresh_token:
                raise SecureCodeError(
                    "idp_error",
                    "Databricks didn't grant offline access, so the sign-in can't be kept.",
                    restart=True, http_status=502,
                )
            now = self._clock()
            try:
                await self._broker.adopt_session(
                    OAuthTokenBundle(
                        access_token=access_token,
                        refresh_token=refresh_token,
                        access_expires_at=now + expires_in,
                        session_expires_at=now + SESSION_SECONDS,
                    )
                )
            except Exception as exc:
                # The exception text may quote the payload: log only its type.
                logger.warning("Secure-code sign-in could not be stored (%s)", type(exc).__name__)
                raise SecureCodeError(
                    "store_error",
                    "CoDAF couldn't save the sign-in. Start again.",
                    restart=True, http_status=503,
                ) from None
            logger.info("Secure-code sign-in completed")
        return await self.status()

    def _confirm_failure(self, flow: _PendingFlow, resp: httpx.Response) -> SecureCodeError:
        err, desc = _oauth_error(resp)
        low = desc.lower()
        if err in {"authorization_pending", "slow_down"}:
            return SecureCodeError(
                "not_approved",
                "Approve the sign-in in Databricks first, then paste the confirmation code.",
                tries_left=flow.tries_left,
            )
        if err == "invalid_request" and "confirmation code" in low:
            flow.tries_left -= 1
            if flow.tries_left <= 0:
                self._flow = None
                return SecureCodeError(
                    "too_many_tries",
                    "That confirmation code didn't match 3 times. Start again.",
                    tries_left=0, restart=True,
                )
            return SecureCodeError(
                "invalid_confirmation_code",
                "That confirmation code didn't match. Check it and try again.",
                tries_left=flow.tries_left,
            )
        if err == "invalid_request" and "device code" in low:
            self._flow = None
            return SecureCodeError(
                "invalid_device_code", "This sign-in code is no longer valid. Start again.",
                restart=True,
            )
        if err == "expired_token":
            self._flow = None
            return SecureCodeError(
                "flow_expired", "The sign-in code expired. Start again.", restart=True
            )
        if err == "access_denied":
            self._flow = None
            return SecureCodeError(
                "access_denied", "The sign-in was declined in Databricks. Start again.",
                restart=True,
            )
        logger.warning(
            "Secure-code token request failed (%s, %s)", resp.status_code, _log_code(err)
        )
        if resp.status_code >= 500:
            return SecureCodeError(
                "idp_error", "The workspace sign-in service is unavailable. Try again.",
                tries_left=flow.tries_left, http_status=502,
            )
        self._flow = None
        return SecureCodeError(
            "idp_error", "Databricks rejected the sign-in. Start again.",
            restart=True, http_status=502,
        )

    # ------------------------------------------------------------------ status
    async def status(self) -> dict[str, Any]:
        """``signed_out`` | ``signed_in`` (with ``renews_until``) | ``sign_in_again``."""
        state = await self._broker.auth_state()
        ttl = await self._broker.remaining_ttl_seconds()
        if state in _SIGNED_IN_STATES and ttl > 0:
            return {
                "state": "signed_in",
                "renews_until": self._clock() + ttl,
                "scopes": SECURE_CODE_SCOPES.split(),
            }
        if state == "PAUSED_AUTH":
            return {"state": "sign_in_again", "renews_until": None, "scopes": []}
        return {"state": "signed_out", "renews_until": None, "scopes": []}

    async def sign_out(self) -> dict[str, Any]:
        """Delete only the secure-code credential row (and drop any pending flow)."""
        async with self._lock:
            self._flow = None
            await self._broker.forget_session()
            logger.info("Secure-code sign-out")
        return await self.status()
