"""CredentialProvider: which identity a background operation runs as (PartyFact spec §6, §6.4).

Two kinds exist. ``SECURE_CODE`` is the owner's device-code sign-in (spec §6.2), held only by
the backend; it is the only kind wired in v1 (§19: runs require secure-code sign-in). ``OBO`` is
the Apps-proxy on-behalf-of token that exists only while an owner browser request is in flight
(§6.1); it is defined here so the matrix is complete, but nothing builds an OBO provider yet.

Invariants every implementation keeps (AGENTS.md invariant 5, spec §6.2):

* ``access_token()`` returns a short-lived access token only. A refresh token never leaves the
  credential store: not through this interface, the browser, disk, a subprocess env, a Sandbox,
  or a log line. Callers must not cache the access token; ask again for every operation.
* When the credential is missing, expired, or paused, ``access_token()`` raises
  ``CredentialUnavailableError``; it never falls back to another identity silently. Choosing
  OBO instead is the caller's decision, made under ``OBO_POLICY``.
* What a caller may do in the background with a credential is fixed by ``policy_for(kind)``,
  the §6.4 matrix, not by the provider.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol, runtime_checkable

from codaf.protocols import CredentialBroker

SANDBOX_RUNTIME_CAP_SECONDS = 24 * 3600
"""A Sandbox runs at most 24 h per start (verified); an OBO-started run ends there (§6.4)."""

_SIGNED_IN_BROKER_STATES = frozenset({"RUNNING", "EXPIRING_SOON"})


class CredentialKind(StrEnum):
    """The identity a Sandbox operation runs as."""

    SECURE_CODE = "secure_code"
    OBO = "obo"


@dataclass(frozen=True, slots=True)
class BackgroundPolicy:
    """One column of the §6.4 background identity matrix.

    ``*_in_background`` False means the operation may run only inside an owner request that
    supplies the credential (the launch click, or a later page visit).
    ``max_run_lifetime_seconds`` None means the factory's ``wall_clock_limit`` applies.
    """

    kind: CredentialKind
    create_in_background: bool
    poll_in_background: bool
    delete_in_background: bool
    reaper_enabled: bool
    new_attempts_allowed: bool
    max_run_lifetime_seconds: int | None

    def auth_runway_ok(self, *, remaining_ttl_seconds: int, wall_clock_limit_seconds: int) -> bool:
        """Gate check #6 (§6.4).

        Signed in: the credential's remaining TTL must cover the factory wall-clock limit.
        Signed out: the run lives on the Sandbox's own credential, so the limit must fit the
        Sandbox runtime cap instead and the OBO token's TTL is irrelevant.
        """
        if self.max_run_lifetime_seconds is None:
            return remaining_ttl_seconds >= wall_clock_limit_seconds
        return wall_clock_limit_seconds <= self.max_run_lifetime_seconds


SECURE_CODE_POLICY = BackgroundPolicy(
    kind=CredentialKind.SECURE_CODE,
    create_in_background=True,
    poll_in_background=True,
    delete_in_background=True,
    reaper_enabled=True,
    new_attempts_allowed=True,
    max_run_lifetime_seconds=None,
)

OBO_POLICY = BackgroundPolicy(
    kind=CredentialKind.OBO,
    create_in_background=False,
    poll_in_background=False,
    delete_in_background=False,
    reaper_enabled=False,
    # OBO 24 h rule: while signed out nothing restarts, resumes, retries or extends a run.
    new_attempts_allowed=False,
    max_run_lifetime_seconds=SANDBOX_RUNTIME_CAP_SECONDS,
)


def policy_for(kind: CredentialKind) -> BackgroundPolicy:
    """Return the §6.4 matrix column for ``kind``."""
    return SECURE_CODE_POLICY if kind is CredentialKind.SECURE_CODE else OBO_POLICY


class CredentialUnavailableError(RuntimeError):
    """The requested credential is absent, expired or paused. Carries no token material."""

    def __init__(self, kind: CredentialKind, reason: str) -> None:
        self.kind = kind
        self.reason = reason
        hint = ""
        if kind is CredentialKind.SECURE_CODE:
            hint = " Sign in with secure code to continue."
        super().__init__(f"{kind.value} credential unavailable ({reason}).{hint}")


@runtime_checkable
class CredentialProvider(Protocol):
    """Source of the access token used for Sandbox create/exec/upload/download/delete."""

    @property
    def kind(self) -> CredentialKind:
        """Which identity this provider yields."""
        ...

    @property
    def policy(self) -> BackgroundPolicy:
        """``policy_for(self.kind)``: what may run in the background with this credential."""
        ...

    async def is_available(self) -> bool:
        """True when ``access_token()`` would succeed now. Never raises for a missing login."""
        ...

    async def access_token(self) -> str:
        """A fresh short-lived access token; raises ``CredentialUnavailableError`` if absent."""
        ...

    async def remaining_ttl_seconds(self) -> int:
        """Seconds left in the credential's session (0 when unavailable). Feeds Gate #6."""
        ...


class BrokerCredentialProvider:
    """``SECURE_CODE`` provider over a ``CredentialBroker`` (the ``broker`` slot's object).

    The broker owns refresh, rotation and persistence; this adapter only maps its state onto
    the provider contract. Signed in means broker state RUNNING or EXPIRING_SOON with a positive
    session TTL.
    """

    def __init__(self, broker: CredentialBroker) -> None:
        self._broker = broker

    @property
    def kind(self) -> CredentialKind:
        return CredentialKind.SECURE_CODE

    @property
    def policy(self) -> BackgroundPolicy:
        return SECURE_CODE_POLICY

    async def _unavailable_reason(self) -> str | None:
        state = await self._broker.auth_state()
        if state not in _SIGNED_IN_BROKER_STATES:
            return state
        if await self._broker.remaining_ttl_seconds() <= 0:
            return "SESSION_EXPIRED"
        return None

    async def is_available(self) -> bool:
        return await self._unavailable_reason() is None

    async def access_token(self) -> str:
        reason = await self._unavailable_reason()
        if reason is not None:
            raise CredentialUnavailableError(self.kind, reason)
        try:
            return await self._broker.get_access_token()
        except Exception as exc:
            # The real broker raises RuntimeError when the session expires or a single-use
            # refresh is rejected mid-call; callers only ever see CredentialUnavailableError.
            after = await self._unavailable_reason()
            raise CredentialUnavailableError(self.kind, after or "REFRESH_FAILED") from exc

    async def remaining_ttl_seconds(self) -> int:
        return max(0, await self._broker.remaining_ttl_seconds())
