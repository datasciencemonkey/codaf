"""The one door out: what a package holds, the owner's approval of it, and sending it.

The rule this module exists for has no exceptions: a partner's file goes into their own private
volume, is opened and checked there, and only then may leave, in a package the owner approved.
Source code never leaves.

* Only this module writes to the outbox, and only the owner's request may call it. No agent tool
  and no background handler may import it; ``tests/test_validation_package_w7.py`` asserts that.
* Nothing the caller says about the contents is believed. ``approve`` and ``send`` each work out
  the files, ``can_send`` and the manifest again from the record.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from typing import Any

from codaf import __version__
from codaf.validation.record import Row, Snapshot
from codaf.validation.status import FILE_SOURCES, Observation, _is_current

# A repo bundle is not here, and never may be
SHAREABLE_KINDS = frozenset({"demo", "diagram", "other"})
MAX_NAME = 80


# --- The manifest -----------------------------------------------------------------------------


def _last_part(name: str) -> str:
    """The file's own name: a path in front of it could be a path in the partner's repo."""
    return re.split(r"[/\\]", name)[-1]


def entry_name(file_id: str, name: str) -> str:
    """Where a file goes in the zip. A name can neither leave ``files/`` nor hide what it is."""
    plain = re.sub(r"[^A-Za-z0-9._-]+", "_", _last_part(name))
    plain = re.sub(r"^\.+", "_", plain) or "_"
    if len(plain) > MAX_NAME:
        stem, dot, suffix = plain.rpartition(".")
        end = dot + suffix if stem and len(suffix) <= 10 else ""
        plain = plain[: MAX_NAME - len(end)] + end
    return f"files/{file_id}-{plain}"


def shareable_files(snapshot: Snapshot) -> list[Row]:
    """The only files that may leave: of a shareable kind, checked, in the open cycle."""
    return [
        f for f in snapshot.files
        if f["kind"] in SHAREABLE_KINDS and f["state"] == "checked"
        and f["cycle_id"] == snapshot.cycle["cycle_id"]
    ]


def _moments(evidence: Any) -> list[dict[str, float]]:
    """Only the times. What was seen at them is the reader's reasoning, which stays."""
    times = []
    for moment in evidence.get("moments") or ():
        start, end = moment.get("start_s"), moment.get("end_s")
        if all(isinstance(t, int | float) and math.isfinite(t) for t in (start, end)):
            times.append({"start_s": float(start), "end_s": float(end)})
    return times


def _evidence(snapshot: Snapshot) -> tuple[dict[str, list[Row]], dict[str, str]]:
    """Per item, what each source answered; and the partner's own words, which are not evidence.

    Only answers that count toward the status are listed: the newest about each subject.
    """
    newest: dict[tuple[str, str, str], Row] = {}
    for row in snapshot.observations:
        obs = Observation(
            row["observation_id"], row["item_id"], row["source"], row["subject"],
            row["observation"], row["evidence"],
        )
        if _is_current(obs, snapshot.basis):
            newest[obs.item_id, obs.source, "" if obs.source == "log" else obs.subject] = row
    listed: dict[str, list[Row]] = {}
    claims: dict[str, str] = {}
    for (item_id, source, subject), row in sorted(newest.items(), key=lambda pair: pair[0]):
        if source == "partner":
            claims[item_id] = row["evidence"]["words"]
            continue
        entry = {"source": source, "observation": row["observation"]}
        if source in FILE_SOURCES:
            entry["file_id"] = subject
        if source == "demo":
            entry["moments"] = _moments(row["evidence"])
        listed.setdefault(item_id, []).append(entry)
    return listed, claims


def _withdrawn(snapshot: Snapshot) -> list[Row]:
    """Files the partner removed after a reader found that they contradicted an item."""
    against: dict[str, set[str]] = {}
    for o in snapshot.observations:
        if o["source"] in FILE_SOURCES and o["observation"] == "contradicts":
            against.setdefault(o["subject"], set()).add(o["item_id"])
    return [
        {"name": _last_part(f["name"]), "kind": f["kind"], "sha256": f["sha256"],
         "contradicted": sorted(against[f["file_id"]])}
        for f in snapshot.files if f["state"] == "removed" and f["file_id"] in against
    ]


def canonical_json(manifest: dict[str, Any]) -> bytes:
    """The one spelling of a manifest: these bytes are what is hashed, approved and sent."""
    return json.dumps(
        manifest, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False
    ).encode("ascii")


def build_manifest(
    snapshot: Snapshot, *, app_version: str = __version__
) -> tuple[dict[str, Any], str]:
    """What the package would hold now, and the SHA-256 the owner approves.

    Every field is named here on purpose, so nothing new in the record can leave by itself. It has
    no date: the same record always gives the same manifest.
    """
    validation, cycle, checklist = snapshot.validation, snapshot.cycle, snapshot.checklist
    evidence, claims = _evidence(snapshot)
    files = shareable_files(snapshot)
    included = {f["file_id"] for f in files}
    manifest = {
        "format": "partyfact-package@1",
        "app_version": app_version,
        "validation_id": validation["validation_id"],
        "cycle_id": cycle["cycle_id"],
        "cycle_number": cycle["number"],
        "origin": cycle["origin"],
        "partner_name": validation["partner_name"],
        "product_name": validation["product_name"],
        "track": validation["track"],
        # The hash of the file the statuses below were worked out with
        "checklist": {"id": checklist.ref, "sha256": snapshot.checklist_sha256}
        if checklist else None,
        "score": snapshot.score,
        "commit_sha": cycle["commit_sha"],
        "expectations": validation["expectations"],
        "points": [
            {"title": p["title"], "detail": p["detail"], "source": p["source"],
             "file_id": p["file_id"] if p["file_id"] in included else None,
             "start_s": p["start_s"]}
            for p in snapshot.points if p["state"] == "confirmed"
        ],
        "facts": [
            {"id": fact_id, "value": f["value"], "reason": None if f["value"] else f["reason"]}
            for fact_id, f in sorted(snapshot.facts.items())
        ],
        "items": [
            {"id": r.item.id, "title": r.item.title, "must_pass": r.item.must_pass,
             "status": r.status, "evidence": evidence.get(r.item.id, [])}
            for r in snapshot.results
        ],
        "claims": [{"item_id": i, "words": words} for i, words in sorted(claims.items())],
        "files": [
            {"file_id": f["file_id"], "name": _last_part(f["name"]), "kind": f["kind"],
             "size_bytes": f["size_bytes"], "sha256": f["sha256"],
             "entry": entry_name(f["file_id"], f["name"])}
            for f in files
        ],
        "withdrawn_files": _withdrawn(snapshot),
    }
    return manifest, hashlib.sha256(canonical_json(manifest)).hexdigest()
