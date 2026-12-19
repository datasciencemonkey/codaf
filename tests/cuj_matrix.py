"""The real-Chrome CUJ screenshot matrix: 2 viewports x 2 themes, for visual verification only.

With ``CODAF_CUJ_SCREENSHOT_DIR`` set, every CUJ walks its full viewport x theme matrix and
leaves the screenshots there. Without it (the default, and CI), each CUJ walks its first
viewport (desktop) in the light theme only. The assertions inside the loops are unchanged;
they just run once instead of four times. See AGENTS.md §5 (testing discipline).
"""

from __future__ import annotations

import os
from typing import TypeVar

FULL_MATRIX = bool(os.environ.get("CODAF_CUJ_SCREENSHOT_DIR"))
THEMES: tuple[str, ...] = ("light", "dark") if FULL_MATRIX else ("light",)

_Views = TypeVar("_Views", list, dict)


def views(all_views: _Views) -> _Views:
    """All viewports for the screenshot matrix, else only the first (desktop) one."""
    if FULL_MATRIX:
        return all_views
    if isinstance(all_views, dict):
        first = next(iter(all_views))
        return {first: all_views[first]}
    return all_views[:1]
