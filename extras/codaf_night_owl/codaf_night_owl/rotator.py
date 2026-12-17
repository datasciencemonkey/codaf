"""Proactive background rotation for Night Owl (#122).

Replaces the earlier PAT rotator: Night Owl now rides the device-code `DatabricksCredentialBroker`
(rotating single-use refresh token, persisted before use), so nothing mints PATs. This loop wakes
`lead_seconds` before the access token expires and rotates it without the owner present, so every
consumer cache (Claude `apiKeyHelper` 5 min, Codex `auth` 15 min, SDK metadata leases 10 min) only
ever holds a token with time to spare.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import Awaitable, Callable

logger = logging.getLogger(__name__)

DEFAULT_RETRY_SECONDS: tuple[float, ...] = (15.0, 30.0, 60.0, 120.0, 300.0)


class RotationStopped(Exception):
    """Raised by ``rotate_once`` to end the loop for good (e.g. the IdP ended the session)."""


def schedule_next(access_expires_at: float, *, now: float, lead: float, min_wait: float) -> float:
    """When to rotate next: ``lead`` seconds before expiry, but never sooner than ``min_wait``."""
    return max(now + min_wait, access_expires_at - lead)


class ProactiveRotator:
    """Sleep until `schedule_next`, call ``rotate_once`` (returns the new expiry), repeat."""

    def __init__(
        self,
        rotate_once: Callable[[], Awaitable[float]],
        *,
        lead_seconds: float,
        clock: Callable[[], float] | None = None,
        sleep: Callable[[float], Awaitable[None]] | None = None,
        min_wait_seconds: float = 30.0,
        retry_seconds: tuple[float, ...] = DEFAULT_RETRY_SECONDS,
    ) -> None:
        self._rotate_once = rotate_once
        self._lead = float(lead_seconds)
        self._clock = clock or time.time
        self._sleep = sleep or asyncio.sleep
        self._min_wait = float(min_wait_seconds)
        self._retry = retry_seconds or DEFAULT_RETRY_SECONDS
        self._task: asyncio.Task[None] | None = None
        self.next_refresh_at: float | None = None
        self.last_refresh_at: float | None = None
        self.consecutive_failures = 0

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    def start(self, *, access_expires_at: float) -> None:
        if self.running:
            return
        self.next_refresh_at = schedule_next(
            access_expires_at, now=self._clock(), lead=self._lead, min_wait=self._min_wait
        )
        self._task = asyncio.create_task(self._run(), name="night-owl-rotator")

    def retry_soon(self) -> None:
        """Start (or keep) the loop with the first retry delay, e.g. after a failed boot refresh."""
        if self.running:
            return
        self.next_refresh_at = self._clock() + self._retry[0]
        self._task = asyncio.create_task(self._run(), name="night-owl-rotator")

    async def _run(self) -> None:
        while True:
            assert self.next_refresh_at is not None
            await self._sleep(max(0.0, self.next_refresh_at - self._clock()))
            try:
                expires_at = await self._rotate_once()
            except RotationStopped:
                self.next_refresh_at = None
                return
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                delay = self._retry[min(self.consecutive_failures, len(self._retry) - 1)]
                self.consecutive_failures += 1
                self.next_refresh_at = self._clock() + delay
                logger.warning(
                    "Night Owl rotation failed (%s); retrying in %.0fs", type(exc).__name__, delay
                )
                continue
            now = self._clock()
            self.consecutive_failures = 0
            self.last_refresh_at = now
            self.next_refresh_at = schedule_next(
                expires_at, now=now, lead=self._lead, min_wait=self._min_wait
            )

    async def wait_stopped(self) -> None:
        if self._task is not None:
            with contextlib.suppress(asyncio.CancelledError):
                await self._task

    async def stop(self) -> None:
        task, self._task = self._task, None
        self.next_refresh_at = None
        if task is not None and not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
