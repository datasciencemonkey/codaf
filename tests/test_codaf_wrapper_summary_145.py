"""TDD (#145): the wrapper puts the agent's final message into result.json as ``summary``."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from codaf.execution import codaf_wrapper


def _manifest(tmp_path: Path, script: str) -> Path:
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    agent = tmp_path / "agent.py"
    agent.write_text(script)
    manifest = {
        "base_sha": "0" * 40,
        "branch": "b",
        "harness": "claude",
        "harness_argv": [sys.executable, str(agent)],
    }
    (bundle / "manifest.json").write_text(json.dumps(manifest))
    (bundle / "instructions.md").write_text("do it")
    return bundle / "manifest.json"


def _run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, lines: list[object]) -> dict:
    monkeypatch.setenv(codaf_wrapper.ALLOW_UNHARDENED_ENV, "1")
    monkeypatch.setenv("CODAF_RUN_FOLDER", str(tmp_path / "run"))
    body = "".join(
        f"print({json.dumps(line if isinstance(line, str) else json.dumps(line))})\n"
        for line in lines
    )
    codaf_wrapper.run_manifest(
        _manifest(tmp_path, body + "raise SystemExit(1)\n"), work_dir=tmp_path / "repo"
    )
    return json.loads((tmp_path / "run" / "result.json").read_text())


def test_claude_stream_json_result_becomes_the_summary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    result = _run(
        tmp_path,
        monkeypatch,
        [
            {"type": "assistant", "message": {"content": [{"type": "text", "text": "Working"}]}},
            {"type": "result", "subtype": "success", "result": "Bumped VALUE and added a test."},
        ],
    )
    assert result["status"] == "failed"
    assert result["summary"] == "Bumped VALUE and added a test."


def test_codex_agent_message_becomes_the_summary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    result = _run(
        tmp_path,
        monkeypatch,
        [
            {"type": "item.completed", "item": {"type": "agent_message", "text": "First"}},
            {"type": "item.completed", "item": {"type": "command_execution", "command": "ls"}},
            {"type": "item.completed", "item": {"type": "agent_message", "text": "Done: 2 files"}},
            {"type": "turn.completed", "usage": {}},
        ],
    )
    assert result["summary"] == "Done: 2 files"


def test_summary_is_capped_and_absent_without_an_agent_message(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert "summary" not in _run(tmp_path, monkeypatch, ["plain text", {"type": "system"}])
    other = tmp_path / "second"
    other.mkdir()
    long = _run(other, monkeypatch, [{"type": "result", "result": "x" * 9000}])
    assert len(long["summary"]) == codaf_wrapper.SUMMARY_MAX_CHARS
