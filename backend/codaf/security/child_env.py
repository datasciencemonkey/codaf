"""Shared process & environment isolation primitives for CoDAF (#37)."""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from pathlib import Path

SAFE_CHILD_ENV_KEYS: frozenset[str] = frozenset(
    {
        "PATH",
        "HOME",
        "USER",
        "SHELL",
        "TERM",
        "LANG",
        "LC_ALL",
        "COLORTERM",
        "EDITOR",
        "TMPDIR",
    }
)

# Non-secret config keys allowed through `extra_safe` even though their names contain a
# sensitive fragment ("auth"). Values are mode names, never credentials (#121).
NON_SECRET_EXTRA_KEYS: frozenset[str] = frozenset({"DATABRICKS_AUTH_TYPE"})

_CRED_URL_RE = re.compile(r"https?://[^/\s:@]+:[^/\s@]+@", re.IGNORECASE)
_SENSITIVE_KEY_FRAGMENTS = ("secret", "token", "key", "password", "cred", "auth", "cookie")


def build_child_env(
    source_env: Mapping[str, str] | None = None,
    *,
    extra_safe: Mapping[str, str] | None = None,
    extra_allowed_keys: tuple[str, ...] = (),
) -> dict[str, str]:
    """Single allowlist-based environment builder for every spawned child process."""
    src = os.environ if source_env is None else source_env
    allowed = SAFE_CHILD_ENV_KEYS | frozenset(extra_allowed_keys)
    clean: dict[str, str] = {}
    for key in allowed:
        val = src.get(key)
        if val is None or _CRED_URL_RE.search(val):
            continue
        low = key.lower()
        if any(bad in low for bad in _SENSITIVE_KEY_FRAGMENTS):
            continue
        clean[key] = val

    clean.setdefault("TERM", "xterm-256color")
    clean.setdefault("PATH", "/usr/local/bin:/usr/bin:/bin")

    if extra_safe:
        for k, v in extra_safe.items():
            low = k.lower()
            if k not in NON_SECRET_EXTRA_KEYS and any(
                bad in low for bad in _SENSITIVE_KEY_FRAGMENTS
            ):
                continue
            if _CRED_URL_RE.search(v):
                continue
            clean[k] = v
    return clean


def write_secret_file_0600(parent_dir: Path, filename: str, content: str) -> Path:
    """Create a 0700 parent dir and write a 0600 secret file with O_NOFOLLOW."""
    parent_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(parent_dir, 0o700)
    target = parent_dir / filename
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(target, flags, 0o600)
    try:
        os.fchmod(fd, 0o600)
        os.write(fd, content.encode("utf-8"))
    finally:
        os.close(fd)
    return target
