"""``run_validate_pwaf``: the vendored checker as a plain in-process function (issue #181).

This is the call the main agent (#182) can wrap as a tool. It runs in the app, never in a
Sandbox, and only on a tree the app built (``codaf.evidence.tree.materialize_head_tree``): the
upstream checker follows symlinks and reads every file, so it must never see a downloaded or
agent-written directory.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from codaf.evidence.pwaf import validate_pwaf

PWAF_SOURCE = "databricks-solutions/partner-ai-dev-kit@16d7c18"


def run_validate_pwaf(tree_root: Path) -> dict[str, Any]:
    """Upstream ``validate_pwaf`` on ``tree_root``, with ``connector_dir`` reported as ``"."``.

    Returns ``{"connector_dir": ".", "overall": "PASS"|"WARN"|"FAIL", "checks": [{"status",
    "item", "detail"}], "summary": {"PASS", "FAIL", "WARN", "SKIP"}}``. The local path is
    replaced so no app-container path reaches the evidence pack or the UI.
    """
    result = validate_pwaf(str(tree_root))
    return {**result, "connector_dir": "."}
