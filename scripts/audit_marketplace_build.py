#!/usr/bin/env python3
"""Audit CoDAF repo for Marketplace compliance (zero Night Owl/PAT code & public lockfiles)."""

from __future__ import annotations

import re
import sys
from pathlib import Path

import yaml

FORBIDDEN_CORE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("night_owl", re.compile(r"\bnight_owl\b|\bcodaf_night_owl\b", re.IGNORECASE)),
    ("pat_rotator", re.compile(r"\bpat_rotator\b|\brotate_pat\b", re.IGNORECASE)),
    ("token_create_api", re.compile(r"/api/2\.0/token/create", re.IGNORECASE)),
)

FORBIDDEN_LOCKFILE_HOST = "cloud.databricks.com"


def audit_repo(root: Path) -> list[str]:
    """Return a list of Marketplace compliance errors (empty list == PASS)."""
    errors: list[str] = []

    # 1. Verify root databricks.yml marketplace target excludes extras/**
    dab_path = root / "databricks.yml"
    if not dab_path.exists():
        errors.append("Missing root databricks.yml")
    else:
        dab = yaml.safe_load(dab_path.read_text(encoding="utf-8")) or {}
        targets = dab.get("targets") or {}
        mp = targets.get("marketplace") or {}
        excludes = (mp.get("sync") or {}).get("exclude") or []
        if "extras/**" not in excludes:
            errors.append(
                "databricks.yml targets.marketplace.sync.exclude must include 'extras/**'"
            )

        # Ensure app.yaml does not declare user_api_scopes (belongs on DAB app resource)
        apps = (dab.get("resources") or {}).get("apps") or {}
        if not apps:
            errors.append("databricks.yml must declare resources.apps")

    app_yaml_path = root / "app.yaml"
    if not app_yaml_path.exists():
        errors.append("Missing root app.yaml")
    else:
        app_yaml = yaml.safe_load(app_yaml_path.read_text(encoding="utf-8")) or {}
        if "user_api_scopes" in app_yaml:
            errors.append("user_api_scopes belongs in databricks.yml, not app.yaml")

    # 2. Verify zero Night Owl / PAT-rotation files or symbols under backend/codaf/
    core_dir = root / "backend" / "codaf"
    if core_dir.exists():
        for path in sorted(core_dir.rglob("*.py")):
            rel = path.relative_to(root).as_posix()
            if "night_owl" in rel.lower() or "pat_rotat" in rel.lower():
                errors.append(f"Forbidden Night Owl/PAT filename in core package: {rel}")
            text = path.read_text(encoding="utf-8", errors="replace")
            for label, pattern in FORBIDDEN_CORE_PATTERNS:
                if pattern.search(text):
                    errors.append(f"Forbidden pattern '{label}' found in core file: {rel}")

    # 3. Verify committed lockfiles contain zero internal Databricks proxy URLs
    for rel_lock in ("uv.lock", "frontend/package-lock.json"):
        lock_path = root / rel_lock
        if lock_path.exists():
            text = lock_path.read_text(encoding="utf-8", errors="replace")
            if FORBIDDEN_LOCKFILE_HOST in text:
                errors.append(
                    f"Internal proxy host '{FORBIDDEN_LOCKFILE_HOST}' found in {rel_lock}; "
                    "run scripts/rewrite_lockfiles.py before committing"
                )

    return errors


def main() -> int:
    root = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parent.parent
    errors = audit_repo(root)
    if errors:
        print("Marketplace build audit FAILED:", file=sys.stderr)
        for err in errors:
            print(f"  - {err}", file=sys.stderr)
        return 1
    print(f"Marketplace build audit PASSED ({root})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
