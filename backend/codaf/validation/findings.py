"""The reviewer's answer is a claim: check it against the commit before it is stored (#371)."""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from codaf.evidence.tree import HeadTree, may_hold_code
from codaf.publisher.bundle_checker import LFS_POINTER_HEADER, SECRET_PATTERNS

MAX_CITED_LINE_CHARS = 2000
_LINE_END = re.compile(r"\r\n|\r|\n")
# Words about the product, not the product. (``.txt`` files that tools do read are named below.)
_DOCUMENT_SUFFIXES = frozenset({".adoc", ".markdown", ".md", ".mdx", ".rst", ".txt"})
_DOCUMENT_NAMES = frozenset(
    {"authors", "changelog", "contributing", "copying", "license", "notice", "readme"}
)
_TXT_CODE = re.compile(r"(?:.*requirements.*|constraints.*|cmakelists)\.txt")
_COMMENT = re.compile(
    r"#(?!include|define|undef|if|elif|else|endif|pragma|import|!?\[)|//|/\*|\*/|\*\s|\*$|<!--|--\s|;"
)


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
    """The lines of a text file, or None if it is not one. A line ends at CRLF, LF or CR, so code
    after a lone CR has its own number. (``splitlines`` also cuts at form feeds and more.)"""
    data = path.read_bytes()
    if b"\0" in data:
        return None
    lines = _LINE_END.split(data.decode("utf-8", "replace"))
    if lines[-1] == "":
        lines.pop()
    return lines


def _fully_readable(path: Path) -> bool:
    data = path.read_bytes()
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        return False
    return b"\0" not in data and not data.startswith(LFS_POINTER_HEADER)


def unread_code(tree: HeadTree, files: dict[str, Path]) -> list[str]:
    """The code nobody could read: left out of the tree, or in it but not (all) text."""
    opaque = (p for p, f in files.items() if may_hold_code(p) and not _fully_readable(f))
    return sorted({*tree.unread_source, *opaque})


def shows_code(cite: Citation) -> bool:
    """Whether the cited line is code: not a document's text, and not a comment. A docstring
    passes; only a reader can tell that one."""
    name = cite.path.lower().rsplit("/", 1)[-1]
    stem, suffix = os.path.splitext(name)
    document = stem in _DOCUMENT_NAMES or suffix in _DOCUMENT_SUFFIXES
    return (not document or bool(_TXT_CODE.fullmatch(name))) and not _COMMENT.match(
        cite.text.strip()
    )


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
    unread = unread_code(tree, files)
    cited = finding.citations if finding else []
    good = [c for c in cited if _holds(files, c)]
    observation: str = finding.observation if finding else "unusable"
    if len(good) < len(cited):
        observation = "unusable"
    elif observation == "not_found":
        observation = "not_found" if searched else "unusable"
    elif not good:
        observation = "unusable"
    elif observation == "supports" and (unread or not any(shows_code(c) for c in good)):
        # Code nobody read could say otherwise, and a README proves nothing: a person looks.
        observation = "not_found"
    return observation, {
        "reasoning": storable(finding.reasoning) if finding else "The reviewer gave no answer.",
        "citations": [
            {"path": storable(c.path), "line": c.line, "text": storable(c.text)} for c in good
        ],
        "searched": [storable(s) for s in searched],
        "not_read": [storable(p) for p in unread],
        "not_read_total": tree.skipped_total + len(unread) - len(tree.unread_source),
        "vendored": [{"folder": storable(f), "files": n} for f, n in tree.vendored],
    }
