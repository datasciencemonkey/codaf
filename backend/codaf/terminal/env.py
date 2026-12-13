"""Deny-by-default PTY environment builder stripping secrets & credential-bearing URLs."""

from __future__ import annotations

import os
import re
from collections.abc import Mapping

SAFE_PTY_ENV_KEYS: frozenset[str] = frozenset(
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

_CRED_URL_RE = re.compile(r"https?://[^/\s:@]+:[^/\s@]+@", re.IGNORECASE)


def build_safe_pty_env(
    source_env: Mapping[str, str] | None = None,
    *,
    extra_safe: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """Construct a deny-by-default shell environment (strips secrets, tokens & credential URLs)."""
    src = os.environ if source_env is None else source_env
    clean: dict[str, str] = {}
    for key in SAFE_PTY_ENV_KEYS:
        val = src.get(key)
        if val is None or _CRED_URL_RE.search(val):
            continue
        clean[key] = val

    clean.setdefault("TERM", "xterm-256color")
    clean.setdefault("PATH", "/usr/local/bin:/usr/bin:/bin")

    if extra_safe:
        for k, v in extra_safe.items():
            low = k.lower()
            if any(bad in low for bad in ("secret", "token", "key", "password", "cred")):
                continue
            if _CRED_URL_RE.search(v):
                continue
            clean[k] = v
    return clean
