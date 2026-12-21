"""TDD tests for pinned tool checksums, the CLI >= 1.31.0 floor, and /api/setup/status."""

from __future__ import annotations

import hashlib
from pathlib import Path

import httpx
import pytest

from codaf.app import create_main_app
from codaf.bootstrap.verifier import (
    MIN_DATABRICKS_CLI_VERSION,
    ChecksumMismatchError,
    VersionFloorError,
    check_databricks_cli_version,
    load_tool_manifest,
    verify_file_sha256,
)
from codaf.config import load_settings
from codaf.protocols import FakeCredentialBroker


def test_tool_manifest_checksum_verification_and_cli_version_floor(tmp_path: Path) -> None:
    manifest = load_tool_manifest()
    assert "databricks" in manifest["tools"]
    assert manifest["tools"]["databricks"]["required"] is True
    # ug is optional / dev-only for Marketplace builds
    assert manifest["tools"]["ug"]["required"] is False

    sample = tmp_path / "tool.bin"
    sample.write_bytes(b"binary-payload-v1")
    good_sha = hashlib.sha256(b"binary-payload-v1").hexdigest()
    verify_file_sha256(sample, good_sha)

    with pytest.raises(ChecksumMismatchError, match="SHA-256"):
        verify_file_sha256(sample, "0" * 64)

    assert check_databricks_cli_version("Databricks CLI v1.31.0") == (1, 31, 0)
    assert check_databricks_cli_version("Databricks CLI v1.32.4") == (1, 32, 4)

    with pytest.raises(VersionFloorError, match=MIN_DATABRICKS_CLI_VERSION):
        check_databricks_cli_version("Databricks CLI v1.30.9")
    with pytest.raises(VersionFloorError, match=MIN_DATABRICKS_CLI_VERSION):
        check_databricks_cli_version("Databricks CLI v0.229.0")


async def test_setup_api_status_endpoint_and_readme_security_checklist() -> None:
    settings = load_settings({"CODAF_DEV_MODE": "true", "CODAF_OWNER_USER": "owner-42"})
    app = create_main_app(
        settings=settings,
        broker=FakeCredentialBroker(),
    )
    assert "setup" in app.state.mounted_routers

    transport = httpx.ASGITransport(app=app, client=("203.0.113.5", 44444))
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost:8000") as client:
        r = await client.get("/api/setup/status", headers={"X-Forwarded-User": "owner-42"})
        assert r.status_code == 200
        body = r.json()
        assert "tools" in body
        assert "github_authenticated" in body
        assert body["min_databricks_cli"] == MIN_DATABRICKS_CLI_VERSION

    readme = Path("README.md").read_text(encoding="utf-8")
    assert "read-only" in readme.lower()
    assert "pull_request_target" in readme
    assert "workflow_run" in readme
    assert "GitHub Environments" in readme
    assert "sync.exclude" in readme
