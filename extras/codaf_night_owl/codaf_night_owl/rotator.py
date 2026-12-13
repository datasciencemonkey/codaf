"""Atomic 10-minute PAT rotator (create -> verify -> swap -> revoke previous) with rollback."""

from __future__ import annotations

import asyncio
import contextlib
from typing import Any

import httpx

DEFAULT_PAT_LIFETIME_SECONDS = 900  # 15m TTL rotated every 10m (600s)
DEFAULT_ROTATE_INTERVAL_SECONDS = 600


class NightOwlError(RuntimeError):
    """Raised when Night Owl PAT creation or verification fails."""


class NightOwlRotator:
    """Dev-only opt-in PAT rotator kept strictly outside Marketplace builds."""

    def __init__(
        self,
        *,
        workspace_host: str,
        lifetime_seconds: int = DEFAULT_PAT_LIFETIME_SECONDS,
        transport: httpx.AsyncBaseTransport | httpx.BaseTransport | None = None,
    ) -> None:
        self._base = workspace_host.rstrip("/")
        self._lifetime = lifetime_seconds
        self._transport = transport
        self._lock = asyncio.Lock()
        self._enabled = False
        self._current_token: str | None = None
        self._current_token_id: str | None = None

    @property
    def enabled(self) -> bool:
        return self._enabled

    @property
    def current_token(self) -> str | None:
        return self._current_token

    @property
    def current_token_id(self) -> str | None:
        return self._current_token_id

    def status(self) -> dict[str, Any]:
        return {
            "enabled": self._enabled,
            "active_token_id": self._current_token_id,
            "rotate_interval_seconds": DEFAULT_ROTATE_INTERVAL_SECONDS,
        }

    async def enable(self, *, bootstrap_token: str) -> dict[str, Any]:
        """Bootstrap Night Owl using an initial token, minting & verifying a short-lived PAT."""
        async with self._lock:
            new_tok, new_id = await self._create_pat(bootstrap_token)
            try:
                await self._verify_pat(new_tok)
            except Exception as exc:
                await self._best_effort_revoke(bootstrap_token, new_id)
                raise NightOwlError(f"Failed to verify newly minted Night Owl PAT: {exc}") from exc
            self._current_token = new_tok
            self._current_token_id = new_id
            self._enabled = True
            return self.status()

    async def rotate_once(self) -> dict[str, Any]:
        """Atomically rotate active PAT: create -> verify -> swap -> revoke previous."""
        async with self._lock:
            if not self._enabled or not self._current_token or not self._current_token_id:
                raise NightOwlError("Night Owl mode is not enabled")
            old_tok = self._current_token
            old_id = self._current_token_id

            new_tok, new_id = await self._create_pat(old_tok)
            try:
                await self._verify_pat(new_tok)
            except Exception as exc:
                await self._best_effort_revoke(old_tok, new_id)
                raise NightOwlError(
                    f"Failed to verify rotated Night Owl PAT; rolled back: {exc}"
                ) from exc

            self._current_token = new_tok
            self._current_token_id = new_id
            await self._best_effort_revoke(new_tok, old_id)
            return self.status()

    async def disable(self) -> dict[str, Any]:
        """Revoke active short-lived PAT and clear in-memory state cleanly."""
        async with self._lock:
            tok = self._current_token
            tid = self._current_token_id
            self._enabled = False
            self._current_token = None
            self._current_token_id = None
            if tok and tid:
                await self._best_effort_revoke(tok, tid)
            return self.status()

    async def _create_pat(self, auth_token: str) -> tuple[str, str]:
        async with httpx.AsyncClient(transport=self._transport, timeout=30.0) as client:
            resp = await client.post(
                f"{self._base}/api/2.0/token/create",
                headers={"Authorization": f"Bearer {auth_token}"},
                json={"comment": "codaf-night-owl", "lifetime_seconds": self._lifetime},
            )
        if resp.status_code >= 400:
            raise NightOwlError(f"PAT create failed ({resp.status_code}): {resp.text}")
        data = resp.json()
        return str(data["token_value"]), str(data["token_info"]["token_id"])

    async def _verify_pat(self, token: str) -> None:
        async with httpx.AsyncClient(transport=self._transport, timeout=15.0) as client:
            resp = await client.get(
                f"{self._base}/api/2.0/preview/scim/v2/Me",
                headers={"Authorization": f"Bearer {token}"},
            )
        if resp.status_code >= 400:
            raise NightOwlError(f"PAT verify returned {resp.status_code}")

    async def _best_effort_revoke(self, auth_token: str, token_id: str) -> None:
        with contextlib.suppress(Exception):
            async with httpx.AsyncClient(transport=self._transport, timeout=15.0) as client:
                await client.post(
                    f"{self._base}/api/2.0/token/delete",
                    headers={"Authorization": f"Bearer {auth_token}"},
                    json={"token_id": token_id},
                )
