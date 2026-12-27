"""Strictly in-memory GitHubTokenVault with in-process httpx device flow (no workflow scope)."""

from __future__ import annotations

import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import httpx

from codaf.github.errors import (
    GitHubRateLimitError,
    is_rate_limited,
    parse_retry_after_seconds,
    translate_transport_errors,
)
from codaf.github.public_repo import DEFAULT_GITHUB_HOST

DEFAULT_DEVICE_SCOPES: tuple[str, ...] = ("repo", "read:org")
FORBIDDEN_SCOPES = frozenset({"workflow"})
MAX_PENDING_DEVICE_FLOWS = 8


@dataclass(frozen=True, slots=True)
class _PendingDeviceFlow:
    device_code: str
    expires_at: float
    user_code: str
    verification_uri: str


class GitHubAuthError(PermissionError):
    """Raised on missing, invalid, or overly-broad (e.g. workflow-scoped) GitHub auth."""


class GitHubUnconfiguredError(GitHubAuthError):
    """Raised when CODAF_GITHUB_CLIENT_ID is not configured on the runtime."""


class GitHubAlreadyConnectedError(GitHubAuthError):
    """Raised when a sign-in starts while the vault already holds a token (#220)."""


_PLACEHOLDER_GITHUB_CLIENT_IDS = frozenset(
    {"", "unconfigured", "codaf-app", "codaf-unconfigured"}
)


@dataclass(frozen=True, slots=True)
class GitHubIdentity:
    login: str
    name: str
    email: str


def api_base_url(host: str = DEFAULT_GITHUB_HOST) -> str:
    cleaned = host.strip().lower().rstrip("/")
    if cleaned in {"github.com", "https://github.com"}:
        return "https://api.github.com"
    if not cleaned.startswith("http"):
        cleaned = f"https://{cleaned}"
    return f"{cleaned}/api/v3"


def web_base_url(host: str = DEFAULT_GITHUB_HOST) -> str:
    cleaned = host.strip().lower().rstrip("/")
    if not cleaned.startswith("http"):
        cleaned = f"https://{cleaned}"
    return cleaned


class GitHubTokenVault:
    """Holds the owner's GitHub OAuth token strictly in FastAPI process memory.

    Never writes to disk, ~/.config/gh/hosts.yml, Lakebase, or subprocess environments.
    """

    def __init__(
        self,
        *,
        client_id: str,
        host: str = DEFAULT_GITHUB_HOST,
        transport: httpx.AsyncBaseTransport | httpx.BaseTransport | None = None,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._client_id = client_id
        self._host = host
        self._transport = transport
        self._clock = time.time if clock is None else clock
        self._token: str | None = None
        self._scopes: tuple[str, ...] = ()
        self._identity: GitHubIdentity | None = None
        self._pending_flows: dict[str, _PendingDeviceFlow] = {}

    @property
    def host(self) -> str:
        return self._host

    @property
    def identity(self) -> GitHubIdentity | None:
        return self._identity

    @property
    def configured(self) -> bool:
        return self._client_id.strip().lower() not in _PLACEHOLDER_GITHUB_CLIENT_IDS

    def status(self) -> dict[str, Any]:
        """Return safe, token-free status metadata for UI/API display."""
        return {
            "configured": self.configured,
            "authenticated": self._token is not None,
            "host": self._host,
            "login": self._identity.login if self._identity else None,
            "scopes": list(self._scopes),
        }

    def get_token(self) -> str:
        """Internal in-process accessor ONLY (never expose over HTTP or pass to subprocesses)."""
        if not self._token:
            raise GitHubAuthError("GitHub in-memory session is not authenticated")
        return self._token

    def clear(self) -> None:
        self._token = None
        self._scopes = ()
        self._identity = None
        self._pending_flows.clear()

    def pending_flow(self) -> dict[str, Any] | None:
        """The newest sign-in still waiting for the owner, so a reloaded page can pick it up
        (#220): the opaque flow id, the user code, the verification URL and the expiry (epoch
        seconds). Never the device code; none once a token is held."""
        if self._token is not None:
            return None
        self._prune_flows()
        if not self._pending_flows:
            return None
        flow_id, flow = next(reversed(self._pending_flows.items()))
        return {
            "flow_id": flow_id,
            "user_code": flow.user_code,
            "verification_uri": flow.verification_uri,
            "expires_at": flow.expires_at,
        }

    def _prune_flows(self) -> None:
        now = self._clock()
        self._pending_flows = {
            fid: fl for fid, fl in self._pending_flows.items() if fl.expires_at > now
        }

    def set_token_for_testing(
        self,
        token: str,
        *,
        scopes: tuple[str, ...] = DEFAULT_DEVICE_SCOPES,
        identity: GitHubIdentity | None = None,
    ) -> None:
        self._validate_scopes(scopes)
        self._token = token
        self._scopes = scopes
        self._identity = identity or GitHubIdentity(
            login="owner",
            name="Owner",
            email="owner@example.com",
        )

    @staticmethod
    def _validate_scopes(scopes: tuple[str, ...]) -> None:
        normalized = {s.strip().lower() for s in scopes if s.strip()}
        forbidden = normalized & FORBIDDEN_SCOPES
        if forbidden:
            msg = (
                f"GitHub token includes forbidden scope(s): {sorted(forbidden)}; "
                "'workflow' scope is strictly excluded as defense-in-depth"
            )
            raise GitHubAuthError(msg)

    @staticmethod
    def _raise_if_rate_limited(resp: httpx.Response) -> None:
        if is_rate_limited(resp):
            raise GitHubRateLimitError(
                resp.status_code,
                retry_after_seconds=parse_retry_after_seconds(resp.headers),
            )

    async def start_device_flow(
        self,
        scopes: tuple[str, ...] = DEFAULT_DEVICE_SCOPES,
    ) -> dict[str, Any]:
        if not self.configured:
            raise GitHubUnconfiguredError(
                "GitHub OAuth App is not configured. Set CODAF_GITHUB_CLIENT_ID "
                "(a GitHub OAuth App client ID with Device Flow enabled) and redeploy."
            )
        if self._token is not None:
            # Its polls could only answer "already authenticated": disconnect first
            raise GitHubAlreadyConnectedError("GitHub is already connected.")
        self._validate_scopes(scopes)
        url = f"{web_base_url(self._host)}/login/device/code"
        with translate_transport_errors("device flow start"):
            async with httpx.AsyncClient(transport=self._transport, timeout=30.0) as client:
                resp = await client.post(
                    url,
                    headers={"Accept": "application/json"},
                    data={"client_id": self._client_id, "scope": " ".join(scopes)},
                )
        self._raise_if_rate_limited(resp)
        if resp.status_code >= 400:
            raise GitHubAuthError(f"GitHub device flow start failed ({resp.status_code})")
        data = resp.json()
        device_code = str(data["device_code"])
        expires_in = int(data.get("expires_in", 900))
        self._prune_flows()
        while len(self._pending_flows) >= MAX_PENDING_DEVICE_FLOWS:
            oldest = next(iter(self._pending_flows))
            self._pending_flows.pop(oldest, None)
        flow_id = secrets.token_urlsafe(24)
        flow = _PendingDeviceFlow(
            device_code=device_code,
            expires_at=self._clock() + max(1, expires_in),
            user_code=str(data["user_code"]),
            verification_uri=str(data["verification_uri"]),
        )
        self._pending_flows[flow_id] = flow
        return {
            "flow_id": flow_id,
            "user_code": flow.user_code,
            "verification_uri": flow.verification_uri,
            "expires_in": expires_in,
            "interval": int(data.get("interval", 5)),
        }

    async def poll_device_flow(self, flow_id: str) -> dict[str, Any]:
        """Poll a server-initiated GitHub device flow by opaque flow_id (no session swap)."""
        if self._token is not None:
            raise GitHubAuthError(
                "GitHub session is already authenticated; clear it first"
            )
        self._prune_flows()
        pending = self._pending_flows.get(flow_id)
        if pending is None:
            raise GitHubAuthError("Unknown or expired GitHub device flow_id")

        url = f"{web_base_url(self._host)}/login/oauth/access_token"
        # Transient transport/rate-limit failures keep the pending flow so the next poll can
        # still complete sign-in; only definitive GitHub answers below discard it.
        async with httpx.AsyncClient(transport=self._transport, timeout=30.0) as client:
            with translate_transport_errors("device flow poll"):
                resp = await client.post(
                    url,
                    headers={"Accept": "application/json"},
                    data={
                        "client_id": self._client_id,
                        "device_code": pending.device_code,
                        "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
                    },
                )
            self._raise_if_rate_limited(resp)
            if resp.status_code >= 400:
                raise GitHubAuthError(f"GitHub device poll failed ({resp.status_code})")
            data = resp.json()
            err = data.get("error")
            if err in {"authorization_pending", "slow_down"}:
                return {"status": "pending", "error": err}
            if err:
                self._pending_flows.pop(flow_id, None)
                raise GitHubAuthError(f"GitHub device flow error: {err}")

            token = str(data.get("access_token") or "").strip()
            if not token:
                self._pending_flows.pop(flow_id, None)
                raise GitHubAuthError("GitHub device flow returned empty access_token")

            raw_scope = str(data.get("scope") or "")
            parsed_scopes = tuple(
                s.strip() for s in raw_scope.replace(",", " ").split() if s.strip()
            )
            try:
                self._validate_scopes(parsed_scopes)
            except GitHubAuthError:
                self._pending_flows.pop(flow_id, None)
                raise

            with translate_transport_errors("device flow /user lookup"):
                user_resp = await client.get(
                    f"{api_base_url(self._host)}/user",
                    headers={
                        "Authorization": f"Bearer {token}",
                        "Accept": "application/vnd.github+json",
                    },
                )
            if user_resp.status_code >= 400:
                self._pending_flows.pop(flow_id, None)
                raise GitHubAuthError(f"GitHub /user lookup failed ({user_resp.status_code})")
            u = user_resp.json()
            login = str(u.get("login") or "owner")
            name = str(u.get("name") or login)
            email = str(u.get("email") or f"{login}@users.noreply.{self._host}")

            self._pending_flows.pop(flow_id, None)
            self._token = token
            self._scopes = parsed_scopes
            self._identity = GitHubIdentity(login=login, name=name, email=email)
            return {
                "status": "authenticated",
                "login": login,
                "scopes": list(parsed_scopes),
            }
