"""The install claim screen (#189): one small static page, served before the install is claimed.

It carries no data. ``claim.js`` reads ``GET /api/install/status`` and renders the state with
``textContent`` only; the single button posts ``/api/install/claim``. Strict CSP holds: no
inline script or style, no remote fonts.
"""

from __future__ import annotations

from functools import cache
from pathlib import Path

_DIR = Path(__file__).resolve().parent
ASSETS: dict[str, str] = {"claim.js": "text/javascript", "claim.css": "text/css"}


@cache
def claim_page_html() -> bytes:
    return (_DIR / "index.html").read_bytes()


@cache
def claim_asset(name: str) -> bytes:
    if name not in ASSETS:
        raise KeyError(name)
    return (_DIR / name).read_bytes()
