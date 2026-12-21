"""TDD tests for Issue #71: bounded report.json, retry failure context & SKILL.md.

The ``get_run`` tool is tested with the main agent's bounded tools
(``test_agentbricks_bounded_257.py``).
"""

from __future__ import annotations

import json
from pathlib import Path

from codaf.db.repos import FactoryConfig
from codaf.execution.artifacts import safe_read_run_report
from codaf.execution.compiler import RunBundleCompiler


def test_run_report_reads_back_and_compiler_injects_bounded_retry_context(
    tmp_path: Path,
) -> None:
    run_dir = tmp_path / "run_folder"
    run_dir.mkdir()
    (run_dir / "report.json").write_text(
        json.dumps({"status": "ok", "commit_count": 1, "changed_files": ["app.py"]}),
        encoding="utf-8",
    )
    report = safe_read_run_report(run_dir, allowed_root=tmp_path)
    assert report is not None
    assert report["status"] == "ok"
    assert report["commit_count"] == 1
    assert "app.py" in report["changed_files"]

    # Compiler injects bounded delimited previous-attempt failure context
    bundle_dir = tmp_path / "bundle"
    RunBundleCompiler().compile(
        dest_dir=bundle_dir,
        run_id="run-attempt-2",
        factory_id="f1",
        factory_config=FactoryConfig(intent="Build app", repo="org/repo"),
        issue_number=7,
        branch="codaf/i7",
        base_sha="0" * 40,
        approved_title="Fix test",
        approved_body="Fix failing pytest",
        preferences_prompt="",
        parent_run_id="run-attempt-1",
        previous_attempt_context={
            "exit_code": 1,
            "summary": "BundleChecker rejected forbidden path .github/ci.yml",
            "report": {"changed_files": [".github/ci.yml"], "huge": "A" * 5000},
        },
    )
    instr = (bundle_dir / "instructions.md").read_text(encoding="utf-8")
    assert "<<<BEGIN_PREVIOUS_ATTEMPT>>>" in instr
    assert "<<<END_PREVIOUS_ATTEMPT>>>" in instr
    assert "run-attempt-1" in instr
    assert "BundleChecker rejected" in instr
    # Strictly bounded — 5000 'A's must be capped!
    assert "A" * 2500 not in instr


def test_skill_md_documents_the_follow_and_triage_playbooks() -> None:
    skill_text = Path("skills/codaf/SKILL.md").read_text(encoding="utf-8")
    assert "--after" in skill_text and "--wait" in skill_text and "--stream" in skill_text
    assert "awaiting_input" in skill_text and "needs_human" in skill_text
