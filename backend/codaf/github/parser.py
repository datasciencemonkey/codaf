"""Structured GitHub ticket renderer, Depends-on/paths parser, and TOCTOU hash helper."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field

_DEPENDS_RE = re.compile(r"^\s*Depends\s+on\s*:\s*(.+?)\s*$", re.IGNORECASE | re.MULTILINE)
_DECLARED_PATHS_HEADING_RE = re.compile(
    r"^\s*##\s+Declared\s+Paths\s*$",
    re.IGNORECASE | re.MULTILINE,
)
_NEXT_HEADING_RE = re.compile(r"^\s*##\s+", re.MULTILINE)


@dataclass(frozen=True, slots=True)
class TicketDraft:
    title: str
    goal: str
    acceptance_criteria: list[str] = field(default_factory=list)
    declared_paths: list[str] = field(default_factory=list)
    depends_on: list[int] = field(default_factory=list)


def render_ticket_body(draft: TicketDraft) -> str:
    """Render a canonical CoDAF GitHub issue body."""
    ac_lines = "\n".join(f"- [ ] {item}" for item in draft.acceptance_criteria) or "- [ ] TBD"
    paths_line = ", ".join(f"`{p}`" for p in draft.declared_paths) or "`backend/`"
    deps_line = ", ".join(f"#{n}" for n in draft.depends_on) if draft.depends_on else "none"
    return (
        f"## Goal\n{draft.goal.strip()}\n\n"
        f"## Acceptance Criteria\n{ac_lines}\n\n"
        f"## Declared Paths\n{paths_line}\n\n"
        f"Depends on: {deps_line}\n"
    )


def parse_depends_on(body: str) -> list[int]:
    """Extract ordered, deduplicated integer issue numbers from `Depends on:` lines."""
    seen: set[int] = set()
    ordered: list[int] = []
    for match in _DEPENDS_RE.finditer(body or ""):
        rhs = match.group(1).strip()
        if rhs.lower().startswith("none"):
            continue
        for num_str in re.findall(r"#?(\d+)", rhs):
            num = int(num_str)
            if num not in seen:
                seen.add(num)
                ordered.append(num)
    return ordered


def parse_declared_paths(body: str) -> list[str]:
    """Extract declared file/glob paths under `## Declared Paths`."""
    if not body:
        return []
    m = _DECLARED_PATHS_HEADING_RE.search(body)
    if not m:
        return []
    rest = body[m.end() :]
    next_h = _NEXT_HEADING_RE.search(rest)
    section = rest[: next_h.start()] if next_h else rest

    # Stop at `Depends on:` line if present before next heading
    dep_m = _DEPENDS_RE.search(section)
    if dep_m:
        section = section[: dep_m.start()]

    backticked = re.findall(r"`([^`]+)`", section)
    raw_items = backticked if backticked else re.split(r"[,\n]+", section)
    paths: list[str] = []
    for item in raw_items:
        cleaned = item.strip().lstrip("-* ").strip()
        if cleaned and cleaned not in paths:
            paths.append(cleaned)
    return paths


def compute_ticket_hash(title: str, body: str) -> str:
    """Compute canonical SHA-256 over title + normalized body for TOCTOU approval binding."""
    normalized_title = (title or "").strip()
    normalized_body = (body or "").replace("\r\n", "\n").strip()
    payload = f"{normalized_title}\n---\n{normalized_body}".encode()
    return hashlib.sha256(payload).hexdigest()
