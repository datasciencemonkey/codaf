"""TDD (#137): the interfaces package surface and its audit-safety rule."""

from __future__ import annotations

import re
from pathlib import Path

import codaf.interfaces as interfaces

INTERFACES_DIR = Path(interfaces.__file__).parent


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


def test_interface_files_avoid_strings_the_marketplace_audit_bans() -> None:
    # Until #136 lands the audit bans these in all of backend/codaf; afterwards only
    # auth/secure_code.py may hold them. Interfaces must never need them.
    banned = re.compile(r"\ball-apis\b|\bdatabricks-cli\b", re.IGNORECASE)
    offenders = [
        p.name for p in INTERFACES_DIR.rglob("*.py") if banned.search(p.read_text("utf-8"))
    ]
    assert offenders == []
