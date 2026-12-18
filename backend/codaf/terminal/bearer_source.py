"""The single terminal bearer-source seam (#121).

Every Browser Terminal consumer of the owner's Databricks bearer — the `0600` Unix-socket sidecar
behind `DATABRICKS_BEARER_COMMAND` (`ug`, claude, codex) and the loopback metadata-service endpoint
behind `DATABRICKS_AUTH_TYPE=metadata-service` (plain `databricks` CLI / SDKs) — resolves it through
one `TerminalBearerSource`. Swapping where terminal bearers come from (e.g. a plugin-provided
unattended source) is one `TerminalBearerSource.use(...)` call; nothing else changes.
"""

from __future__ import annotations

import base64
import binascii
import contextlib
import json
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from codaf.protocols import CredentialBroker

if TYPE_CHECKING:
    from codaf.terminal.bearer_sidecar import OboTokenCache

OBO_MODE = "OBO"
# Mirrors the dev target's `user_api_scopes` in databricks.yml (parity-tested,
# tests/test_scope_lists_agree_131.py): an OBO bearer can only do what these scopes allow. The
# terminal only runs on dev deploys. `unity-catalog` is what `ug configure` needs to list system.ai
# model services (#131).
OBO_USER_API_SCOPES: tuple[str, ...] = (
    "model-serving",
    "ai-gateway",
    "unity-catalog",
    "genie",
    "files",
)
# Never advertise a lease longer than this, so long-lived SDK clients come back for the freshest
# OBO token instead of caching one until its real expiry.
DEFAULT_MAX_LEASE_SECONDS = 600
_UNUSABLE_BROKER_STATES = frozenset({"UNAUTHENTICATED", "INTERACTIVE_OBO_ONLY", "PAUSED_AUTH"})


@dataclass(frozen=True, slots=True)
class Bearer:
    """A bearer plus its integer Unix-epoch expiry. The token never appears in repr/logs."""

    token: str = field(repr=False)
    expires_on: int
    origin: str = "obo"  # where it came from ("obo", "broker", ...) so status never mislabels it


BearerSource = Callable[[], Awaitable["Bearer | None"]]


def _clean(token: str | None) -> str | None:
    cleaned = (token or "").strip()
    if not cleaned or "\n" in cleaned or "\r" in cleaned:
        return None
    return cleaned


def jwt_expiry(token: str) -> int | None:
    """The `exp` claim of a JWT-shaped token, or None for opaque tokens.

    Unverified on purpose: OBO tokens were JWKS-verified by the trust-boundary middleware before
    they reached the cache. This only stops us advertising a lease past the token's real expiry.
    """
    parts = token.split(".")
    if len(parts) != 3:
        return None
    payload = parts[1] + "=" * (-len(parts[1]) % 4)
    try:
        claims = json.loads(base64.urlsafe_b64decode(payload.encode("ascii")))
    except (binascii.Error, UnicodeError, ValueError):
        return None
    exp = claims.get("exp") if isinstance(claims, dict) else None
    if isinstance(exp, bool) or not isinstance(exp, int | float):
        return None
    return int(exp)


def _lease(token: str, *, now: float, ceiling: float, origin: str) -> Bearer | None:
    remaining = ceiling
    exp = jwt_expiry(token)
    if exp is not None:
        remaining = min(remaining, exp - now)
    if remaining < 1:
        return None
    return Bearer(token=token, expires_on=int(now + remaining), origin=origin)


def obo_bearer_source(
    obo_cache: OboTokenCache,
    broker: CredentialBroker | None = None,
    *,
    wall_clock: Callable[[], float] | None = None,
    max_lease_seconds: float = DEFAULT_MAX_LEASE_SECONDS,
) -> BearerSource:
    """OBO mode: the owner's latest in-memory OBO token, else the CredentialBroker fallback."""
    clock = time.time if wall_clock is None else wall_clock

    async def _resolve() -> Bearer | None:
        now = clock()
        token = obo_cache.get()
        if token:
            ceiling = min(max_lease_seconds, obo_cache.remaining_seconds())
            bearer = _lease(token, now=now, ceiling=ceiling, origin="obo")
            if bearer is not None:
                return bearer
        if broker is None:
            return None
        try:
            if await broker.auth_state() in _UNUSABLE_BROKER_STATES:
                return None
            brokered = _clean(await broker.get_access_token())
            if brokered is None:
                return None
            return _lease(brokered, now=now, ceiling=max_lease_seconds, origin="broker")
        except Exception:
            return None

    return _resolve


class TerminalBearerSource:
    """The one swappable bearer seam shared by every terminal auth consumer."""

    def __init__(
        self,
        source: BearerSource,
        *,
        mode: str = OBO_MODE,
        scopes: tuple[str, ...] = OBO_USER_API_SCOPES,
    ) -> None:
        self._source = source
        self._mode = mode
        self._scopes = scopes
        self._listeners: list[Callable[[], None]] = []

    def add_listener(self, callback: Callable[[], None]) -> None:
        """Call ``callback`` (no args, never the token) whenever the source is swapped."""
        self._listeners.append(callback)

    @property
    def mode(self) -> str:
        return self._mode

    @property
    def scopes(self) -> tuple[str, ...]:
        return self._scopes

    def use(self, source: BearerSource, *, mode: str, scopes: tuple[str, ...]) -> None:
        """Swap the bearer source for every consumer at once (takes effect on the next fetch)."""
        self._source = source
        self._mode = mode
        self._scopes = scopes
        for callback in list(self._listeners):
            with contextlib.suppress(Exception):
                callback()

    async def __call__(self) -> Bearer | None:
        try:
            bearer = await self._source()
        except Exception:
            return None
        if bearer is None or _clean(bearer.token) is None:
            return None
        return bearer
