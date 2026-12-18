"""TDD tests for the separate extras/codaf_night_owl plugin and Marketplace exclusion."""

from __future__ import annotations

import sys
from pathlib import Path

from scripts.audit_marketplace_build import audit_repo

EXTRAS_SRC = Path(__file__).resolve().parent.parent / "extras" / "codaf_night_owl"
if str(EXTRAS_SRC) not in sys.path:
    sys.path.insert(0, str(EXTRAS_SRC))


def test_night_owl_plugin_no_longer_mints_pats_and_marketplace_audit_passes() -> None:
    from codaf_night_owl.plugin import NightOwlAuthPlugin

    plugin = NightOwlAuthPlugin()
    assert plugin.name == "night-owl"
    # #122: Night Owl rides the device-code broker; the PAT create/revoke routes are gone.
    assert not hasattr(plugin, "get_router")
    pkg = EXTRAS_SRC / "codaf_night_owl"
    for path in pkg.glob("*.py"):
        assert "/api/2.0/token/create" not in path.read_text(), path

    # Marketplace audit MUST still pass because Night Owl lives strictly in extras/
    repo_root = Path(__file__).resolve().parent.parent
    assert audit_repo(repo_root) == []
