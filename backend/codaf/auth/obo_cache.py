"""The owner's newest OBO token, held in memory only (never on disk or in the database).

Signed-in requests refresh it. Both apps read it for work that outlives a request.
"""

from __future__ import annotations

import contextlib
import hashlib
import time
from collections import deque
from collections.abc import Callable

DEFAULT_OBO_TTL_SECONDS = 3300.0  # Databricks Apps OBO tokens live ~1h; refresh continuously
# More than one: two open tabs can take turns sending two tokens that were both refused
_REJECTED_KEPT = 16


def _digest(token: str) -> bytes:
    return hashlib.sha256(token.encode("utf-8", "surrogatepass")).digest()


class OboTokenCache:
    """Strictly in-memory holder for the owner's latest X-Forwarded-Access-Token (zero disk/DB)."""

    def __init__(
        self,
        *,
        ttl_seconds: float = DEFAULT_OBO_TTL_SECONDS,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._ttl = max(1.0, float(ttl_seconds))
        self._clock = time.monotonic if clock is None else clock
        self._token: str | None = None
        self._expires_at: float = 0.0
        self._listeners: list[Callable[[], None]] = []
        self._rejected: deque[bytes] = deque(maxlen=_REJECTED_KEPT)

    def add_listener(self, callback: Callable[[], None]) -> None:
        """Call ``callback`` (no args, never the token) when a bearer becomes available."""
        self._listeners.append(callback)

    def update(self, token: str | None) -> None:
        cleaned = (token or "").strip()
        if not cleaned or "\n" in cleaned or "\r" in cleaned:
            return
        if self._rejected and _digest(cleaned) in self._rejected:
            return
        was_valid = self.get() is not None
        self._token = cleaned
        self._expires_at = self._clock() + self._ttl
        if not was_valid:
            for callback in list(self._listeners):
                with contextlib.suppress(Exception):
                    callback()

    def get(self) -> str | None:
        if self._token is None:
            return None
        if self._clock() >= self._expires_at:
            self._token = None
            self._expires_at = 0.0
            return None
        return self._token

    def has_valid(self) -> bool:
        return self.get() is not None

    def remaining_seconds(self) -> float:
        """Seconds the cached token stays servable (0.0 when there is none)."""
        if self.get() is None:
            return 0.0
        return max(0.0, self._expires_at - self._clock())

    def clear(self, token: str | None = None) -> None:
        """Forget the cached token.

        With ``token``, a Databricks service answered 401 to that one: forget it only if it is
        still the cached one, and ignore it if a browser sends it again. Otherwise every request
        would announce it as a new sign-in and restart the work it just failed. Whether a request
        is let in never depends on this cache.
        """
        if token is not None:
            cleaned = token.strip()
            digest = _digest(cleaned)
            if digest not in self._rejected:
                self._rejected.append(digest)
            if cleaned != self._token:
                return
        self._token = None
        self._expires_at = 0.0
