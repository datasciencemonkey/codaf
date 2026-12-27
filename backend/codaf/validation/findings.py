"""The reviewer's answer is a claim: check it against the commit before it is stored (#371)."""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from codaf.evidence.tree import HeadTree, unread_kind
from codaf.publisher.bundle_checker import LFS_POINTER_HEADER, SECRET_PATTERNS

MAX_CITED_LINE_CHARS = 2000
# A repo can name tens of thousands of long paths, and this is stored for every item.
MAX_PATHS = 200
MAX_PATHS_BYTES = 16 * 1024
_LINE_END = re.compile(r"\r\n|\r|\n")
# Words about the product, not the product. (``.txt`` files that tools do read are named below.)
_DOCUMENT_SUFFIXES = frozenset({".adoc", ".markdown", ".md", ".mdx", ".rst", ".txt"})
_DOCUMENT_NAMES = frozenset(
    {"authors", "changelog", "contributing", "copying", "license", "notice", "readme"}
)
# A source suffix wins over such a name: ``license.py`` and ``Notice.java`` are code.
_SOURCE_SUFFIXES = frozenset(
    ".bash .c .cc .cjs .clj .cpp .cs .cts .cxx .dart .ex .exs .go .groovy .h .hpp .java .jl .js "
    ".jsx .kt .kts .lua .mjs .mts .php .pl .ps1 .py .pyi .r .rb .rs .scala .sh .sql .swift .ts "
    ".tsx .vb .vue .svelte".split()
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


def _not_text(files: dict[str, Path]) -> dict[str, list[str]]:
    """The files that are in the tree but are not (all) text, by ``unread_kind``."""
    found: dict[str, list[str]] = {"code": [], "data": []}
    for path, file in sorted(files.items()):
        kind = unread_kind(path)
        if kind != "media" and not _fully_readable(file):
            found[kind].append(path)
    return found


def _few(paths: list[str]) -> list[str]:
    """As many of ``paths`` as may be stored, from the front."""
    room = MAX_PATHS_BYTES
    for count, path in enumerate(paths):
        room -= len(path.encode("utf-8", "replace"))
        if room < 0 or count == MAX_PATHS:
            return paths[:count]
    return paths


def shows_code(cite: Citation) -> bool:
    """Whether the cited line is code: not a document's text, and not a comment. A docstring
    passes; only a reader can tell that one."""
    name = cite.path.lower().rsplit("/", 1)[-1]
    stem, suffix = os.path.splitext(name)
    document = suffix in _DOCUMENT_SUFFIXES or (
        stem in _DOCUMENT_NAMES and suffix not in _SOURCE_SUFFIXES
    )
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
    not_text = _not_text(files)
    blocking = sorted([*tree.unread_source, *not_text["code"]])
    unread = blocking + sorted([*tree.unread_data, *not_text["data"]])  # what blocks comes first
    listed = _few(unread)
    vendored = tree.vendored[: len(_few([folder for folder, _ in tree.vendored]))]
    cited = finding.citations if finding else []
    good = [c for c in cited if _holds(files, c)]
    observation: str = finding.observation if finding else "unusable"
    if len(good) < len(cited):
        observation = "unusable"
    elif observation == "not_found":
        observation = "not_found" if searched else "unusable"
    elif not good:
        observation = "unusable"
    elif observation == "supports" and (blocking or not any(shows_code(c) for c in good)):
        # Code nobody read could say otherwise, and a README proves nothing: a person looks.
        observation = "not_found"
    return observation, {
        "reasoning": storable(finding.reasoning) if finding else "The reviewer gave no answer.",
        "citations": [
            {"path": storable(c.path), "line": c.line, "text": storable(c.text)} for c in good
        ],
        "searched": [storable(s) for s in searched],
        "not_read": [storable(p) for p in listed],
        "not_read_more": len(unread) - len(listed),
        "not_read_total": tree.skipped_total + sum(map(len, not_text.values())),
        "vendored": [{"folder": storable(f), "files": n} for f, n in vendored],
        "vendored_more": len(tree.vendored) - len(vendored),
    }
