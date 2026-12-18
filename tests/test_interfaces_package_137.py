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
    # The audit scans every file under backend/codaf (docstrings and comments too) and rejects
    # symlinks. Only auth/secure_code.py may hold the scope/client strings; interfaces never do.
    banned = re.compile(
        r"\ball-apis\b|\bdatabricks-cli\b|night[\s_-]?owl|\bpat_rotator\b|\brotate_pat\b"
        r"|/api/2\.0/token/create",
        re.IGNORECASE,
    )
    files = [p for p in INTERFACES_DIR.rglob("*") if "__pycache__" not in p.parts]
    assert not [p.name for p in files if p.is_symlink()]
    offenders = [
        p.name
        for p in files
        if p.is_file() and banned.search(p.read_text("utf-8", errors="replace"))
    ]
    assert offenders == []
