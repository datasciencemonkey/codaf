"""Track to partner-skills mapping for workers (spec §10, issue #181).

The 18 Partner AI Dev-Kit skills are vendored flat under ``skills/partner/`` (pin, licence and
re-sync recipe: ``skills/partner/VENDORED.md``). A run's track picks a bundle, and a run with no
track (every run started from chat, #334) gets all 18; every worker also gets the Databricks agent
skills (``codaf.skills.databricks``). ``codaf.skills.archive`` packs both for ``prepare_worker``.

Bundles. The dev-kit is the PWAF kit for partner integrations, so Connected ISV and Built-On get
all 18. MCPM (MCP servers calling Databricks) gets the Python and REST skills, auth, telemetry,
testing and the build report. Delta Sharing (PWAF) gets the SDK and REST skills a provider uses
to manage shares, plus the same auth, telemetry, testing and build-report skills. Skills link to
each other (``../<skill>/SKILL.md``); a test keeps each bundle closed under those links.
"""

from __future__ import annotations

from enum import StrEnum
from pathlib import Path

PARTNER_SKILLS_ROOT = Path(__file__).resolve().parents[3] / "skills" / "partner"
"""``<app root>/skills/partner``: the app runs from its source tree (``PYTHONPATH=backend``)."""


class Track(StrEnum):
    """The four validation tracks (spec §10). Values match the frontend ``Track`` ids."""

    CONNECTED_ISV = "connected_isv"
    MCPM = "mcpm"
    BUILT_ON = "built_on"
    DELTA_SHARING = "delta_sharing"


ALL_PARTNER_SKILLS: tuple[str, ...] = (
    "adding-databricks-connector",
    "build-report",
    "connector-structure",
    "connector-testing",
    "databricks-connect",
    "go-sdk",
    "go-sql-driver",
    "java-jdbc",
    "java-sdk",
    "nodejs-sql-driver",
    "python-dbconnect",
    "python-sdk",
    "python-sql-connector",
    "python-sqlalchemy",
    "rest-api",
    "telemetry-attribution",
    "testing",
    "u2m",
)

TRACK_SKILLS: dict[Track, tuple[str, ...]] = {
    Track.CONNECTED_ISV: ALL_PARTNER_SKILLS,
    Track.BUILT_ON: ALL_PARTNER_SKILLS,
    Track.MCPM: (
        "build-report",
        "connector-testing",
        "python-sdk",
        "python-sql-connector",
        "rest-api",
        "telemetry-attribution",
        "testing",
        "u2m",
    ),
    Track.DELTA_SHARING: (
        "build-report",
        "connector-testing",
        "go-sdk",
        "java-sdk",
        "python-sdk",
        "rest-api",
        "telemetry-attribution",
        "testing",
        "u2m",
    ),
}


def partner_skills(track: Track | None) -> tuple[str, ...]:
    """The Dev-Kit skills a run gets: its track's bundle, or the whole kit with no track (#334)."""
    return ALL_PARTNER_SKILLS if track is None else TRACK_SKILLS[Track(track)]
