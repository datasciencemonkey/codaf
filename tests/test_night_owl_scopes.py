"""TDD: Night Owl OAuth scopes stay inside the allowed offline set plus `ai-gateway` (#122)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

EXTRAS_SRC = Path(__file__).resolve().parent.parent / "extras" / "codaf_night_owl"
if str(EXTRAS_SRC) not in sys.path:
    sys.path.insert(0, str(EXTRAS_SRC))

from codaf_night_owl.scopes import (  # noqa: E402
    ALLOWED_NIGHT_OWL_SCOPES,
    NIGHT_OWL_SCOPES,
    SERVED_SCOPES,
    NightOwlScopeError,
    enforce_scopes,
)

from codaf.auth.databricks_oidc import ALLOWED_DEVICE_SCOPES  # noqa: E402


def test_default_scopes_are_minimal_and_include_ai_gateway_for_ug_claude_codex() -> None:
    assert NIGHT_OWL_SCOPES == (
        "model-serving", "ai-gateway", "unity-catalog", "genie", "files", "offline_access"
    )
    assert ALLOWED_NIGHT_OWL_SCOPES == {
        "model-serving", "genie", "files", "offline_access", "ai-gateway", "unity-catalog"
    }
    # Every scope we ask for is also one the core device-code client accepts.
    assert set(NIGHT_OWL_SCOPES) <= ALLOWED_DEVICE_SCOPES
    assert "offline_access" not in SERVED_SCOPES and "ai-gateway" in SERVED_SCOPES


@pytest.mark.parametrize(
    "bad",
    [
        "all-apis offline_access",
        "model-serving sql offline_access",
        "sandbox offline_access",
        "model-serving ai-gateway",  # no offline_access -> no refresh token -> no Night Owl
        "",
        "model-serving,databricks-cli offline_access",
    ],
)
def test_anything_outside_the_allowlist_is_rejected(bad: str) -> None:
    with pytest.raises(NightOwlScopeError):
        enforce_scopes(bad)


def test_enforce_normalises_order_and_separators() -> None:
    assert enforce_scopes("offline_access,ai-gateway  model-serving") == (
        "offline_access", "ai-gateway", "model-serving"
    )
