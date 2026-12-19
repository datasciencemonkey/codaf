"""Read a run's recorded evidence pack back out of Lakebase (issue #181).

The worker records two ``codaf.events`` rows per pack (``source='worker'``): ``evidence_pack``
holds the summary and the file list with sha256s (or ``status: failed`` and a reason), and
``evidence_files`` holds the base64 contents plus ``pack_event_id``. Lists and the event tails
never read ``evidence_files``. This module is the one reader:
``/api/runs`` and its downloads use it, and so can the main agent's ``read_evidence`` tool (A2):

* ``await load_evidence_summary(conn, run_id)`` -> the re-validated summary (no file contents),
  ``status`` ``built`` or ``failed`` (with ``reason``), or None;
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

_SUMMARY_SQL = """
    SELECT e.event_id, e.data FROM codaf.events e
    WHERE e.run_id = %s AND e.type = 'evidence_pack' AND e.source = 'worker'
    ORDER BY e.event_id DESC LIMIT 1
"""
_CONTENTS_SQL = """
    SELECT e.data -> 'contents' FROM codaf.events e
    WHERE e.run_id = %s AND e.type = 'evidence_files' AND e.source = 'worker'
      AND e.data ->> 'pack_event_id' = %s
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
    files = data.get("files")
    listed = listed_files(data)
    # A malformed listing is served as nothing (load_evidence_files refuses it), so it shows none.
    intact = isinstance(files, list) and len(listed) == len(files) and bool(listed)
    failed = data.get("status") == "failed" or not intact
    pwaf = data.get("pwaf") if isinstance(data.get("pwaf"), dict) else {}
    counts = pwaf.get("summary") if isinstance(pwaf.get("summary"), dict) else {}
    ua = data.get("user_agent") if isinstance(data.get("user_agent"), dict) else {}
    urls = data.get("url_scan") if isinstance(data.get("url_scan"), dict) else {}
    pr_url = _str(data.get("pr_url"), 300)
    base = f"/api/runs/{quote(run_id, safe='')}/evidence"
    return {
        "status": "failed" if failed else "built",
        "reason": (_str(data.get("reason"), 300) or "the evidence pack failed its check")
        if failed
        else None,
        "title": _str(data.get("title"), 120),
        "track": _str(data.get("track"), 32),
        "programme": _str(data.get("programme"), 16),
        # Shown as text only; the card's PR button comes from runs.pr_url and its allowlist.
        "pr_url": pr_url if pr_url and pr_url.startswith("https://") else None,
        "pwaf": {
            "overall": pwaf.get("overall") if pwaf.get("overall") in _PWAF_OVERALL else None,
            "summary": {k: _count(counts.get(k)) for k in _PWAF_COUNTS},
        },
        "user_agent": {
            "found": ua.get("found") is True,
            "hits_total": _count(ua.get("hits_total")),
        },
        # #187: PartyFact's URL/warehouse scan (also a check inside ``pwaf``); packs from before
        # it have none, which reads as not found
        "url_scan": {
            "found": urls.get("found") is True,
            "hits_total": _count(urls.get("hits_total")),
        },
        "build_report": "found" if data.get("build_report") == "found" else "missing",
        "files": [
            {"name": f["name"], "kind": f["kind"], "size": _count(f.get("size")),
             "url": f"{base}/{i}"}
            for i, f in ([] if failed else listed)
        ],
        "zip_url": None if failed else f"{base}.zip",
        "stored_in": _str(data.get("stored_in"), 400),
    }


async def _newest_pack(conn: Any, run_id: str) -> tuple[int, Any] | None:
    cur = await conn.execute(_SUMMARY_SQL, (run_id,))
    row = await cur.fetchone()
    return (int(row[0]), row[1]) if row is not None else None


async def load_evidence_summary(conn: Any, run_id: str) -> dict[str, Any] | None:
    """The run's newest evidence pack summary (``evidence_summary``), or None."""
    pack = await _newest_pack(conn, run_id)
    return evidence_summary(run_id, pack[1]) if pack is not None else None


async def load_evidence_files(conn: Any, run_id: str) -> dict[int, tuple[str, str, bytes]]:
    """Every listed file of the run's newest pack, each checked against its sha256."""
    pack = await _newest_pack(conn, run_id)
    data = pack[1] if pack is not None else None
    if pack is None or not isinstance(data, dict) or data.get("status") == "failed":
        raise EvidenceUnavailableError("No evidence pack for this run")
    files = data.get("files")
    listed = listed_files(data)
    if not isinstance(files, list) or len(listed) != len(files):
        raise EvidenceUnavailableError("The evidence pack failed its check")
    cur = await conn.execute(_CONTENTS_SQL, (run_id, str(pack[0])))
    row = await cur.fetchone()
    contents = row[0] if row is not None else None
    if not isinstance(contents, list):
        raise EvidenceUnavailableError("No evidence pack for this run")
    out: dict[int, tuple[str, str, bytes]] = {}
    for i, f in listed:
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
