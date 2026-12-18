"""Databricks OIDC device-code wiring and ephemeral short-lived CLI token handoff (Issue #15)."""

from __future__ import annotations

import contextlib
import re
import shutil
import tempfile
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

from codaf.auth.broker import CREDENTIAL_ROW_KEY, OAuthTokenBundle
from codaf.auth.cred_store import EncryptedCredentialStore
from codaf.security.child_env import build_child_env, write_secret_file_0600

# What a custom OAuth app may be asked for. `unity-catalog` is here only so an unattended terminal
# session can run `ug configure` (#131); core's own default request below doesn't include it.
ALLOWED_DEVICE_SCOPES: frozenset[str] = frozenset(
    {"model-serving", "ai-gateway", "unity-catalog", "genie", "files", "sandbox", "offline_access"}
)
DEFAULT_DEVICE_SCOPES = "model-serving genie files offline_access"
MAX_DEVICE_SESSION_SECONDS = 86_400  # Verified 24h non-extendable ceiling
DEVICE_CODE_GRANT_TYPE = "urn:ietf:params:oauth:grant-type:device_code"
_DISALLOWED_PUBLIC_CLI_CLIENT = "databricks" + "-cli"


class DatabricksOIDCError(RuntimeError):
    """Raised on Databricks OIDC discovery or device-code login failures.

    `error` is the IdP's RFC 6749/8628 code (e.g. `invalid_scope`) so callers can show next-step
    copy; `error_description` is raw IdP text, meant for logs only.
    """

    def __init__(
        self,
        message: str = "",
        *,
        error: str | None = None,
        error_description: str | None = None,
    ) -> None:
        super().__init__(message)
        self.error = error
        self.error_description = error_description


_PLAIN_OAUTH_CODE = re.compile(r"[a-z_]{1,40}")


def _code_for_message(err: str | None) -> str:
    """Only a plain RFC 6749 code may appear in an exception message (core may show it)."""
    return err if err and _PLAIN_OAUTH_CODE.fullmatch(err) else "unknown"


def _oauth_error(resp: httpx.Response) -> tuple[str | None, str | None]:
    """The `error` / `error_description` of an OAuth error reply, if it is JSON."""
    try:
        body = resp.json()
    except ValueError:
        return None, None
    if not isinstance(body, dict):
        return None, None
    err = str(body.get("error") or "").strip() or None
    desc = str(body.get("error_description") or body.get("message") or "").strip() or None
    return err, desc


class DeviceCodeUnsupportedError(DatabricksOIDCError):
    """Raised when workspace OIDC discovery lacks device-code authorization (OBO fallback)."""


@dataclass(frozen=True, slots=True)
class OIDCCapabilities:
    """Parsed `/oidc/.well-known/oauth-authorization-server` capabilities for a Databricks host."""

    workspace_host: str
    issuer: str | None
    token_endpoint: str
    authorization_endpoint: str | None
    device_authorization_endpoint: str | None
    jwks_uri: str | None
    grant_types_supported: tuple[str, ...]
    scopes_supported: tuple[str, ...]
    device_code_supported: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "workspace_host": self.workspace_host,
            "issuer": self.issuer,
            "token_endpoint": self.token_endpoint,
            "authorization_endpoint": self.authorization_endpoint,
            "device_authorization_endpoint": self.device_authorization_endpoint,
            "jwks_uri": self.jwks_uri,
            "grant_types_supported": list(self.grant_types_supported),
            "scopes_supported": list(self.scopes_supported),
            "device_code_supported": self.device_code_supported,
            "fallback_mode": None if self.device_code_supported else "INTERACTIVE_OBO_ONLY",
        }


async def discover_oidc_capabilities(
    workspace_host: str,
    *,
    transport: httpx.AsyncBaseTransport | httpx.BaseTransport | None = None,
) -> OIDCCapabilities:
    """Fetch and parse live Databricks workspace OIDC discovery metadata (Spike S1)."""
    base = workspace_host.strip().rstrip("/")
    if not base.startswith(("http://", "https://")):
        base = f"https://{base}"
    url = f"{base}/oidc/.well-known/oauth-authorization-server"
    async with httpx.AsyncClient(transport=transport, timeout=20.0) as client:
        resp = await client.get(url)
    if resp.status_code >= 400:
        raise DatabricksOIDCError(f"OIDC discovery failed ({resp.status_code}): {resp.text}")
    data = resp.json()
    raw_device_ep = str(data.get("device_authorization_endpoint") or "").strip() or None
    grants = tuple(str(g) for g in (data.get("grant_types_supported") or []) if g)
    scopes = tuple(str(s) for s in (data.get("scopes_supported") or []) if s)
    device_supported = bool(raw_device_ep or (DEVICE_CODE_GRANT_TYPE in grants))
    token_ep = str(data.get("token_endpoint") or f"{base}/oidc/v1/token").strip()
    return OIDCCapabilities(
        workspace_host=base,
        issuer=str(data.get("issuer") or "").strip() or None,
        token_endpoint=token_ep,
        authorization_endpoint=str(data.get("authorization_endpoint") or "").strip() or None,
        device_authorization_endpoint=(
            raw_device_ep
            if raw_device_ep is not None
            else (f"{base}/oidc/v1/device/code" if device_supported else None)
        ),
        jwks_uri=str(data.get("jwks_uri") or "").strip() or None,
        grant_types_supported=grants,
        scopes_supported=scopes,
        device_code_supported=device_supported,
    )


def validate_oauth_client_and_scopes(
    client_id: str,
    scopes: str = DEFAULT_DEVICE_SCOPES,
) -> tuple[str, tuple[str, ...]]:
    """Enforce registered custom OAuth client_id and minimal consented scope allowlist (#35)."""
    cid = (client_id or "").strip()
    if not cid or cid.lower() == _DISALLOWED_PUBLIC_CLI_CLIENT:
        raise DatabricksOIDCError(
            "Invalid OAuth client_id: configure a registered custom CODAF_OAUTH_CLIENT_ID "
            "(public CLI client impersonation is forbidden)"
        )
    parsed = tuple(s.strip() for s in (scopes or "").replace(",", " ").split() if s.strip())
    if not parsed:
        raise DatabricksOIDCError("OAuth scopes must be non-empty")
    disallowed = [s for s in parsed if s not in ALLOWED_DEVICE_SCOPES]
    if disallowed:
        raise DatabricksOIDCError(
            f"Disallowed OAuth scope(s) {disallowed}; allowed minimal scopes: "
            f"{sorted(ALLOWED_DEVICE_SCOPES)}"
        )
    return cid, parsed


@contextlib.contextmanager
def ephemeral_cli_env(
    *,
    workspace_host: str,
    access_token: str,
    base_env: dict[str, str] | None = None,
) -> Iterator[dict[str, str]]:
    """Provide scrubbed CLI env with isolated HOME & 0600 config (never writes ~/.databricks)."""
    cleaned_token = access_token.strip()
    if not cleaned_token:
        raise DatabricksOIDCError("Empty access_token for ephemeral CLI handoff")
    host = workspace_host.rstrip("/")
    tmp_dir = Path(tempfile.mkdtemp(prefix="codaf-dbx-"))
    try:
        cfg_body = f"[DEFAULT]\nhost = {host}\ntoken = {cleaned_token}\n"
        cfg_file = write_secret_file_0600(tmp_dir, "databrickscfg", cfg_body)
        env = build_child_env(base_env)
        env["HOME"] = str(tmp_dir)
        env["XDG_CONFIG_HOME"] = str(tmp_dir / "xdg-config")
        env["XDG_CACHE_HOME"] = str(tmp_dir / "xdg-cache")
        env["DATABRICKS_HOST"] = host
        env["DATABRICKS_CONFIG_FILE"] = str(cfg_file)
        yield env
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def build_ephemeral_cli_env(
    *,
    workspace_host: str,
    access_token: str,
    base_env: dict[str, str] | None = None,
    config_file: Path | None = None,
) -> dict[str, str]:
    """Build a scrubbed CLI env; prefers a 0600 config_file over env secrets (#37)."""
    cleaned_token = access_token.strip()
    if not cleaned_token:
        raise DatabricksOIDCError("Empty access_token for ephemeral CLI handoff")
    host = workspace_host.rstrip("/")
    env = build_child_env(base_env)
    env["DATABRICKS_HOST"] = host
    if config_file is not None:
        cfg_body = f"[DEFAULT]\nhost = {host}\ntoken = {cleaned_token}\n"
        written = write_secret_file_0600(config_file.parent, config_file.name, cfg_body)
        env["DATABRICKS_CONFIG_FILE"] = str(written)
    else:
        env["DATABRICKS_CONFIG_FILE"] = "/dev/null"
    return env


class DatabricksDeviceCodeClient:
    """Runs OIDC device-code flow directly in Python and persists encrypted cache to Lakebase."""

    def __init__(
        self,
        *,
        workspace_host: str,
        cred_store: EncryptedCredentialStore,
        client_id: str,
        transport: httpx.AsyncBaseTransport | httpx.BaseTransport | None = None,
        clock: Callable[[], float] | None = None,
    ) -> None:
        validated_cid, _ = validate_oauth_client_and_scopes(client_id, DEFAULT_DEVICE_SCOPES)
        self._base = workspace_host.rstrip("/")
        self._store = cred_store
        self._client_id = validated_cid
        self._transport = transport
        self._clock = time.time if clock is None else clock

    async def discover_capabilities(self) -> OIDCCapabilities:
        return await discover_oidc_capabilities(self._base, transport=self._transport)

    async def discover_endpoints(self) -> dict[str, str]:
        caps = await self.discover_capabilities()
        return {
            "device_authorization_endpoint": caps.device_authorization_endpoint or "",
            "token_endpoint": caps.token_endpoint,
        }

    async def start_device_login(self, scopes: str = DEFAULT_DEVICE_SCOPES) -> dict[str, Any]:
        _, validated_scopes = validate_oauth_client_and_scopes(self._client_id, scopes)
        caps = await self.discover_capabilities()
        if not caps.device_code_supported or not caps.device_authorization_endpoint:
            raise DeviceCodeUnsupportedError(
                f"Workspace {self._base} OIDC discovery does not advertise device-code "
                "authorization; falling back to INTERACTIVE_OBO_ONLY mode"
            )
        async with httpx.AsyncClient(transport=self._transport, timeout=20.0) as client:
            resp = await client.post(
                caps.device_authorization_endpoint,
                data={"client_id": self._client_id, "scope": " ".join(validated_scopes)},
            )
        if resp.status_code >= 400:
            err, desc = _oauth_error(resp)
            raise DatabricksOIDCError(
                f"Device-code start failed ({resp.status_code}, {_code_for_message(err)}); "
                "check the OAuth app's device-code authorization and scopes",
                error=err,
                error_description=desc,
            )
        data = resp.json()
        return {
            "device_code": str(data["device_code"]),
            "user_code": str(data["user_code"]),
            "verification_uri": str(
                data.get("verification_uri_complete") or data["verification_uri"]
            ),
            "expires_in": int(data.get("expires_in", 600)),
            "interval": int(data.get("interval", 5)),
            "token_endpoint": caps.token_endpoint,
        }

    async def poll_device_login(
        self,
        *,
        device_code: str,
        token_endpoint: str | None = None,
    ) -> dict[str, Any]:
        ep = token_endpoint or (await self.discover_endpoints())["token_endpoint"]
        async with httpx.AsyncClient(transport=self._transport, timeout=20.0) as client:
            resp = await client.post(
                ep,
                data={
                    "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
                    "client_id": self._client_id,
                    "device_code": device_code,
                },
            )
        if resp.status_code >= 400:
            err, desc = _oauth_error(resp)
            if resp.status_code == 400 and err in {"authorization_pending", "slow_down"}:
                return {"status": "pending", "error": err}
            raise DatabricksOIDCError(
                f"Device-code poll error ({resp.status_code}): {_code_for_message(err)}",
                error=err,
                error_description=desc,
            )

        data = resp.json()
        now = self._clock()
        expires_in = int(data.get("expires_in", 3600))
        bundle = OAuthTokenBundle(
            access_token=str(data["access_token"]),
            refresh_token=str(data["refresh_token"]),
            access_expires_at=now + expires_in,
            session_expires_at=now + MAX_DEVICE_SESSION_SECONDS,
        )
        version = await self._store.save(CREDENTIAL_ROW_KEY, bundle.to_dict())
        return {
            "status": "authenticated",
            "version": version,
            "session_expires_at": bundle.session_expires_at,
        }
