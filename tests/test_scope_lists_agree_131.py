"""Guard (#131): every OAuth scope list in the repo agrees with databricks.yml.

`ug configure` lists `system.ai` model services through `/api/2.1/unity-catalog/model-services`,
which needs the `unity-catalog` OAuth scope. The terminal only runs on dev deploys, so only the dev
target asks for it; Marketplace stays least-privilege. Each list below is a copy someone has to
keep in step, so one test reads the bundle and checks all of them.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
EXTRAS_SRC = REPO_ROOT / "extras" / "codaf_night_owl"
if str(EXTRAS_SRC) not in sys.path:
    sys.path.insert(0, str(EXTRAS_SRC))

from codaf_night_owl.prerequisites import SHOWN_SCOPES  # noqa: E402
from codaf_night_owl.scopes import (  # noqa: E402
    ALLOWED_NIGHT_OWL_SCOPES,
    NIGHT_OWL_SCOPES,
    SERVED_SCOPES,
)

from codaf.auth.databricks_oidc import ALLOWED_DEVICE_SCOPES  # noqa: E402
from codaf.terminal.bearer_source import OBO_USER_API_SCOPES  # noqa: E402

TERMINAL_ONLY_SCOPES = ("unity-catalog",)


def _dab() -> dict:
    return yaml.safe_load((REPO_ROOT / "databricks.yml").read_text(encoding="utf-8"))


def _target_scopes(dab: dict, target: str) -> tuple[str, ...]:
    app = dab["targets"][target]["resources"]["apps"]["codaf_app"]
    return tuple(app["user_api_scopes"])


def test_scopes_are_set_per_target_never_on_the_shared_resource() -> None:
    # A list on the shared resource would be concatenated with a target's list on merge, so the
    # Marketplace target couldn't drop a scope. Each target owns its whole list instead.
    dab = _dab()
    assert "user_api_scopes" not in dab["resources"]["apps"]["codaf_app"]
    for target in dab["targets"]:  # a target without a list would get no OBO token at all
        assert _target_scopes(dab, target), target


def test_dev_asks_for_unity_catalog_and_marketplace_does_not() -> None:
    dab = _dab()
    dev, mp = _target_scopes(dab, "dev"), _target_scopes(dab, "marketplace")
    assert dev == ("model-serving", "ai-gateway", "unity-catalog", "genie", "files")
    assert mp == tuple(s for s in dev if s not in TERMINAL_ONLY_SCOPES)
    assert len(set(dev)) == len(dev)


def test_terminal_obo_scope_copy_matches_the_dev_target() -> None:
    # The terminal runs only where enable_terminal is on (dev), so the bar shows the dev scopes.
    assert OBO_USER_API_SCOPES == _target_scopes(_dab(), "dev")


def test_unattended_scopes_are_the_obo_scopes_plus_offline_access() -> None:
    dev = _target_scopes(_dab(), "dev")
    assert NIGHT_OWL_SCOPES == (*dev, "offline_access")
    assert SERVED_SCOPES == dev
    assert ALLOWED_NIGHT_OWL_SCOPES == set(NIGHT_OWL_SCOPES)
    # The core device-code client must accept every scope the plugin asks for.
    assert set(NIGHT_OWL_SCOPES) <= ALLOWED_DEVICE_SCOPES
    assert SHOWN_SCOPES == " ".join(s.replace("-", "‑") for s in NIGHT_OWL_SCOPES)


def test_setup_and_auth_chips_match_the_unattended_scopes() -> None:
    src = (REPO_ROOT / "frontend/src/components/SetupPanel.tsx").read_text(encoding="utf-8")
    m = re.search(r"const UNATTENDED_SCOPES = \[([^\]]*)\]", src)
    assert m, "UNATTENDED_SCOPES literal not found"
    chips = tuple(re.findall(r'"([^"]+)"', m.group(1)))
    assert chips == NIGHT_OWL_SCOPES


def test_prose_scope_lists_match() -> None:
    wanted = " ".join(NIGHT_OWL_SCOPES)
    dab = _dab()
    assert wanted in dab["variables"]["oauth_client_id"]["description"]
    assert wanted in (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    spec = REPO_ROOT / "docs/superpowers/specs/2026-12-13-codaf-design.md"
    assert wanted in spec.read_text(encoding="utf-8")
