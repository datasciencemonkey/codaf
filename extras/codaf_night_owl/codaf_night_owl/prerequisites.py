"""What Night Owl needs before it can turn on, in the owner's words (#127).

The DAB vars are checked locally; the custom OAuth app's device-code enablement and scopes can only
be checked by the IdP, so the owner learns about those from the mapped sign-in errors.
"""

from __future__ import annotations

from typing import Any

from codaf_night_owl.scopes import NIGHT_OWL_SCOPES

# `databricks bundle deploy -t dev --var name=value` for each; databricks.yml wires them to
# CODAF_<NAME>. Order is the order the owner sets them in.
DAB_VARS: tuple[tuple[str, str], ...] = (
    ("build_variant", "dev"),
    ("auth_plugin_paths", "extras/codaf_night_owl"),
    ("enable_offline_oauth", "true"),
    ("oauth_client_id", "<id>"),
)
SESSION_CAP_HOURS = 24


def _var(name: str) -> str:
    return f"{name}={dict(DAB_VARS)[name]}"


def missing_dab_vars(settings: Any) -> list[str]:
    """The DAB vars this running app visibly lacks (if the plugin runs, the first two are set)."""
    missing: list[str] = []
    if not getattr(settings, "enable_offline_oauth", False):
        missing.append(_var("enable_offline_oauth"))
    if not getattr(settings, "oauth_client_id", None):
        missing.append(_var("oauth_client_id"))
    return missing


def unavailable_hint(missing: list[str]) -> str:
    """One plain-text paragraph for the knob: what's missing, then every prerequisite."""
    needs = (
        "Night Owl needs " + ", ".join(_var(name) for name, _ in DAB_VARS)
        + " for a custom OAuth app that Databricks support has enabled for device code, with "
        f"scopes {' '.join(NIGHT_OWL_SCOPES)}. Each sign-in lasts up to {SESSION_CAP_HOURS} h."
    )
    if not missing:
        return needs
    return f"Missing: {', '.join(missing)}. {needs}"
