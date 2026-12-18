"""Core dependency-inversion protocols and test fakes for CoDAF."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol, runtime_checkable

if TYPE_CHECKING:
    from fastapi import APIRouter


@dataclass(frozen=True, slots=True)
class WebAuthnCredential:
    """Registered owner WebAuthn credential (passkey public key + sign counter)."""

    cred_id: str
    owner_user: str
    public_key_pem: bytes
    sign_count: int = 0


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


@runtime_checkable
class WebAuthnCredentialStore(Protocol):
    """Persistence contract for owner WebAuthn passkey public keys."""

    async def list_credentials(self, owner_user: str) -> list[WebAuthnCredential]: ...

    async def get_credential(self, cred_id: str) -> WebAuthnCredential | None: ...

    async def save_credential(self, cred: WebAuthnCredential) -> None: ...

    async def update_sign_count(self, cred_id: str, new_sign_count: int) -> None: ...

    async def delete_credential(self, owner_user: str, cred_id: str) -> bool: ...


@runtime_checkable
class AuthPlugin(Protocol):
    """Optional entry-point plugin contract (codaf.auth_plugins) for non-Marketplace extras.

    Every hook is optional except ``name``: ``get_router() -> APIRouter`` mounts routes on the
    main app, ``async start(ctx: AuthPluginContext)`` runs at runtime boot (e.g. to register a
    terminal bearer mode), and ``async aclose()`` runs at shutdown.
    """

    name: str


@runtime_checkable
class RouterAuthPlugin(AuthPlugin, Protocol):
    def get_router(self) -> APIRouter: ...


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


class InMemoryWebAuthnStore:
    """In-memory WebAuthn store (dev/test ONLY; refused in production)."""

    def __init__(self) -> None:
        self._creds: dict[str, WebAuthnCredential] = {}

    async def list_credentials(self, owner_user: str) -> list[WebAuthnCredential]:
        return [c for c in self._creds.values() if c.owner_user == owner_user]

    async def get_credential(self, cred_id: str) -> WebAuthnCredential | None:
        return self._creds.get(cred_id)

    async def save_credential(self, cred: WebAuthnCredential) -> None:
        self._creds[cred.cred_id] = cred

    async def update_sign_count(self, cred_id: str, new_sign_count: int) -> None:
        existing = self._creds[cred_id]
        self._creds[cred_id] = WebAuthnCredential(
            cred_id=existing.cred_id,
            owner_user=existing.owner_user,
            public_key_pem=existing.public_key_pem,
            sign_count=new_sign_count,
        )

    async def delete_credential(self, owner_user: str, cred_id: str) -> bool:
        existing = self._creds.get(cred_id)
        if existing is None or existing.owner_user != owner_user:
            return False
        self._creds.pop(cred_id, None)
        return True
