"""The built-in skills, read straight from the app bundle by the chat agent (#264).

Runs already get them (``codaf.skills.archive``: the Databricks skills always, the Partner
skills of a run's track, or all 18 with no track, #334). The chat agent's ``list_skills``,
``load_skill`` and ``read_skill_files`` read all 57 here, so they are on by default: no catalog,
no publish, and nothing written to the owner's catalog. ``codaf.skills.mcp`` merges the owner's
Unity Catalog skills in.

Reads are read-only, from the two fixed vendored roots, by name allowlist only. A name picks one
of ``builtin_skills()`` (by folder name or SKILL.md name) or nothing. A path is checked by
``bundle.check_path`` and then only looked up among the files ``archive.vendored_skill_files``
walked: regular files only (a symlink anywhere fails the whole read), at most
``MAX_SKILL_FILE_BYTES`` each. An agent's path therefore never reaches the filesystem. Bundled
names are reserved, so a Unity Catalog skill can never shadow one.
"""

from __future__ import annotations

import asyncio
import logging
from functools import lru_cache
from pathlib import Path
from typing import Any, NamedTuple

from codaf.skills.archive import vendored_skill_files
from codaf.skills.bundle import SKILL_MD, parse_frontmatter, shown_text
from codaf.skills.databricks import ALL_DATABRICKS_SKILLS, DATABRICKS_SKILLS_ROOT
from codaf.skills.partner import ALL_PARTNER_SKILLS, PARTNER_SKILLS_ROOT

logger = logging.getLogger(__name__)

BUILTIN_SOURCES = (
    (DATABRICKS_SKILLS_ROOT, ALL_DATABRICKS_SKILLS, "builtin_databricks"),
    (PARTNER_SKILLS_ROOT, ALL_PARTNER_SKILLS, "builtin_partner"),
)
# list_skills shows each built-in on one line; load_skill gives the whole description. 57 lines
# at this length are about 7.3 KiB, which leaves room for the owner's UC skills under the cap.
LISTED_DESCRIPTION_CHARS = 100
NOT_SHOWN = "(binary file, not shown)"


class BuiltinSkill(NamedTuple):
    skill_id: str  # the folder name: what list_skills shows and the worker archive unpacks
    name: str  # its SKILL.md name (u2m's is databricks-isv-u2m)
    description: str
    source: str  # the Agent view's SkillView.source
    root: Path


@lru_cache(maxsize=1)
def builtin_skills() -> tuple[BuiltinSkill, ...]:
    """Every vendored skill, with the name and description from its SKILL.md."""
    out = []
    for root, skills, source in BUILTIN_SOURCES:
        for skill in skills:
            name, description = parse_frontmatter((root / skill / SKILL_MD).read_text())
            out.append(BuiltinSkill(skill, name, description, source, root))
    return tuple(out)


def builtin_names() -> frozenset[str]:
    """The reserved names: every built-in's folder name and SKILL.md name."""
    return frozenset(n for s in builtin_skills() for n in (s.skill_id, s.name))


def find_builtin(name: str) -> BuiltinSkill | None:
    return next((s for s in builtin_skills() if name in (s.skill_id, s.name)), None)


def _short(text: str) -> str:
    flat = " ".join(text.split())
    if len(flat) <= LISTED_DESCRIPTION_CHARS:
        return flat
    return flat[:LISTED_DESCRIPTION_CHARS].rsplit(" ", 1)[0] + "…"


def builtin_listing() -> str:
    """``- <skill_id>: <description, shortened>``, one line per built-in skill."""
    return "\n".join(f"- {s.skill_id}: {_short(s.description)}" for s in builtin_skills())


async def _files(skill: BuiltinSkill) -> dict[str, bytes] | None:
    """The skill's files by path relative to it, or None when it fails the archive's checks."""
    try:
        files = await asyncio.to_thread(vendored_skill_files, skill.root, skill.skill_id)
    except (OSError, ValueError) as exc:  # a tampered bundle: the worker archive fails too
        logger.warning("Built-in skill %s could not be read (%s)", skill.skill_id,
                       type(exc).__name__)
        return None
    prefix = f"{skill.skill_id}/"
    return {rel.removeprefix(prefix): data for rel, data in files}


def _unreadable(skill: BuiltinSkill) -> dict[str, Any]:
    return {"error": f"Built-in skill {skill.skill_id} could not be read"}


async def load_builtin(skill: BuiltinSkill) -> dict[str, Any]:
    files = await _files(skill)
    if files is None:
        return _unreadable(skill)
    return {"skill": files[SKILL_MD].decode("utf-8", "replace"), "source": "built_in"}


async def read_builtin_files(skill: BuiltinSkill, paths: list[str]) -> dict[str, Any]:
    """The named files (all or nothing, like the Skills MCP); images are named, not shown."""
    files = await _files(skill)
    if files is None:
        return _unreadable(skill)
    missing = [p for p in paths if p not in files]
    if missing:
        return {"error": f"Not in built-in skill {skill.skill_id}: {', '.join(missing)}"}
    shown = []
    for path in paths:
        text = shown_text(files[path])
        shown.append(f"=== {path} ===\n{NOT_SHOWN if text is None else text}")
    return {"files": "\n".join(shown), "source": "built_in"}
