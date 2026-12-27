"""The reviewer's answer is a claim: check it against the commit before it is stored (#371)."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from codaf.evidence.tree import HeadTree, may_be_source
from codaf.publisher.bundle_checker import SECRET_PATTERNS

MAX_CITED_LINE_CHARS = 2000


class Citation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: str = Field(max_length=1024)
    line: int = Field(ge=1)
    text: str = Field(max_length=MAX_CITED_LINE_CHARS)


class Finding(BaseModel):
    """One answer. The app supplies the item and the commit; the model cannot choose them."""

    model_config = ConfigDict(extra="forbid")

    observation: Literal["supports", "contradicts", "not_found"]
    reasoning: str = Field(max_length=4000)
    citations: list[Citation] = Field(default_factory=list, max_length=20)


def tree_files(root: Path) -> dict[str, Path]:
    """Every file of the tree by its path in the commit. A path the model gives is only ever
    looked up here, never opened, so nothing outside the tree can be named."""
    return {
        (Path(folder) / name).relative_to(root).as_posix(): Path(folder) / name
        for folder, _, names in os.walk(root)
        for name in names
    }


def file_lines(path: Path) -> list[str] | None:
    """The lines as git and GitHub number them (``splitlines`` also cuts at form feeds and
    Unicode separators), or None for a file that is not text."""
    data = path.read_bytes()
    if b"\0" in data:
        return None
    lines = data.decode("utf-8", "replace").split("\n")
    if lines[-1] == "":
        lines.pop()
    return [line.removesuffix("\r") for line in lines]


def unread_source(tree: HeadTree, files: dict[str, Path]) -> list[str]:
    """The code nobody could read: left out of the tree, or in it but not text (one NUL byte is
    enough to hide a source file from the tools)."""
    not_text = (p for p, f in files.items() if may_be_source(p) and file_lines(f) is None)
    return sorted({*tree.unread_source, *not_text})


def storable(text: str) -> str:
    """No secret from the repo, and nothing Postgres JSONB refuses (NUL, lone surrogates)."""
    for _, pattern in SECRET_PATTERNS:
        text = pattern.sub("[REDACTED]", text)
    return text.replace("\0", "\ufffd").encode("utf-8", "surrogatepass").decode("utf-8", "replace")


def _holds(files: dict[str, Path], cite: Citation) -> bool:
    path = files.get(cite.path)
    lines = file_lines(path) if path is not None else None
    return (
        lines is not None
        and cite.line <= len(lines)
        and bool(cite.text.strip())
        and lines[cite.line - 1] == cite.text
    )


def check_finding(
    tree: HeadTree, finding: Finding | None, *, searched: list[str]
) -> tuple[str, dict[str, Any]]:
    """``(observation, evidence)`` to store. ``searched`` is what the tools really looked at;
    no finding is ``unusable``."""
    files = tree_files(tree.root)
    unread = unread_source(tree, files)
    cited = finding.citations if finding else []
    good = [c for c in cited if _holds(files, c)]
    observation: str = finding.observation if finding else "unusable"
    if len(good) < len(cited):
        observation = "unusable"
    elif observation == "not_found":
        observation = "not_found" if searched else "unusable"
    elif not good:
        observation = "unusable"
    elif observation == "supports" and unread:
        observation = "not_found"  # code nobody read could say otherwise: a person looks
    return observation, {
        "reasoning": storable(finding.reasoning) if finding else "The reviewer gave no answer.",
        "citations": [
            {"path": storable(c.path), "line": c.line, "text": storable(c.text)} for c in good
        ],
        "searched": [storable(s) for s in searched],
        "not_read": [storable(p) for p in unread],
        "not_read_total": tree.skipped_total + len(unread) - len(tree.unread_source),
    }
