"""Night Owl OAuth scopes: the app's OBO scopes plus `offline_access` (#122, #131).

`offline_access` is what makes the IdP issue a refresh token. `ai-gateway` is required by `ug`,
Claude Code and Codex for `/ai-gateway/*`. `unity-catalog` is required by `ug configure`, which
lists system.ai model services via `/api/2.1/unity-catalog/model-services`. Nothing broader
(`all-apis`, `sql`, `sandbox`, ...) is ever requested, and the public CLI client is never
impersonated.
"""

from __future__ import annotations

NIGHT_OWL_SCOPES: tuple[str, ...] = (
    "model-serving",
    "ai-gateway",
    "unity-catalog",
    "genie",
    "files",
    "offline_access",
)
ALLOWED_NIGHT_OWL_SCOPES: frozenset[str] = frozenset(NIGHT_OWL_SCOPES)
# What the terminal bar shows the served token can do (offline_access is not an API scope).
SERVED_SCOPES: tuple[str, ...] = tuple(s for s in NIGHT_OWL_SCOPES if s != "offline_access")


class NightOwlScopeError(ValueError):
    """A requested scope falls outside the Night Owl allowlist."""


def enforce_scopes(scopes: str | tuple[str, ...] | list[str]) -> tuple[str, ...]:
    raw = scopes if isinstance(scopes, str) else " ".join(scopes)
    parsed = tuple(s for s in raw.replace(",", " ").split() if s)
    if not parsed:
        raise NightOwlScopeError("Night Owl needs at least one OAuth scope")
    outside = sorted(set(parsed) - ALLOWED_NIGHT_OWL_SCOPES)
    if outside:
        raise NightOwlScopeError(
            f"Scopes {outside} are not allowed for Night Owl "
            f"(allowed: {sorted(ALLOWED_NIGHT_OWL_SCOPES)})"
        )
    if "offline_access" not in parsed:
        raise NightOwlScopeError("Night Owl needs offline_access to get a refresh token")
    return parsed
