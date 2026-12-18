"""TDD (#137): CredentialProvider contract and the §6.4 background identity matrix."""

from __future__ import annotations

import pytest

from codaf.interfaces.credentials import (
    OBO_POLICY,
    SANDBOX_RUNTIME_CAP_SECONDS,
    SECURE_CODE_POLICY,
    BrokerCredentialProvider,
    CredentialKind,
    CredentialProvider,
    CredentialUnavailableError,
    policy_for,
)
from codaf.protocols import FakeCredentialBroker


def test_secure_code_policy_matches_spec_6_4_signed_in_column() -> None:
    p = SECURE_CODE_POLICY
    assert p.kind is CredentialKind.SECURE_CODE
    assert p.create_in_background is True
    assert p.poll_in_background is True
    assert p.delete_in_background is True
    assert p.reaper_enabled is True
    assert p.new_attempts_allowed is True
    assert p.max_run_lifetime_seconds is None  # per-factory wall_clock_limit


def test_obo_policy_matches_spec_6_4_signed_out_column() -> None:
    p = OBO_POLICY
    assert p.kind is CredentialKind.OBO
    assert p.create_in_background is False  # only inside the approving request
    assert p.poll_in_background is False
    assert p.delete_in_background is False
    assert p.reaper_enabled is False
    assert p.new_attempts_allowed is False  # never restart/resume/retry while signed out
    assert p.max_run_lifetime_seconds == SANDBOX_RUNTIME_CAP_SECONDS == 24 * 3600


def test_policy_for_returns_the_matrix_column() -> None:
    assert policy_for(CredentialKind.SECURE_CODE) is SECURE_CODE_POLICY
    assert policy_for(CredentialKind.OBO) is OBO_POLICY


def test_gate_6_auth_runway_signed_in_compares_broker_ttl() -> None:
    assert SECURE_CODE_POLICY.auth_runway_ok(
        remaining_ttl_seconds=3600, wall_clock_limit_seconds=3600
    )
    assert not SECURE_CODE_POLICY.auth_runway_ok(
        remaining_ttl_seconds=3599, wall_clock_limit_seconds=3600
    )


def test_gate_6_auth_runway_signed_out_compares_sandbox_cap_not_ttl() -> None:
    assert OBO_POLICY.auth_runway_ok(
        remaining_ttl_seconds=0, wall_clock_limit_seconds=SANDBOX_RUNTIME_CAP_SECONDS
    )
    assert not OBO_POLICY.auth_runway_ok(
        remaining_ttl_seconds=10**9, wall_clock_limit_seconds=SANDBOX_RUNTIME_CAP_SECONDS + 1
    )


async def test_broker_provider_is_a_secure_code_credential_provider() -> None:
    provider = BrokerCredentialProvider(FakeCredentialBroker(token="tok-1"))  # noqa: S106
    assert isinstance(provider, CredentialProvider)
    assert provider.kind is CredentialKind.SECURE_CODE
    assert provider.policy is SECURE_CODE_POLICY
    assert await provider.is_available() is True
    assert await provider.access_token() == "tok-1"
    assert await provider.remaining_ttl_seconds() == 21600


@pytest.mark.parametrize("state", ["UNAUTHENTICATED", "INTERACTIVE_OBO_ONLY", "PAUSED_AUTH"])
async def test_broker_provider_unavailable_when_not_signed_in(state: str) -> None:
    provider = BrokerCredentialProvider(FakeCredentialBroker(state=state))
    assert await provider.is_available() is False
    with pytest.raises(CredentialUnavailableError):
        await provider.access_token()


async def test_broker_provider_unavailable_when_session_ttl_is_spent() -> None:
    provider = BrokerCredentialProvider(FakeCredentialBroker(remaining_ttl_seconds=0))
    assert await provider.is_available() is False
    with pytest.raises(CredentialUnavailableError):
        await provider.access_token()


async def test_broker_provider_available_while_expiring_soon() -> None:
    provider = BrokerCredentialProvider(FakeCredentialBroker(state="EXPIRING_SOON"))
    assert await provider.is_available() is True


def test_credential_unavailable_error_never_carries_a_token() -> None:
    err = CredentialUnavailableError(CredentialKind.SECURE_CODE, "PAUSED_AUTH")
    assert err.kind is CredentialKind.SECURE_CODE
    assert "PAUSED_AUTH" in str(err)
    assert "Sign in with secure code" in str(err)


class _RaisingBroker(FakeCredentialBroker):
    """Reports RUNNING but its refresh is rejected at call time (real broker RuntimeError)."""

    def __init__(self) -> None:
        super().__init__()
        self.calls = 0

    async def get_access_token(self) -> str:
        self.calls += 1
        self._state = "PAUSED_AUTH"
        raise RuntimeError("refresh rejected with invalid_grant (PAUSED_AUTH)")


async def test_broker_provider_maps_call_time_broker_failures_to_unavailable() -> None:
    broker = _RaisingBroker()
    provider = BrokerCredentialProvider(broker)
    with pytest.raises(CredentialUnavailableError) as exc:
        await provider.access_token()
    assert broker.calls == 1
    assert exc.value.reason == "PAUSED_AUTH"
    assert isinstance(exc.value.__cause__, RuntimeError)
