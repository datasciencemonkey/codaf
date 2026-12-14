"""Databricks OIDC device-code wiring and ephemeral short-lived CLI token handoff (Issue #15)."""

from __future__ import annotations

import contextlib
import shutil
import tempfile
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import httpx

from codaf.auth.broker import CREDENTIAL_ROW_KEY, OAuthTokenBundle
from codaf.auth.cred_store import EncryptedCredentialStore
from codaf.security.child_env import build_child_env, write_secret_file_0600

ALLOWED_DEVICE_SCOPES: frozenset[str] = frozenset(
    {"model-serving", "ai-gateway", "genie", "files", "sandbox", "offline_access"}
)
DEFAULT_DEVICE_SCOPES = "model-serving genie files offline_access"
MAX_DEVICE_SESSION_SECONDS = 86_400  # Verified 24h non-extendable ceiling
_DISALLOWED_PUBLIC_CLI_CLIENT = "databricks" + "-cli"


class DatabricksOIDCError(RuntimeError):
    """Raised on Databricks OIDC discovery or device-code login failures."""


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
    """Provide a scrubbed CLI env passing the short-lived token via a 0600 file (zero env token)."""
    cleaned_token = access_token.strip()
    if not cleaned_token:
        raise DatabricksOIDCError("Empty access_token for ephemeral CLI handoff")
    host = workspace_host.rstrip("/")
    tmp_dir = Path(tempfile.mkdtemp(prefix="codaf-dbx-"))
    try:
        cfg_body = f"[DEFAULT]\nhost = {host}\ntoken = {cleaned_token}\n"
        cfg_file = write_secret_file_0600(tmp_dir, "databrickscfg", cfg_body)
        env = build_child_env(base_env)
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

    async def discover_endpoints(self) -> dict[str, str]:
        url = f"{self._base}/oidc/.well-known/oauth-authorization-server"
        async with httpx.AsyncClient(transport=self._transport, timeout=20.0) as client:
            resp = await client.get(url)
        if resp.status_code >= 400:
            raise DatabricksOIDCError(f"OIDC discovery failed ({resp.status_code}): {resp.text}")
        data = resp.json()
        device_ep = str(
            data.get("device_authorization_endpoint") or f"{self._base}/oidc/v1/device/code"
        )
        token_ep = str(data.get("token_endpoint") or f"{self._base}/oidc/v1/token")
        return {"device_authorization_endpoint": device_ep, "token_endpoint": token_ep}

    async def start_device_login(self, scopes: str = DEFAULT_DEVICE_SCOPES) -> dict[str, Any]:
        _, validated_scopes = validate_oauth_client_and_scopes(self._client_id, scopes)
        eps = await self.discover_endpoints()
        async with httpx.AsyncClient(transport=self._transport, timeout=20.0) as client:
            resp = await client.post(
                eps["device_authorization_endpoint"],
                data={"client_id": self._client_id, "scope": " ".join(validated_scopes)},
            )
        if resp.status_code >= 400:
            raise DatabricksOIDCError(
                f"Device-code start failed ({resp.status_code}); "
                "verify Workspace Device Code Authorization preview is enabled"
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
            "token_endpoint": eps["token_endpoint"],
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
        if resp.status_code == 400:
            err = str(resp.json().get("error") or "")
            if err in {"authorization_pending", "slow_down"}:
                return {"status": "pending", "error": err}
            raise DatabricksOIDCError(f"Device-code poll error: {err}")
        if resp.status_code >= 400:
            raise DatabricksOIDCError(f"Device-code poll failed ({resp.status_code}): {resp.text}")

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
