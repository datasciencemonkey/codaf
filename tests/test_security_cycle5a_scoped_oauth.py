"""TDD tests for Issue #35: the OAuth scope audit gate (the scoped token went with in_app, #205)."""

from __future__ import annotations

from pathlib import Path

from scripts.audit_marketplace_build import audit_repo

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_databricks_yml_scopes_trimmed_and_marketplace_audit_blocks_all_apis_and_cli(
    tmp_path: Path,
) -> None:
    # The scope list itself is pinned by the audit (test_marketplace_exclusion.py). Real repo
    # passes the Marketplace audit
    assert audit_repo(REPO_ROOT) == []

    # Synthetic repo with all-apis or databricks-cli in backend/codaf fails audit
    (tmp_path / "databricks.yml").write_text(
        (REPO_ROOT / "databricks.yml").read_text(encoding="utf-8"), encoding="utf-8"
    )
    (tmp_path / "app.yaml").write_text(
        (REPO_ROOT / "app.yaml").read_text(encoding="utf-8"), encoding="utf-8"
    )
    bad = tmp_path / "backend" / "codaf" / "bad.py"
    bad.parent.mkdir(parents=True)
    bad.write_text('SCOPE = "all-apis"\nCLIENT = "databricks-cli"\n', encoding="utf-8")
    errs = audit_repo(tmp_path)
    assert any("all_apis" in e for e in errs)
    assert any("databricks_cli" in e for e in errs)
