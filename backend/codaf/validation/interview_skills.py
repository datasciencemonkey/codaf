"""What the agent knows about each partner type, for its turn (#568).

One readable file for each type under ``skills/validation/``: what to listen for and what to have
shown, each with its checklist item and Partner Well Architected Framework page. They are ours, not
vendored. The checklist stays the only truth for what counts, and nothing here reads a skill to
decide something.

They are not built-in skills on purpose: ``list_skills`` does not show them and no Sandbox gets
them. Code puts the right one into the turn, so the agent does not have to remember to load it.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Final

from codaf.validation.checklist import TRACKS

VALIDATION_SKILLS_ROOT = Path(__file__).resolve().parents[3] / "skills" / "validation"
FIRST_TALK: Final = "first-talk"
FOLDERS: Final[dict[str, str]] = {
    "connected_isv": "connected-isv",
    "built_on": "built-on",
    "mcpm": "mcp",
    "delta_sharing": "opensharing",
}
assert set(FOLDERS) == set(TRACKS)


@lru_cache(maxsize=8)
def skill_text(partner_type: str | None) -> str:
    """The skill for a partner type, without its frontmatter; ``None`` (not known yet) gives the
    one about finding out the type. ``LookupError`` for a type that does not exist."""
    folder = FIRST_TALK if partner_type is None else FOLDERS[partner_type]
    text = (VALIDATION_SKILLS_ROOT / folder / "SKILL.md").read_text(encoding="utf-8")
    return text.split("\n---\n", 1)[1].strip()
