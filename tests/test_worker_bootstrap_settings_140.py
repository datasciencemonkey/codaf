"""TDD (#140): install-level worker guard settings are read from env and strictly validated."""

from __future__ import annotations

import pytest

from codaf.execution.worker_bootstrap.settings import (
    DEFAULT_CODEX_MODEL,
    DEFAULT_JUDGE_MODEL,
    WorkerGuardSettings,
)


def test_defaults_pin_the_spec_models() -> None:
    s = WorkerGuardSettings.from_env({})
    assert s.judge_model == DEFAULT_JUDGE_MODEL == "system.ai.claude-haiku-5-5"
    assert s.codex_model == DEFAULT_CODEX_MODEL == "system.ai.gpt-5-6-sol"
    assert s.claude_model == "system.ai.claude-opus-5-5"
    assert s.warehouse_id is None
    assert s.protected_paths == ()


def test_env_overrides_and_owner_bundle_root_is_always_protected() -> None:
    s = WorkerGuardSettings.from_env(
        {
            "CODAF_JUDGE_WAREHOUSE_ID": "abcdef0123456789",
            "CODAF_WORKER_JUDGE_MODEL": "system.ai.claude-haiku-9",
            "CODAF_APP_SOURCE_PATH": "/Workspace/Apps/pf/, /Workspace/Shared/pf-src",
            "PGHOST": "Instance-1.database.example.com",
            "CODAF_LAKEBASE_HOSTS": "instance-1.database.example.com,other.example.com",
        },
        owner_workspace_user="owner@example.com",
    )
    assert s.warehouse_id == "abcdef0123456789"
    assert s.judge_model == "system.ai.claude-haiku-9"
    assert s.protected_paths == (
        "/Workspace/Apps/pf",
        "/Workspace/Shared/pf-src",
        "/Workspace/Users/owner@example.com/.bundle",
    )
    assert s.lakebase_hosts == ("instance-1.database.example.com", "other.example.com")


@pytest.mark.parametrize(
    "env",
    [
        {"CODAF_JUDGE_WAREHOUSE_ID": "abc'; DROP"},
        {"CODAF_WORKER_JUDGE_MODEL": "model\nwith newline"},
        {"CODAF_WORKER_CODEX_MODEL": 'x" injected = "y'},
        {"CODAF_APP_SOURCE_PATH": "/etc/passwd"},
        {"CODAF_APP_SOURCE_PATH": "/Workspace/Apps/../../etc"},
        {"CODAF_APP_SOURCE_PATH": "/Workspace/Apps/\"quoted\""},
        {"PGHOST": "host with space"},
        {"PGHOST": "evil\"host"},
    ],
)
def test_unsafe_values_are_rejected(env: dict[str, str]) -> None:
    with pytest.raises(ValueError):
        WorkerGuardSettings.from_env(env)


def test_unsafe_owner_is_not_turned_into_a_path() -> None:
    s = WorkerGuardSettings.from_env({}, owner_workspace_user="../../etc")
    assert s.protected_paths == ()


def test_workspace_relative_app_source_path_is_normalized_under_workspace() -> None:
    # #145: the DAB wires CODAF_APP_SOURCE_PATH to ${workspace.file_path}; older CLIs render it
    # without the /Workspace prefix (/Users/<u>/.bundle/...). Both forms protect the same tree.
    s = WorkerGuardSettings.from_env(
        {"CODAF_APP_SOURCE_PATH": "/Users/o@example.com/.bundle/codaf/dev/files"}
    )
    assert s.protected_paths == ("/Workspace/Users/o@example.com/.bundle/codaf/dev/files",)
    with pytest.raises(ValueError):
        WorkerGuardSettings.from_env({"CODAF_APP_SOURCE_PATH": "/Users/../etc"})
