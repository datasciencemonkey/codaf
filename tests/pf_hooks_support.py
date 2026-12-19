"""Test helpers (#140): load the stdlib-only hook scripts straight from their source files."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType

HOOKS_SRC = (
    Path(__file__).resolve().parents[1] / "backend" / "codaf" / "execution" / "worker_bootstrap"
    / "hooks"
)


def load_hook(stem: str) -> ModuleType:
    """Import ``hooks/<stem>.py`` as a fresh module (the installed scripts have no package)."""
    if str(HOOKS_SRC) not in sys.path:
        sys.path.insert(0, str(HOOKS_SRC))
    spec = importlib.util.spec_from_file_location(f"_pf_test_{stem}", HOOKS_SRC / f"{stem}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def guard_config(tmp_path: Path, **overrides: object) -> dict[str, object]:
    """A guard.json body like the bootstrap writes, pointing at ``tmp_path`` for logs."""
    run_folder = tmp_path / "run"
    run_folder.mkdir(exist_ok=True)
    cfg: dict[str, object] = {
        "attempt_id": "a1",
        "workspace_host": "https://example.cloud.databricks.com",
        "warehouse_id": "abcdef0123456789",
        "judge_model": "system.ai.claude-haiku-5-5",
        "databricks_cli": "/usr/bin/false",
        "run_folder": str(run_folder),
        "protected_paths": ["/Workspace/Users/owner@example.com/.bundle", "/Workspace/Apps/pf"],
        "lakebase_hosts": ["instance-1234.database.example.com"],
        "untrusted_roots": ["/workspace", "/tmp", "/Workspace", "/Volumes"],
        "repo_roots": ["/workspace/codaf/repo"],
        "continue_on_block": False,
        "injection_threshold": 0.8,
    }
    cfg.update(overrides)
    return cfg


def write_config(tmp_path: Path, cfg: dict[str, object]) -> Path:
    path = tmp_path / "guard.json"
    path.write_text(json.dumps(cfg), encoding="utf-8")
    return path
