"""Which parts this app loads (#394): the one place that turns ``developer_mode`` into code.

It is the only module that imports both parts, and it imports the developer part only when
developer mode is on, so with the flag off none of that code is loaded from here.
"""

from __future__ import annotations

from typing import Any

from codaf.part import Part, Readouts

# The developer app's route modules in ``codaf.api``, until they move to its folder. The registry
# skips them without importing them when developer mode is off.
DEVELOPER_ROUTES = frozenset(
    {
        "attention",
        "auth_secure_code",
        "factories",
        "floor_stream",
        "floor_views",
        "github",
        "mcp",
        "omnigent",
        "run_archive",
        "run_chat",
        "run_terminal",
        "run_terminal_control",
        "runs",
        "sandboxes",
        "skills_write",
        "terminal",
    }
)


def _developer_mode(settings: Any) -> bool:
    return getattr(settings, "developer_mode", False) is True


def routes_left_out(settings: Any) -> frozenset[str]:
    return frozenset() if _developer_mode(settings) else DEVELOPER_ROUTES


def load_parts(settings: Any) -> tuple[Part, ...]:
    from codaf.validation.part import PART as VALIDATION

    if not _developer_mode(settings):
        return (VALIDATION,)
    from codaf.developer.part import PART as DEVELOPER

    return (VALIDATION, DEVELOPER)


def readouts(settings: Any) -> Readouts:
    return load_parts(settings)[-1].readouts
