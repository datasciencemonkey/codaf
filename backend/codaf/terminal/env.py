"""Deny-by-default PTY environment builder backed by shared build_child_env (#37)."""

from __future__ import annotations

from collections.abc import Mapping

from codaf.security.child_env import SAFE_CHILD_ENV_KEYS, build_child_env

SAFE_PTY_ENV_KEYS: frozenset[str] = SAFE_CHILD_ENV_KEYS


def build_safe_pty_env(
    source_env: Mapping[str, str] | None = None,
    *,
    extra_safe: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """Construct a deny-by-default shell environment (strips secrets, tokens & credential URLs)."""
    return build_child_env(source_env, extra_safe=extra_safe)
