"""The real-Chrome CUJ screenshot matrix: 2 viewports x 2 themes, for visual verification only.

With ``CODAF_CUJ_SCREENSHOT_DIR`` set, every CUJ walks its full viewport x theme matrix and
leaves the screenshots there. Without it (the default, and CI), each CUJ walks its first
viewport (desktop) in the light theme only. The assertions inside the loops are unchanged;
they just run once instead of four times. See AGENTS.md §5 (testing discipline).
"""

from __future__ import annotations

import os
from typing import Any, TypeVar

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


def developer_view(ctx: Any) -> None:
    """Every page of this browser context opens in the Developer view (#373), set before it loads.

    The developer CUJs run on a server with developer mode on, where the app opens in the
    Validation view unless ``pf-view`` says otherwise. The setting does nothing in a build that
    has no view toggle.
    """
    ctx.add_init_script("window.localStorage.setItem('pf-view', 'developer')")
