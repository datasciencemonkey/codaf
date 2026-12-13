"""Pinned tool manifest loader, SHA-256 checksum verifier, and Databricks CLI >= 1.31.0 guard."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
from pathlib import Path
from typing import Any

MIN_DATABRICKS_CLI_VERSION = "1.31.0"
MIN_DATABRICKS_CLI_TUPLE = (1, 31, 0)
_SEMVER_RE = re.compile(r"v?(\d+)\.(\d+)\.(\d+)")
_MANIFEST_PATH = Path(__file__).resolve().parent / "tools.json"


class ChecksumMismatchError(ValueError):
    """Raised when a downloaded or installed tool binary fails SHA-256 verification."""


class VersionFloorError(ValueError):
    """Raised when an installed CLI falls below CoDAF's mandatory version floor."""


def load_tool_manifest(path: Path | None = None) -> dict[str, Any]:
    target = _MANIFEST_PATH if path is None else path
    return dict(json.loads(target.read_text(encoding="utf-8")))


def compute_file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def verify_file_sha256(path: Path, expected_sha256: str) -> str:
    actual = compute_file_sha256(path)
    if actual.lower() != expected_sha256.strip().lower():
        msg = f"SHA-256 mismatch for {path.name}: expected {expected_sha256}, got {actual}"
        raise ChecksumMismatchError(msg)
    return actual


def check_databricks_cli_version(version_output: str) -> tuple[int, int, int]:
    """Parse `databricks --version` output and enforce >= 1.31.0."""
    m = _SEMVER_RE.search(version_output or "")
    if not m:
        raise VersionFloorError(
            f"Unable to parse Databricks CLI version from {version_output!r}; "
            f"minimum required is {MIN_DATABRICKS_CLI_VERSION}"
        )
    parsed = (int(m.group(1)), int(m.group(2)), int(m.group(3)))
    if parsed < MIN_DATABRICKS_CLI_TUPLE:
        raise VersionFloorError(
            f"Databricks CLI {parsed[0]}.{parsed[1]}.{parsed[2]} is below minimum "
            f"required version {MIN_DATABRICKS_CLI_VERSION}"
        )
    return parsed


def inspect_installed_tools(manifest: dict[str, Any] | None = None) -> dict[str, dict[str, Any]]:
    data = load_tool_manifest() if manifest is None else manifest
    result: dict[str, dict[str, Any]] = {}
    for name, meta in (data.get("tools") or {}).items():
        binary = str(meta.get("binary", name))
        resolved = shutil.which(binary)
        result[name] = {
            "binary": binary,
            "required": bool(meta.get("required", False)),
            "min_version": str(meta.get("min_version", "")),
            "installed": resolved is not None,
            "path": resolved,
        }
    return result
