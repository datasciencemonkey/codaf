"""Read a run's recorded evidence pack back out of Lakebase (issue #181).

The worker records one ``codaf.events`` row per pack (``source='worker'``,
``type='evidence_pack'``; ``EvidencePack.event_data``). This module is the one reader:
``/api/runs`` and its downloads use it, and so can the main agent's ``read_evidence`` tool (A2):

* ``await load_evidence_summary(conn, run_id)`` -> the re-validated summary (no file contents)
  or None;
* ``await load_evidence_files(conn, run_id)`` -> ``{index: (name, media type, bytes)}``, only if
  every listed file passes its sha256 check (a pack is served whole or not at all).

Nothing here reads a run folder: the workspace copy is agent-writable and never served.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import re
from typing import Any
from urllib.parse import quote

from codaf.evidence.templates import MEDIA_TYPES, EvidenceKind

_PWAF_OVERALL = frozenset({"PASS", "WARN", "FAIL"})
_PWAF_COUNTS = ("PASS", "FAIL", "WARN", "SKIP")
_EVIDENCE_NAME = re.compile(r"[^/\\\x00-\x1f\x7f]{1,200}")
_SHA256 = re.compile(r"[0-9a-f]{64}")
_KINDS = frozenset(k.value for k in EvidenceKind)

# The newest worker-recorded pack of a run, without the contents.
SUMMARY_SQL = """
    SELECT e.data - 'contents' FROM codaf.events e
    WHERE e.run_id = %s AND e.type = 'evidence_pack' AND e.source = 'worker'
    ORDER BY e.event_id DESC LIMIT 1
"""
_FULL_SQL = """
    SELECT e.data FROM codaf.events e
    WHERE e.run_id = %s AND e.type = 'evidence_pack' AND e.source = 'worker'
    ORDER BY e.event_id DESC LIMIT 1
"""


class EvidenceUnavailableError(LookupError):
    """The run has no worker-recorded pack, or a listed file failed its sha256 check."""


def _str(value: object, limit: int) -> str | None:
    return value[:limit] if isinstance(value, str) and value.strip() else None


def _count(value: object) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else 0


def listed_files(data: dict[str, Any]) -> list[tuple[int, dict[str, Any]]]:
    """``(index, file)`` for each well-formed listed file; the index addresses ``contents``."""
    files = data.get("files")
    out: list[tuple[int, dict[str, Any]]] = []
    for i, f in enumerate(files if isinstance(files, list) else []):
        if not isinstance(f, dict) or not isinstance(f.get("name"), str):
            continue
        if not _EVIDENCE_NAME.fullmatch(f["name"]) or f["name"] in {".", ".."}:
            continue
        sha = f.get("sha256")
        if f.get("kind") not in _KINDS or not (isinstance(sha, str) and _SHA256.fullmatch(sha)):
            continue
        out.append((i, f))
    return out


def evidence_summary(run_id: str, data: Any) -> dict[str, Any] | None:
    """The stored payload re-validated for display, with this run's download URLs."""
    if not isinstance(data, dict):
        return None
    pwaf = data.get("pwaf") if isinstance(data.get("pwaf"), dict) else {}
    counts = pwaf.get("summary") if isinstance(pwaf.get("summary"), dict) else {}
    ua = data.get("user_agent") if isinstance(data.get("user_agent"), dict) else {}
    pr_url = _str(data.get("pr_url"), 300)
    base = f"/api/runs/{quote(run_id, safe='')}/evidence"
    return {
        "title": _str(data.get("title"), 120),
        "track": _str(data.get("track"), 32),
        "programme": _str(data.get("programme"), 16),
        "pr_url": pr_url if pr_url and pr_url.startswith("https://github.com/") else None,
        "pwaf": {
            "overall": pwaf.get("overall") if pwaf.get("overall") in _PWAF_OVERALL else None,
            "summary": {k: _count(counts.get(k)) for k in _PWAF_COUNTS},
        },
        "user_agent": {
            "found": ua.get("found") is True,
            "hits_total": _count(ua.get("hits_total")),
        },
        "build_report": "found" if data.get("build_report") == "found" else "missing",
        "files": [
            {"name": f["name"], "kind": f["kind"], "size": _count(f.get("size")),
             "url": f"{base}/{i}"}
            for i, f in listed_files(data)
        ],
        "zip_url": f"{base}.zip",
        "stored_in": _str(data.get("stored_in"), 400),
    }


async def _fetch(conn: Any, sql: str, run_id: str) -> Any:
    cur = await conn.execute(sql, (run_id,))
    row = await cur.fetchone()
    return row[0] if row is not None else None


async def load_evidence_summary(conn: Any, run_id: str) -> dict[str, Any] | None:
    """The run's newest evidence pack summary (``evidence_summary``), or None."""
    return evidence_summary(run_id, await _fetch(conn, SUMMARY_SQL, run_id))


async def load_evidence_files(conn: Any, run_id: str) -> dict[int, tuple[str, str, bytes]]:
    """Every listed file of the run's newest pack, each checked against its sha256."""
    data = await _fetch(conn, _FULL_SQL, run_id)
    contents = data.get("contents") if isinstance(data, dict) else None
    if not isinstance(contents, list):
        raise EvidenceUnavailableError("No evidence pack for this run")
    out: dict[int, tuple[str, str, bytes]] = {}
    for i, f in listed_files(data):
        raw = contents[i] if i < len(contents) else None
        try:
            blob = base64.b64decode(raw, validate=True) if isinstance(raw, str) else None
        except (binascii.Error, ValueError):
            blob = None
        if blob is None or hashlib.sha256(blob).hexdigest() != f["sha256"]:
            raise EvidenceUnavailableError("The evidence pack failed its check")
        out[i] = (f["name"], MEDIA_TYPES[EvidenceKind(f["kind"])], blob)
    if not out:
        raise EvidenceUnavailableError("No evidence pack for this run")
    return out
