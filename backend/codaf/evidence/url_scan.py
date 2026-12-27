"""PartyFact's own hard-coded workspace URL and warehouse scan (issue #187).

Upstream ``validate_pwaf`` (vendored byte-for-byte, never patched) skips every line containing
``//`` when it looks for hard-coded workspace URLs, so any ``https://`` line passes its
"no-hardcoded-credentials" check. This scan runs beside it as a separate evidence-pack check
(``URL_SCAN_ITEM``): it reads the same app-built head tree and does not skip comment markers.

Every pattern is linear (no nested or overlapping quantifiers that can backtrack), unlike
upstream's URL lookahead, which is quadratic on whitespace runs. Matched lines are repo content:
they are cleaned with ``clean_text`` and shown as plain text.
"""

from __future__ import annotations

import os
import re
import stat
from pathlib import Path
from typing import Any

from codaf.evidence.user_agent import clean_text
from codaf.source_tree.tree import EXCLUDED_DIRS

URL_SCAN_ITEM = "codaf-url-scan"
MAX_HITS = 20
_BINARY_SNIFF_BYTES = 8192
# Prose and template files carry example hosts; real code and config (including a committed
# ``.env``) are scanned.
_DOC_SUFFIXES = frozenset({".md", ".markdown", ".txt", ".rst", ".template", ".example"})

_HOST_SUFFIXES: tuple[tuple[str, str], ...] = (
    (r"cloud\.databricks\.com", "AWS workspace URL"),
    (r"cloud\.databricks\.us", "AWS GovCloud workspace URL"),
    (r"azuredatabricks\.net", "Azure workspace URL"),
    (r"databricks\.azure\.us", "Azure Government workspace URL"),
    (r"databricks\.azure\.cn", "Azure China workspace URL"),
    (r"gcp\.databricks\.com", "GCP workspace URL"),
)
# A host is whole DNS labels (no start inside another host), then a Databricks suffix.
_HOST_RE = re.compile(
    r"(?<![A-Za-z0-9.-])([a-z0-9][a-z0-9-]*(?:\.[a-z0-9-]+)*?)\.("
    + "|".join(s for s, _ in _HOST_SUFFIXES)
    + r")(?![A-Za-z0-9-])",
    re.IGNORECASE,
)
_HOST_LABELS = {s.replace("\\", ""): label for s, label in _HOST_SUFFIXES}
# Account consoles and obvious placeholders are not a workspace.
_NOT_A_WORKSPACE = frozenset({"accounts", "login", "www", "docs"})
_PLACEHOLDER_WORDS = ("example", "your", "xxxx", "placeholder")
_EXAMPLE_PREFIX = re.compile(r"(?:e\.g\.|example:)\s{0,3}(?:https?://)?$", re.IGNORECASE)

_ID_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(r"/sql/1\.0/(?:warehouses|endpoints)/[0-9a-f]{16}(?![0-9a-f])", re.IGNORECASE),
        "warehouse id",
    ),
    (
        re.compile(
            r"warehouse[_-]?id[\"']?\s{0,4}[:=]\s{0,4}[\"']?[0-9a-f]{16}(?![0-9a-f])",
            re.IGNORECASE,
        ),
        "warehouse id",
    ),
    (
        re.compile(r"/sql/protocolv1/o/[0-9]{1,20}/[0-9]{4}-[0-9]{6}-[a-z0-9]{8}"),
        "cluster HTTP path",
    ),
)


def _host_label(line: str) -> str | None:
    for match in _HOST_RE.finditer(line):
        host = match.group(1).lower()
        if host.split(".")[0] in _NOT_A_WORKSPACE:
            continue
        if any(word in host for word in _PLACEHOLDER_WORDS):
            continue
        if _EXAMPLE_PREFIX.search(line[max(0, match.start() - 24) : match.start()]):
            continue
        return _HOST_LABELS[match.group(2).lower()]
    return None


def line_labels(line: str) -> list[str]:
    """The kinds of hard-coded value on one line (each kind at most once)."""
    labels: list[str] = []
    host = _host_label(line)
    if host:
        labels.append(host)
    for pattern, label in _ID_PATTERNS:
        if label not in labels and pattern.search(line):
            labels.append(label)
    return labels


def _source_files(root: Path) -> list[Path]:
    out: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = sorted(d for d in dirnames if d not in EXCLUDED_DIRS)
        for name in filenames:
            path = Path(dirpath) / name
            if path.suffix.lower() in _DOC_SUFFIXES:
                continue
            st = path.lstat()
            if stat.S_ISREG(st.st_mode):
                out.append(path)
    return sorted(out, key=lambda p: p.relative_to(root).as_posix())


def scan_workspace_urls(root: Path, *, max_hits: int = MAX_HITS) -> dict[str, Any]:
    """``{found, hits_total, hits[{path, line, label, text}], files_scanned}`` for ``root``."""
    hits: list[dict[str, Any]] = []
    total = 0
    scanned = 0
    for path in _source_files(root):
        data = path.read_bytes()
        if b"\0" in data[:_BINARY_SNIFF_BYTES]:
            continue
        scanned += 1
        rel = path.relative_to(root).as_posix()
        for number, line in enumerate(data.decode("utf-8", errors="replace").splitlines(), 1):
            for label in line_labels(line):
                total += 1
                if len(hits) < max_hits:
                    hits.append(
                        {"path": rel, "line": number, "label": label, "text": clean_text(line)}
                    )
    return {"found": total > 0, "hits": hits, "hits_total": total, "files_scanned": scanned}


def url_scan_check(result: dict[str, Any]) -> dict[str, str]:
    """The scan as one evidence check, in validate_pwaf's ``{status, item, detail}`` shape."""
    if not result["found"]:
        return {
            "status": "PASS",
            "item": URL_SCAN_ITEM,
            "detail": "PartyFact scan (not upstream validate_pwaf): no hard-coded workspace "
            "URLs or warehouse ids",
        }
    listed = "; ".join(f"{h['path']}:{h['line']} ({h['label']})" for h in result["hits"][:5])
    more = result["hits_total"] - min(5, len(result["hits"]))
    return {
        "status": "FAIL",
        "item": URL_SCAN_ITEM,
        "detail": f"PartyFact scan (not upstream validate_pwaf): {result['hits_total']} "
        f"hard-coded value(s): {listed}" + (f"; + {more} more" if more > 0 else ""),
    }
