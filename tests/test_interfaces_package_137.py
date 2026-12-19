"""TDD (#137): the interfaces package surface.

The audit-safety rule (no banned strings or symlinks under backend/codaf, interfaces included)
is the real Marketplace audit: test_security_cycle5a_scoped_oauth runs it on this repo and
test_marketplace_exclusion covers each ban.
"""

from __future__ import annotations

import codaf.interfaces as interfaces


def test_package_re_exports_the_contracts() -> None:
    expected = {
        "BackgroundPolicy",
        "BrokerCredentialProvider",
        "ComponentContext",
        "ComponentRegistry",
        "CredentialKind",
        "CredentialProvider",
        "CredentialUnavailableError",
        "HardeningFailedError",
        "MainAgent",
        "PreparedWorker",
        "PrepareWorker",
        "SandboxClient",
        "SandboxSpec",
        "WorkerAttempt",
    }
    assert expected <= set(interfaces.__all__)
    for name in interfaces.__all__:
        assert getattr(interfaces, name) is not None

