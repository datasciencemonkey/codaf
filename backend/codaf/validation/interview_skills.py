"""What the agent knows about each partner type (#568), and the depth behind it (#614).

One skill for each type under ``skills/validation/``: what to listen for and what to have shown,
each with its checklist item and Partner Well Architected Framework page. They are ours, not
vendored. The checklist stays the only truth for what counts, and nothing here reads a skill to
decide something.

They are not built-in skills on purpose: ``list_skills`` does not show them and no Sandbox gets
them. Code puts the right one into the turn, so the agent does not have to remember to load it.

A type's folder holds a short ``SKILL.md``, which the talk reads (``skill_text``), and may hold
reference files beside it with the depth, read only when a pass needs them (``skill_reference``),
so the context is not flooded. ``tests/test_validation_skills_568.py`` holds these rules:

- ``SKILL.md``: front matter named ``validation-<folder>``, at most 900 words, every question and
  item of the type named once beside its own page, the "Our own advice" heading last, and at its
  very end one line for each reference file, a relative link and when to read it:
  ``- [video.md](video.md): when you watch the demo video.`` Every link to a local file points to
  a reference file that is there.
- Reference files: only the names in ``REFERENCES``, in the same folder (a type leaves out one it
  does not need), no front matter (each starts with ``# ``), at most 1,500 words each. What holds
  for ``SKILL.md`` holds in each too: no word that says what counts, links only to the checklist's
  pages (or the few the test names), and every backticked word that looks like a checklist id is
  an id of the type's checklist. A reference file may name an item again: it is the depth.
- The first talk (``first-talk``) stays one ``SKILL.md``.
"""

from __future__ import annotations

import re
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
# The only names a reference file may have, each with what it holds
REFERENCES: Final = (
    "questions.md",  # each yes/no question
    "video.md",  # the items a demo shows
    "diagram.md",  # the items the diagram shows
    "other-proof.md",  # documents, code, logs, the metastore
    "asking.md",  # asking about what is still open, in plain words
    "demo-guide.md",  # suggestions for a demo, which the partner may take or leave
)
_LINK: Final = re.compile(r"\]\(([^)\s]+)\)")


@lru_cache(maxsize=8)
def skill_text(partner_type: str | None) -> str:
    """The skill for a partner type, without its frontmatter; ``None`` (not known yet) gives the
    one about finding out the type. ``LookupError`` for a type that does not exist."""
    folder = FIRST_TALK if partner_type is None else FOLDERS[partner_type]
    text = (VALIDATION_SKILLS_ROOT / folder / "SKILL.md").read_text(encoding="utf-8")
    return text.split("\n---\n", 1)[1].strip()


@lru_cache(maxsize=8)
def skill_references(partner_type: str | None) -> tuple[str, ...]:
    """The reference files that the type's SKILL.md links, in its order (none for the first
    talk). ``LookupError`` for a type that does not exist."""
    return tuple(dict.fromkeys(n for n in _LINK.findall(skill_text(partner_type))
                               if n in REFERENCES))


@lru_cache(maxsize=32)
def skill_reference(partner_type: str | None, name: str) -> str:
    """One reference file of the type's skill, by its bare name. ``LookupError`` for a type that
    does not exist, or a name that is not one of the skill's own reference files: only a name
    from that list is joined to the folder, never one from outside."""
    names = skill_references(partner_type)
    if name not in names:
        raise LookupError("not a reference file of this skill")
    folder = FIRST_TALK if partner_type is None else FOLDERS[partner_type]
    text = (VALIDATION_SKILLS_ROOT / folder / names[names.index(name)]).read_text(encoding="utf-8")
    return text.strip()
