"""User-Agent proof: where the repo sets its PWAF User-Agent (issue #181).

``validate_pwaf`` only says PASS or FAIL for "user-agent-telemetry". The proof lists the lines
that match the same patterns (copied from the vendored ``validator.py`` check 1, so the two
agree), as ``path:line`` plus the line text. The text is repo content: control and bidi
characters are removed and each line is capped, and readers still show it as plain text.
"""

from __future__ import annotations

import re
import unicodedata
from pathlib import Path
from typing import Any

from codaf.source_tree.tree import EXCLUDED_DIRS

# validator.py, check 1 (``ua_patterns``), matched case-insensitively as upstream does.
UA_PATTERNS: tuple[str, ...] = (
    r"userAgentEntry",
    r"WithUserAgentEntry",
    r"WithProduct|WithPartner",
    r"with_product|with_partner",
    r"UserAgent=",
    r"UserAgent\.with",
    r"user.agent",
    r"User-Agent",
)
_UA_RE = re.compile("|".join(f"(?:{p})" for p in UA_PATTERNS), re.IGNORECASE)
MAX_HITS = 20
MAX_LINE_CHARS = 200
_BINARY_SNIFF_BYTES = 8192


def clean_text(text: str, limit: int = MAX_LINE_CHARS) -> str:
    """One line of untrusted text: no control, format (bidi) or line-break characters."""
    kept = "".join(
        (" " if ch == "\t" else "") if unicodedata.category(ch)[0] == "C" else ch for ch in text
    )
    return " ".join(kept.split())[:limit]


def user_agent_proof(root: Path, *, max_hits: int = MAX_HITS) -> dict[str, Any]:
    hits: list[dict[str, Any]] = []
    total = 0
    scanned = 0
    for path in sorted(root.rglob("*")):
        rel = path.relative_to(root)
        if path.is_symlink() or not path.is_file() or any(p in EXCLUDED_DIRS for p in rel.parts):
            continue
        data = path.read_bytes()
        if b"\0" in data[:_BINARY_SNIFF_BYTES]:
            continue
        scanned += 1
        for number, line in enumerate(data.decode("utf-8", errors="replace").splitlines(), 1):
            if _UA_RE.search(line):
                total += 1
                if len(hits) < max_hits:
                    hits.append({"path": rel.as_posix(), "line": number, "text": clean_text(line)})
    return {"found": total > 0, "hits": hits, "hits_total": total, "files_scanned": scanned}
