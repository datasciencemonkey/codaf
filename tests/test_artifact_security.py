"""TDD security tests for hostile run-folder artifact handling (#42)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from codaf.execution.artifacts import (
    ArtifactSecurityError,
    safe_iter_event_lines,
    safe_read_artifact_bytes,
    safe_read_input_question,
)


def test_run_artifact_blocks_symlinks_traversal_confinement_escape_and_oversized_files(
    tmp_path: Path,
) -> None:
    runs_root = tmp_path / "runs"
    run_dir = runs_root / "run-1"
    run_dir.mkdir(parents=True)
    secret_file = tmp_path / "secret.txt"
    secret_file.write_text('{"question":"SECRET_LEAK"}', encoding="utf-8")

    # 1. Symlink events.jsonl -> secret.txt MUST be rejected (O_NOFOLLOW)
    (run_dir / "events.jsonl").symlink_to(secret_file)
    with pytest.raises(ArtifactSecurityError):
        list(safe_iter_event_lines(run_dir, allowed_root=runs_root))

    # 2. Symlink input_request.json -> secret.txt returns None (never reads target!)
    (run_dir / "input_request.json").symlink_to(secret_file)
    assert safe_read_input_question(run_dir, allowed_root=runs_root) is None

    # 3. Filename traversal rejected
    with pytest.raises(ArtifactSecurityError):
        safe_read_artifact_bytes(run_dir, "../secret.txt", max_bytes=1024, allowed_root=runs_root)

    # 4. Run folder outside allowed_root rejected
    outside = tmp_path / "other"
    outside.mkdir()
    (outside / "events.jsonl").write_text('{"ok":true}\n', encoding="utf-8")
    with pytest.raises(ArtifactSecurityError, match="escapes"):
        list(safe_iter_event_lines(outside, allowed_root=runs_root))

    # 5. Oversized input_request.json (>64 KiB) rejected
    (run_dir / "input_request.json").unlink()
    (run_dir / "input_request.json").write_bytes(b"A" * 70_000)
    assert safe_read_input_question(run_dir, allowed_root=runs_root) is None

    # 6. Plain/malformed lines are safely JSON-re-serialized (zero SSE frame injection)
    (run_dir / "events.jsonl").unlink()
    (run_dir / "events.jsonl").write_text(
        '{"type":"assistant","text":"clean"}\nnot-json-line\n',
        encoding="utf-8",
    )
    items = list(safe_iter_event_lines(run_dir, allowed_root=runs_root))
    assert len(items) == 2
    assert json.loads(items[0][1]) == {"type": "assistant", "text": "clean"}
    assert json.loads(items[1][1]) == {"type": "raw", "text": "not-json-line"}
