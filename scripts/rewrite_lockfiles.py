#!/usr/bin/env python3
"""Rewrite Databricks internal proxy URLs in uv.lock and package-lock.json to public registries."""

from __future__ import annotations

import re
import sys
from pathlib import Path

UV_REPLACEMENTS: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(r"https://pypi-proxy\.cloud\.databricks\.com/simple/?"),
        "https://pypi.org/simple",
    ),
    (
        re.compile(r"https://pypi-proxy\.cloud\.databricks\.com/packages/"),
        "https://files.pythonhosted.org/packages/",
    ),
)

NPM_REPLACEMENTS: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(r"https://npm-proxy\.cloud\.databricks\.com/"),
        "https://registry.npmjs.org/",
    ),
)


def _rewrite_file(path: Path, rules: tuple[tuple[re.Pattern[str], str], ...]) -> bool:
    if not path.exists():
        return False
    original = path.read_text(encoding="utf-8")
    updated = original
    for pattern, replacement in rules:
        updated = pattern.sub(replacement, updated)
    if updated != original:
        path.write_text(updated, encoding="utf-8")
        return True
    return False


def rewrite_lockfiles(root: Path) -> list[Path]:
    """Rewrite proxy URLs in uv.lock and frontend/package-lock.json; return modified paths."""
    changed: list[Path] = []
    uv_lock = root / "uv.lock"
    if _rewrite_file(uv_lock, UV_REPLACEMENTS):
        changed.append(uv_lock)
    npm_lock = root / "frontend" / "package-lock.json"
    if _rewrite_file(npm_lock, NPM_REPLACEMENTS):
        changed.append(npm_lock)
    return changed


def main() -> int:
    root = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parent.parent
    changed = rewrite_lockfiles(root)
    if changed:
        for p in changed:
            print(f"Rewrote public registry URLs in {p}")
    else:
        print("Lockfiles already use public registry URLs.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
