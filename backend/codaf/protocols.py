"""Core dependency-inversion protocols and test fakes for CoDAF."""

from __future__ import annotations

from typing import Protocol, runtime_checkable


@runtime_checkable
class CredentialBroker(Protocol):
    """Single-refresh owner for Databricks user OAuth tokens."""

    async def get_access_token(self) -> str: ...

    async def remaining_ttl_seconds(self) -> int: ...

    async def auth_state(self) -> str: ...


@runtime_checkable
class LeaderLease(Protocol):
    """Dedicated-connection advisory-lock lease fenced by codaf.leader.epoch."""

    async def acquire(self, lock_key: int, holder: str) -> int: ...

    async def is_alive(self) -> bool: ...

    async def current_epoch(self) -> int: ...

    async def release(self) -> None: ...


class FakeCredentialBroker:
    """Deterministic in-memory CredentialBroker for Phase 1A local development & tests."""

    def __init__(
        self,
        token: str = "fake-databricks-token",  # noqa: S107
        remaining_ttl_seconds: int = 21600,
        state: str = "RUNNING",
    ) -> None:
        self._token = token
        self._ttl = remaining_ttl_seconds
        self._state = state

    async def get_access_token(self) -> str:
        return self._token

    async def remaining_ttl_seconds(self) -> int:
        return self._ttl

    async def auth_state(self) -> str:
        return self._state


class FakeLeaderLease:
    """In-memory LeaderLease fake for unit tests (Postgres impl ships in Issue #4)."""

    def __init__(self) -> None:
        self._epoch = 0
        self._alive = False
        self._lock_key: int | None = None
        self._holder: str | None = None

    async def acquire(self, lock_key: int, holder: str) -> int:
        self._epoch += 1
        self._alive = True
        self._lock_key = lock_key
        self._holder = holder
        return self._epoch

    async def is_alive(self) -> bool:
        return self._alive

    async def current_epoch(self) -> int:
        return self._epoch

    async def release(self) -> None:
        self._alive = False
