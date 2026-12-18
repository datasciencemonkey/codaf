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


# The IdP's RFC 6749 / 8628 `error` -> the owner's next step. One line each, <= 160 chars (the
# knob's error slot). The raw IdP text never reaches the browser; mode.py logs it.
SIGN_IN_ERROR_COPY: dict[str, str] = {
    "invalid_scope": (
        "Databricks refused the scopes. Give the custom OAuth app "
        f"{' '.join(NIGHT_OWL_SCOPES)}, then try again."
    ),
    "unauthorized_client": (
        "This OAuth app can't use device code yet. Ask Databricks support to enable device-code "
        "sign-in for it, then try again."
    ),
    "invalid_client": (
        "Databricks doesn't know this oauth_client_id. Set it to your custom OAuth app's client ID "
        "and redeploy."
    ),
    "access_denied": (
        "The sign-in was declined in Databricks. Try again when you're ready to approve."
    ),
    "expired_token": (
        "The sign-in code expired before it was approved. Try again to get a new code."
    ),
    "slow_down": (
        "Databricks asked CoDAF to check less often and the code ran out. Wait a minute, then "
        "try again."
    ),
}
DEVICE_CODE_UNSUPPORTED_COPY = (
    "This workspace doesn't offer device-code sign-in. Ask Databricks support to enable it for "
    "your custom OAuth app."
)
START_FAILED_COPY = (
    "Couldn't start the Databricks sign-in. Check oauth_client_id and that the custom OAuth app "
    "has device code and the Night Owl scopes."
)
SIGN_IN_FAILED_COPY = "The sign-in was declined or failed. Try again when you're ready."
CODE_EXPIRED_COPY = "The sign-in code expired. Try again to get a new one."
SLOW_DOWN_DETAIL = (
    "Databricks asked CoDAF to check less often. Approve in the Databricks tab; this updates by "
    "itself."
)


def sign_in_error_copy(exc: BaseException, fallback: str) -> str:
    """Next-step copy for a device-code failure, keyed on the IdP's OAuth `error` code."""
    from codaf.auth.databricks_oidc import DeviceCodeUnsupportedError

    if isinstance(exc, DeviceCodeUnsupportedError):
        return DEVICE_CODE_UNSUPPORTED_COPY
    code = getattr(exc, "error", None)
    return SIGN_IN_ERROR_COPY.get(code, fallback) if isinstance(code, str) else fallback


def log_fields(exc: BaseException) -> tuple[str, str, str]:
    """(exception type, OAuth error code, truncated raw IdP description) for logs only."""
    code = getattr(exc, "error", None) or "-"
    desc = getattr(exc, "error_description", None) or ""
    return type(exc).__name__, str(code), repr(str(desc)[:300])
