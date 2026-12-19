"""The outcome of one Sandbox run, read from its downloaded run folder (#145, spec §7.5, §9).

Everything here is **hostile input** written by the worker's agent or by hooks running as the
agent's user, so it is shown to the owner as a convenience, never as an audit record:

* ``result.json``: ``status``, ``exit_code``, ``timed_out``, ``failure_reason`` and the
  wrapper's ``summary`` (the agent's final message).
* hook denials: ``approval_requests.jsonl`` (pf-guard writes one per deny, with its fixed reason
  text), else pf-guard ``deny`` decisions from ``hook_events.jsonl`` / ``events.jsonl``.
* judge flags: pf-judge records from ``hook_events.jsonl`` / ``events.jsonl`` that flagged an
  injection or blocked the output. Each keeps ``blocked`` (strictly ``true``), so the view can
  tell a block (score >= 0.9, or a fail-closed judge failure) from a flag that let the output
  through with a warning (0.8 <= score < 0.9, owner decision 2026-12-19). The judge's own
  ``detail`` text is never copied.

Values are type-checked, strings are capped, lists hold at most ``MAX_LISTED`` items (totals
count everything), and a symlink or unreadable file is skipped.
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

MAX_LISTED = 20
JUDGE_FLAG_OUTCOMES = frozenset({"injection_flagged", "injection_blocked"})
MAX_LINES = 20_000
SUMMARY_CHARS = 2000
REASON_CHARS = 200
COMMAND_CHARS = 300
NAME_CHARS = 64


def _text(value: object, limit: int) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = value.strip()
    return cleaned[:limit] if cleaned else None


def _int(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value if -(2**31) <= value < 2**31 else None


def _probability(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    number = float(value)
    return round(number, 4) if 0.0 <= number <= 1.0 else None


def _records(path: Path | None) -> Iterator[dict[str, Any]]:
    """JSON objects, one per line; anything else (or a symlink) is skipped."""
    if path is None:
        return
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except OSError:
        return
    with os.fdopen(fd, "rb") as fh:
        for count, raw in enumerate(fh):
            if count >= MAX_LINES:
                return
            try:
                record = json.loads(raw)
            except (ValueError, RecursionError):
                continue
            if isinstance(record, dict):
                yield record


def _denial(record: dict[str, Any]) -> dict[str, Any]:
    return {
        "tool": _text(record.get("tool"), NAME_CHARS) or "unknown",
        "layer": _text(record.get("layer"), NAME_CHARS),
        "reason": _text(record.get("reason"), REASON_CHARS),
        "command": _text(record.get("command"), COMMAND_CHARS),
    }


def summarize_run_folder(
    *,
    result: dict[str, Any],
    events_path: Path | None = None,
    hook_events_path: Path | None = None,
    approval_requests_path: Path | None = None,
) -> dict[str, Any]:
    """The run outcome the results view shows (see the module docstring)."""
    denials = [_denial(r) for r in _records(approval_requests_path)]
    hook_records = [*_records(hook_events_path), *_records(events_path)]
    if not denials:
        denials = [
            _denial(r)
            for r in hook_records
            if r.get("hook") == "pf-guard" and r.get("decision") == "deny"
        ]

    flags: list[dict[str, Any]] = []
    seen: set[str] = set()
    for r in hook_records:
        if r.get("hook") != "pf-judge":
            continue
        if r.get("outcome") not in JUDGE_FLAG_OUTCOMES and r.get("blocked") is not True:
            continue
        use_id = _text(r.get("tool_use_id"), 128)
        if use_id is not None:
            if use_id in seen:
                continue
            seen.add(use_id)
        flags.append(
            {
                "tool": _text(r.get("tool"), NAME_CHARS) or "unknown",
                "probability": _probability(r.get("probability")),
                # A forged injection_blocked record never presents a block as a flag.
                "blocked": r.get("blocked") is True or r.get("outcome") == "injection_blocked",
            }
        )

    return {
        "result_status": _text(result.get("status"), NAME_CHARS),
        "summary": _text(result.get("summary"), SUMMARY_CHARS),
        "exit_code": _int(result.get("exit_code")),
        "timed_out": result.get("timed_out") is True,
        "failure_reason": _text(result.get("failure_reason"), REASON_CHARS),
        "hook_denials": denials[:MAX_LISTED],
        "hook_denials_total": len(denials),
        "judge_flags": flags[:MAX_LISTED],
        "judge_flags_total": len(flags),
        "judge_blocked_total": sum(1 for f in flags if f["blocked"]),
        "convenience_only": True,
    }
