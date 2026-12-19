"""Hostile run-folder artifact reader: O_NOFOLLOW, regular-file fstat, size caps & JSON SSE."""

from __future__ import annotations

import json
import os
import stat
from collections.abc import Iterator
from pathlib import Path

MAX_INPUT_REQUEST_BYTES = 65_536  # 64 KiB
MAX_REPORT_JSON_BYTES = 16_384  # 16 KiB bounded untrusted report.json (#71)
MAX_EVENT_LINE_BYTES = 65_536  # 64 KiB
MAX_EVENTS_TOTAL_BYTES = 2_097_152  # 2 MiB


class ArtifactSecurityError(PermissionError):
    """Raised when an untrusted run-folder artifact violates symlink, confinement, or size rules."""


def _validate_filename(filename: str) -> str:
    clean = filename.strip()
    if not clean or "/" in clean or "\\" in clean or clean in {".", ".."}:
        raise ArtifactSecurityError(f"Unsafe artifact filename: {filename!r}")
    return clean


def _check_confinement(run_folder: Path, allowed_root: Path | None) -> Path:
    resolved = run_folder.resolve()
    if allowed_root is not None:
        root_resolved = allowed_root.resolve()
        if not resolved.is_relative_to(root_resolved):
            raise ArtifactSecurityError(
                f"Run folder {resolved} escapes allowed root {root_resolved}"
            )
    return resolved


def safe_read_artifact_bytes(
    run_folder: Path,
    filename: str,
    *,
    max_bytes: int,
    allowed_root: Path | None = None,
) -> bytes | None:
    """Read an untrusted run artifact strictly without following symlinks and under max_bytes."""
    name = _validate_filename(filename)
    folder = _check_confinement(run_folder, allowed_root)
    target = folder / name

    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
    try:
        fd = os.open(str(target), flags)
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise ArtifactSecurityError(f"Refused to open artifact {name!r}: {exc}") from exc

    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise ArtifactSecurityError(f"Artifact {name!r} is not a regular file")
        if st.st_size > max_bytes:
            raise ArtifactSecurityError(
                f"Artifact {name!r} size ({st.st_size}) exceeds cap ({max_bytes} bytes)"
            )
        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = os.read(fd, min(65_536, max_bytes - total + 1))
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                raise ArtifactSecurityError(
                    f"Artifact {name!r} stream exceeded cap ({max_bytes} bytes)"
                )
            chunks.append(chunk)
        return b"".join(chunks)
    finally:
        os.close(fd)


def safe_read_input_question(
    run_folder: Path,
    *,
    allowed_root: Path | None = None,
) -> str | None:
    """Safely read plain-text question from untrusted input_request.json (<= 64 KiB, no symlink)."""
    try:
        raw = safe_read_artifact_bytes(
            run_folder,
            "input_request.json",
            max_bytes=MAX_INPUT_REQUEST_BYTES,
            allowed_root=allowed_root,
        )
    except ArtifactSecurityError:
        return None
    if raw is None:
        return None
    try:
        data = json.loads(raw.decode("utf-8", errors="replace"))
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict):
        return None
    q = data.get("question")
    return str(q) if q else None


def safe_read_run_report(
    run_folder: Path,
    *,
    allowed_root: Path | None = None,
) -> dict[str, object] | None:
    """Safely read bounded untrusted report.json (<= 16 KiB, O_NOFOLLOW, regular file) (#71)."""
    try:
        raw = safe_read_artifact_bytes(
            run_folder,
            "report.json",
            max_bytes=MAX_REPORT_JSON_BYTES,
            allowed_root=allowed_root,
        )
    except ArtifactSecurityError:
        return None
    if raw is None:
        return None
    try:
        data = json.loads(raw.decode("utf-8", errors="replace"))
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


def safe_iter_event_lines(
    run_folder: Path,
    *,
    start_after: int = 0,
    allowed_root: Path | None = None,
    max_line_bytes: int = MAX_EVENT_LINE_BYTES,
    max_total_bytes: int = MAX_EVENTS_TOTAL_BYTES,
) -> Iterator[tuple[int, str]]:
    """Yield `(seq, safe_json)` from events.jsonl without following symlinks or SSE injection."""
    raw = safe_read_artifact_bytes(
        run_folder,
        "events.jsonl",
        max_bytes=max_total_bytes,
        allowed_root=allowed_root,
    )
    if raw is None:
        return

    # Split strictly on LF (\n) so U+2028/U+2029 inside UTF-8 JSON never splits SSE frames (#60)
    raw_lines = raw.split(b"\n")
    if raw_lines and raw_lines[-1] == b"":
        raw_lines = raw_lines[:-1]

    for seq, raw_line in enumerate(raw_lines, start=1):
        raw_line = raw_line.rstrip(b"\r")
        if seq <= start_after:
            continue
        if len(raw_line) > max_line_bytes:
            truncated = raw_line[:max_line_bytes].decode("utf-8", errors="replace")
            yield seq, json.dumps({"type": "truncated_event", "text": truncated})
            continue
        decoded = raw_line.decode("utf-8", errors="replace")
        try:
            parsed = json.loads(decoded)
            if isinstance(parsed, dict):
                yield seq, json.dumps(parsed, separators=(",", ":"), ensure_ascii=True)
            else:
                yield (
                    seq,
                    json.dumps(
                        {"type": "event", "value": parsed},
                        separators=(",", ":"),
                        ensure_ascii=True,
                    ),
                )
        except json.JSONDecodeError:
            yield (
                seq,
                json.dumps(
                    {"type": "raw", "text": decoded},
                    separators=(",", ":"),
                    ensure_ascii=True,
                ),
            )
