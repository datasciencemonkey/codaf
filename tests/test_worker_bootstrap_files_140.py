"""TDD (#140): fixed files the root bootstrap installs, plus the user launch files (§9.0, §7.3)."""

from __future__ import annotations

import json
import re
import tomllib

import pytest

from codaf.execution.worker_bootstrap import files
from codaf.execution.worker_bootstrap.settings import WorkerGuardSettings
from codaf.interfaces.worker import (
    APPROVED_COMMANDS_PATH,
    CLAUDE_MANAGED_SETTINGS_DROPIN,
    CODEX_REQUIREMENTS_PATH,
    CODEX_RULES_PATH,
    HOOKS_DIR,
    AgentHarness,
    WorkerAttempt,
    run_folder_path,
)
from pf_hooks_support import HOOKS_SRC

HOST = "https://example.cloud.databricks.com"
DIGEST = "a" * 64


def _attempt(**overrides: object) -> WorkerAttempt:
    base: dict[str, object] = {
        "run_id": "r1",
        "attempt_id": "a1",
        "sandbox_id": "sbx-1",
        "harness": AgentHarness.CLAUDE,
        "workspace_host": HOST,
        "run_folder": run_folder_path("owner@example.com", "r1"),
    }
    base.update(overrides)
    return WorkerAttempt(**base)  # type: ignore[arg-type]


def _settings() -> WorkerGuardSettings:
    return WorkerGuardSettings.from_env(
        {"CODAF_APP_SOURCE_PATH": "/Workspace/Apps/pf", "PGHOST": "inst.database.example.com"},
        owner_workspace_user="owner@example.com",
    )


@pytest.fixture
def installed() -> dict[str, files.InstalledFile]:
    rendered = files.render_fixed_files(_attempt(), _settings(), warehouse_id="wh0123456789abcd")
    return {f.path: f for f in rendered}


def test_installs_exactly_partyfacts_fixed_files(installed: dict[str, files.InstalledFile]) -> None:
    assert set(installed) == {
        f"{HOOKS_DIR}/pf-guard",
        f"{HOOKS_DIR}/pf-judge",
        f"{HOOKS_DIR}/pf_common.py",
        files.GUARD_CONFIG_PATH,
        APPROVED_COMMANDS_PATH,
        CLAUDE_MANAGED_SETTINGS_DROPIN,
        CODEX_REQUIREMENTS_PATH,
        CODEX_RULES_PATH,
    }


def test_modes_are_0755_for_scripts_and_0644_otherwise(
    installed: dict[str, files.InstalledFile],
) -> None:
    for path, item in installed.items():
        expected = 0o755 if path in {f"{HOOKS_DIR}/pf-guard", f"{HOOKS_DIR}/pf-judge"} else 0o644
        assert item.mode == expected, path


def test_hook_scripts_are_the_package_sources_with_an_isolated_shebang(
    installed: dict[str, files.InstalledFile],
) -> None:
    for name, src in (("pf-guard", "pf_guard.py"), ("pf-judge", "pf_judge.py")):
        content = installed[f"{HOOKS_DIR}/{name}"].content
        assert content == (HOOKS_SRC / src).read_bytes()
        assert content.startswith(b"#!/usr/bin/python3 -I\n")


def test_claude_dropin_locks_managed_hooks_and_sets_otel(
    installed: dict[str, files.InstalledFile],
) -> None:
    dropin = json.loads(installed[CLAUDE_MANAGED_SETTINGS_DROPIN].content)
    assert dropin["allowManagedHooksOnly"] is True
    pre = dropin["hooks"]["PreToolUse"]
    post = dropin["hooks"]["PostToolUse"]
    assert [h["command"] for m in pre for h in m["hooks"]] == [f"{HOOKS_DIR}/pf-guard"]
    assert [h["command"] for m in post for h in m["hooks"]] == [f"{HOOKS_DIR}/pf-judge"]
    assert all(m["matcher"] == "*" for m in pre + post)
    assert all(h["type"] == "command" for m in pre + post for h in m["hooks"])
    assert f"{HOST}/ai-gateway/otel/v1/traces" in json.dumps(dropin["env"])


def test_guard_config_carries_install_settings_not_run_plan_input(
    installed: dict[str, files.InstalledFile],
) -> None:
    cfg = json.loads(installed[files.GUARD_CONFIG_PATH].content)
    assert cfg["attempt_id"] == "a1"
    assert cfg["workspace_host"] == HOST
    assert cfg["warehouse_id"] == "wh0123456789abcd"
    assert cfg["judge_model"] == "system.ai.claude-haiku-5-5"
    assert cfg["run_folder"] == run_folder_path("owner@example.com", "r1")
    assert cfg["protected_paths"] == [
        "/Workspace/Apps/pf",
        "/Workspace/Users/owner@example.com/.bundle",
    ]
    assert cfg["lakebase_hosts"] == ["inst.database.example.com"]
    assert cfg["injection_threshold"] == 0.8
    assert cfg["databricks_cli"].startswith("/")


def test_approved_json_is_empty_in_v1_and_bound_to_the_attempt() -> None:
    empty = {f.path: f for f in files.render_fixed_files(_attempt(), _settings(), "w1")}
    assert json.loads(empty[APPROVED_COMMANDS_PATH].content) == {"attempt_id": "a1", "sha256": []}
    with_hash = {
        f.path: f
        for f in files.render_fixed_files(
            _attempt(approved_command_hashes=frozenset({DIGEST})), _settings(), "w1"
        )
    }
    assert json.loads(with_hash[APPROVED_COMMANDS_PATH].content)["sha256"] == [DIGEST]


def test_codex_requirements_enforce_the_same_two_hooks(
    installed: dict[str, files.InstalledFile],
) -> None:
    req = tomllib.loads(installed[CODEX_REQUIREMENTS_PATH].content.decode())
    text = json.dumps(req)
    assert f"{HOOKS_DIR}/pf-guard" in text
    assert f"{HOOKS_DIR}/pf-judge" in text


def test_codex_rules_forbid_the_self_protection_cli_groups(
    installed: dict[str, files.InstalledFile],
) -> None:
    rules = installed[CODEX_RULES_PATH].content.decode()
    for group in ("apps", "secrets", "postgres", "database"):
        assert re.search(rf'prefix_rule\(pattern=\["databricks", "{group}"\], '
                         r'decision="forbidden"', rules), group


def test_no_rendered_file_contains_marketplace_banned_strings(
    installed: dict[str, files.InstalledFile],
) -> None:
    banned = ("all-" + "apis", "databricks" + "-cli")
    for item in installed.values():
        for word in banned:
            assert word.encode() not in item.content.lower(), item.path


# --- user launch files (written as sandbox-agent, §7.3) ---------------------------------------


def test_claude_user_settings_follow_the_verified_recipe() -> None:
    launch = files.render_launch_files(_attempt(), _settings())
    settings = json.loads(launch.claude_settings)
    assert settings["env"] == {
        "ANTHROPIC_BASE_URL": f"{HOST}/ai-gateway/anthropic",
        "ANTHROPIC_MODEL": "system.ai.claude-opus-5-5",
        "ANTHROPIC_CUSTOM_HEADERS": "x-databricks-use-coding-agent-mode: true",
        "DISABLE_AUTOUPDATER": "1",
    }
    assert settings["apiKeyHelper"] == files.TOKEN_HELPER
    assert files.TOKEN_HELPER == (
        "databricks auth describe --profile DEFAULT --sensitive --output json "
        "| jq -r .details.configuration.token.value"
    )


def test_codex_config_follows_the_verified_recipe() -> None:
    launch = files.render_launch_files(_attempt(harness=AgentHarness.CODEX), _settings())
    cfg = tomllib.loads(launch.codex_config.decode())
    assert cfg["model"] == "system.ai.gpt-5-6-sol"
    assert cfg["model_provider"] == "Databricks"
    provider = cfg["model_providers"]["Databricks"]
    assert provider["base_url"] == f"{HOST}/ai-gateway/codex/v1"
    assert provider["wire_api"] == "responses"
    assert provider["auth"] == {
        "command": "sh",
        "args": ["-c", files.TOKEN_HELPER],
        "timeout_ms": 5000,
        "refresh_interval_ms": 1800000,
    }
    assert files.CODEX_HOME_RELATIVE == ".pfx"


def test_hook_timeouts_exceed_each_hooks_worst_case() -> None:
    from pf_hooks_support import load_hook

    common, guard, judge = load_hook("pf_common"), load_hook("pf_guard"), load_hook("pf_judge")
    guard_worst = common.TOKEN_TIMEOUT_SECONDS + guard.JUDGE_HTTP_TIMEOUT_SECONDS
    judge_worst = common.TOKEN_TIMEOUT_SECONDS + judge.STATEMENT_HTTP_TIMEOUT_SECONDS
    assert files.GUARD_HOOK_TIMEOUT_SECONDS >= guard_worst + 20
    assert files.JUDGE_HOOK_TIMEOUT_SECONDS >= judge_worst + 20
