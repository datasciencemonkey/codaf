"""Typed, secret-free GitHub upstream error taxonomy (API errors, rate limits, timeouts, network).

Shared by ``GitHubTokenVault`` (device flow) and ``GitHubClient`` (REST + Git Data API) so the
HTTP layer can map failures to precise statuses (429 / 502 / 504) instead of opaque 500s.

Security invariant: messages here are fixed, plain-English strings. NEVER interpolate Bearer
tokens, ``Authorization`` headers, or raw upstream response bodies into them.
"""

from __future__ import annotations

import math
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC
from email.utils import parsedate_to_datetime

import httpx

# GitHub's primary window is 1h; clamp anything absurd so a hostile header cannot stall clients
MAX_RETRY_AFTER_SECONDS = 24 * 60 * 60


class GitHubAPIError(RuntimeError):
    """Raised on non-2xx GitHub REST API responses."""

    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(f"GitHub API error ({status_code}): {message}")
        self.status_code = status_code
        self.message = message


class GitHubRateLimitError(GitHubAPIError):
    """GitHub primary/secondary rate limit: HTTP 429, or HTTP 403 carrying rate-limit headers."""

    def __init__(self, status_code: int, *, retry_after_seconds: int | None = None) -> None:
        super().__init__(status_code, "API rate limit exceeded")
        self.retry_after_seconds = retry_after_seconds


class GitHubTransportError(RuntimeError):
    """GitHub could not be reached or never answered (no HTTP response was received)."""


class GitHubTimeoutError(GitHubTransportError):
    """Wraps ``httpx.TimeoutException`` (connect / read / write / pool timeouts)."""


class GitHubNetworkError(GitHubTransportError):
    """Wraps any other ``httpx.TransportError`` (DNS, refused/reset connections, TLS, proxy)."""


@contextmanager
def translate_transport_errors(action: str) -> Iterator[None]:
    """Re-raise httpx transport failures as typed GitHub errors with token-free messages.

    Only the httpx exception *class name* is kept: its free-text message is never copied.
    """
    try:
        yield
    except httpx.TimeoutException as exc:
        raise GitHubTimeoutError(
            f"GitHub timed out during {action} ({type(exc).__name__})"
        ) from exc
    except httpx.TransportError as exc:
        raise GitHubNetworkError(
            f"Could not reach GitHub during {action} ({type(exc).__name__})"
        ) from exc


def is_rate_limited(response: httpx.Response) -> bool:
    """True for 429, or 403 with ``X-RateLimit-Remaining: 0`` / ``Retry-After`` (GitHub docs).

    A plain 403 (e.g. "Resource not accessible by integration") is NOT a rate limit.
    """
    if response.status_code == 429:
        return True
    if response.status_code != 403:
        return False
    remaining = response.headers.get("x-ratelimit-remaining", "").strip()
    return remaining == "0" or "retry-after" in response.headers


def _clamp_seconds(seconds: float) -> int | None:
    if not math.isfinite(seconds) or seconds <= 0:
        return None
    return min(math.ceil(seconds), MAX_RETRY_AFTER_SECONDS)


def _parse_retry_after(raw: str, now: float) -> int | None:
    value = raw.strip()
    if not value:
        return None
    if value.isascii() and value.isdigit():
        # Bound the digit count before int() so a hostile header cannot force bignum parsing
        return _clamp_seconds(int(value)) if len(value) <= 12 else MAX_RETRY_AFTER_SECONDS
    try:
        when = parsedate_to_datetime(value)
    except (TypeError, ValueError, IndexError):
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    return _clamp_seconds(when.timestamp() - now)


def parse_retry_after_seconds(headers: httpx.Headers, *, now: float | None = None) -> int | None:
    """Safely derive seconds-until-retry from ``Retry-After`` (preferred) or ``X-RateLimit-Reset``.

    Accepts delta-seconds or an HTTP-date for ``Retry-After`` and a UTC epoch for
    ``X-RateLimit-Reset``. Returns ``None`` for missing, malformed, or already-elapsed hints and
    clamps to ``MAX_RETRY_AFTER_SECONDS``.
    """
    current = time.time() if now is None else now
    raw_retry = headers.get("retry-after")
    if raw_retry is not None:
        parsed = _parse_retry_after(raw_retry, current)
        if parsed is not None:
            return parsed
    raw_reset = headers.get("x-ratelimit-reset", "").strip()
    if raw_reset.isascii() and raw_reset.isdigit() and len(raw_reset) <= 12:
        return _clamp_seconds(int(raw_reset) - current)
    return None


def safe_upstream_message(response: httpx.Response, *, secret: str | None = None) -> str:
    """Return GitHub's JSON ``message`` only (redacted, capped); never a raw (HTML) body."""
    msg = ""
    try:
        payload = response.json()
    except ValueError:
        payload = None
    if isinstance(payload, dict) and payload.get("message") is not None:
        msg = str(payload["message"]).strip()
    if not msg:
        msg = response.reason_phrase or "Unexpected response"
    if secret:
        msg = msg.replace(secret, "[redacted]")
    return msg[:300]
