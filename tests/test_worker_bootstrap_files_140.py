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
    ApprovedCommand,
    WorkerAttempt,
    run_folder_path,
)
from pf_hooks_support import HOOKS_SRC

HOST = "https://example.cloud.databricks.com"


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
        f"{HOOKS_DIR}/pf-otel-headers",
        files.GUARD_CONFIG_PATH,
        APPROVED_COMMANDS_PATH,
        CLAUDE_MANAGED_SETTINGS_DROPIN,
        CODEX_REQUIREMENTS_PATH,
        CODEX_RULES_PATH,
        files.CODEX_MANAGED_CONFIG_PATH,
        files.CLAUDE_LAUNCHER_PATH,
        files.TERM_BRIDGE_PATH,
        files.WORKER_TOOLCHAIN_PATH,
        files.INSTALLED_MANIFEST_PATH,
    }


def test_the_worker_test_toolchain_is_exact_hash_pinned_pins(
    installed: dict[str, files.InstalledFile],
) -> None:
    # #250: root installs these with --require-hashes --no-deps, so each line is one exact pin.
    lines = installed[files.WORKER_TOOLCHAIN_PATH].content.decode("ascii").splitlines()
    pin = re.compile(r"^[a-z0-9-]+==[0-9][0-9.]* --hash=sha256:[0-9a-f]{64}$")
    assert lines and all(pin.match(line) for line in lines), lines
    assert any(line.startswith("pytest==") for line in lines)


def test_modes_are_0755_for_scripts_and_0644_otherwise(
    installed: dict[str, files.InstalledFile],
) -> None:
    for path, item in installed.items():
        scripts = {
            f"{HOOKS_DIR}/pf-guard",
            f"{HOOKS_DIR}/pf-judge",
            f"{HOOKS_DIR}/pf-otel-headers",
            files.CLAUDE_LAUNCHER_PATH,
            files.TERM_BRIDGE_PATH,
        }
        expected = 0o755 if path in scripts else 0o644
        assert item.mode == expected, path


def test_hook_scripts_are_the_package_sources_with_an_isolated_shebang(
    installed: dict[str, files.InstalledFile],
) -> None:
    for path, src in (
        (f"{HOOKS_DIR}/pf-guard", HOOKS_SRC / "pf_guard.py"),
        (f"{HOOKS_DIR}/pf-judge", HOOKS_SRC / "pf_judge.py"),
        (f"{HOOKS_DIR}/pf-otel-headers", HOOKS_SRC / "pf_otel_headers.py"),
        # #351: the terminal bridge the app runs over SDK PTY exec, root-owned like the hooks
        (files.TERM_BRIDGE_PATH, HOOKS_SRC.parent / "bin" / "pf_term_bridge.py"),
    ):
        content = installed[path].content
        assert content == src.read_bytes()
        assert content.startswith(b"#!/usr/bin/python3 -I\n")


def test_claude_dropin_locks_managed_hooks_and_sets_otel(
    installed: dict[str, files.InstalledFile],
) -> None:
    dropin = json.loads(installed[CLAUDE_MANAGED_SETTINGS_DROPIN].content)
    assert dropin["allowManagedHooksOnly"] is True  # kept under Omnigent too (#217)
    # The Omnigent MCP server's tools never reach the agent (verified live, #199 gate 13).
    assert dropin["permissions"]["deny"] == ["mcp__omnigent"]
    # #335: a skill's inline `!` shell runs outside the Bash tool, so pf-guard would not see it.
    assert dropin["disableSkillShellExecution"] is True
    pre = dropin["hooks"]["PreToolUse"]
    post = dropin["hooks"]["PostToolUse"]
    assert [h["command"] for m in pre for h in m["hooks"]] == [f"{HOOKS_DIR}/pf-guard"]
    assert [h["command"] for m in post for h in m["hooks"]] == [f"{HOOKS_DIR}/pf-judge"]
    assert all(m["matcher"] == "*" for m in pre + post)
    assert all(h["type"] == "command" for m in pre + post for h in m["hooks"])
    endpoint = dropin["env"]["OTEL_EXPORTER_OTLP_TRACES_ENDPOINT"]
    assert endpoint == f"{HOST}/ai-gateway/otel/v1/traces"
    assert dropin["env"]["OTEL_EXPORTER_OTLP_TRACES_PROTOCOL"] == "http/protobuf"
    assert dropin["env"]["CLAUDE_CODE_ENABLE_TELEMETRY"] == "1"
    assert dropin["otelHeadersHelper"] == f"{HOOKS_DIR}/pf-otel-headers"
    # Managed layers beat ~/.claude/settings.json (live, #140), so the drop-in pins auth + model.
    assert dropin["apiKeyHelper"] == files.TOKEN_HELPER
    assert dropin["env"]["ANTHROPIC_MODEL"] == "system.ai.claude-opus-5-5"
    assert dropin["env"]["ANTHROPIC_BASE_URL"] == f"{HOST}/ai-gateway/anthropic"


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
    # Owner decision 2026-12-19: block at >= 0.9, flag (not block) at 0.8 <= score < 0.9.
    assert cfg["injection_block_threshold"] == 0.9
    assert cfg["injection_flag_threshold"] == 0.8
    assert "injection_threshold" not in cfg
    assert cfg["databricks_cli"][0] == "/usr/local/bin/databricks"
    assert all(c.startswith("/") for c in cfg["databricks_cli"])
    assert "databricks_cli_trust_any_owner" not in cfg
    assert cfg["user_home"] == "/home/sandbox-agent"  # #217: the config pf-guard protects


def test_approved_json_holds_this_attempts_owner_approved_hashes_only() -> None:
    # #191: the hashes come from the approved command texts, re-assessed at bootstrap.
    empty = {f.path: f for f in files.render_fixed_files(_attempt(), _settings(), "w1")}
    assert json.loads(empty[APPROVED_COMMANDS_PATH].content) == {"attempt_id": "a1", "sha256": []}
    approved = ApprovedCommand("Bash", "databricks jobs delete 1")
    with_one = {
        f.path: f
        for f in files.render_fixed_files(
            _attempt(approved_commands=(approved,)), _settings(), "w1"
        )
    }
    assert json.loads(with_one[APPROVED_COMMANDS_PATH].content) == {
        "attempt_id": "a1",
        "sha256": [approved.sha256],
    }
    never = ApprovedCommand("Bash", "databricks apps deploy pf")
    with pytest.raises(ValueError, match="Never approvable"):
        files.render_fixed_files(_attempt(approved_commands=(never,)), _settings(), "w1")


def test_execpolicy_rules_leave_out_any_rule_an_approved_command_matches() -> None:
    # #191 (spec §20 item 3): execpolicy `forbidden` would block an owner-approved command even
    # after pf-guard allowed it. Today's only rule is the never-approvable set (kept always).
    custom = (
        files.PrefixRule((("databricks",), ("jobs",), ("delete",)), "destructive", False),
        *files.CODEX_PREFIX_RULES,
    )
    approved = (ApprovedCommand("Bash", "bash -lc 'databricks jobs delete 7'"),)
    kept = files.execpolicy_rules(approved, custom)
    assert kept == files.CODEX_PREFIX_RULES
    assert files.execpolicy_rules((), custom) == custom
    assert all(rule.mandatory for rule in files.CODEX_PREFIX_RULES)


def test_codex_requirements_use_the_live_verified_schema(
    installed: dict[str, files.InstalledFile],
) -> None:
    req = tomllib.loads(installed[CODEX_REQUIREMENTS_PATH].content.decode())
    assert req["allow_managed_hooks_only"] is True
    assert req["features"]["hooks"] is True  # without the pin a user can disable hooks
    assert req["hooks"]["managed_dir"] == HOOKS_DIR
    for event, command in (("PreToolUse", "pf-guard"), ("PostToolUse", "pf-judge")):
        (entry,) = req["hooks"][event]
        assert entry["matcher"] == ".*"
        assert entry["hooks"] == [
            {"type": "command", "command": f"{HOOKS_DIR}/{command}", "timeout": 90}
        ]
    (rule,) = req["rules"]["prefix_rules"]
    assert rule["decision"] == "forbidden"
    assert rule["pattern"] == [
        {"token": "databricks"},
        {"any_of": ["apps", "secrets", "postgres", "database"]},
    ]
    otel = req["otel"]
    assert otel["headers_helper"] == f"{HOOKS_DIR}/pf-otel-headers"
    assert otel["environment"] == "partyfact-r1"
    assert otel["trace_exporter"] == {
        "otlp-http": {"endpoint": f"{HOST}/ai-gateway/otel/v1/traces", "protocol": "binary"}
    }


def test_codex_rules_forbid_the_self_protection_cli_groups(
    installed: dict[str, files.InstalledFile],
) -> None:
    rules = installed[CODEX_RULES_PATH].content.decode()
    assert (
        'prefix_rule(pattern=["databricks", ["apps", "secrets", "postgres", "database"]], '
        'decision="forbidden"' in rules
    )
    assert "psql" not in rules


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


def test_codex_managed_config_replaces_the_images_ug_provider(
    installed: dict[str, files.InstalledFile],
) -> None:
    cfg = tomllib.loads(installed[files.CODEX_MANAGED_CONFIG_PATH].content.decode())
    assert cfg["model_provider"] == "Databricks"
    assert cfg["model_providers"]["Databricks"]["auth"]["args"] == ["-c", files.TOKEN_HELPER]
    assert b"ug " not in installed[files.CODEX_MANAGED_CONFIG_PATH].content
    # Codex 0.178 refuses a provider without a name (live, #140).
    assert cfg["model_providers"]["Databricks"]["name"] == "Databricks AI Gateway"


def test_installed_manifest_lists_every_other_file_with_its_hash() -> None:
    import hashlib

    rendered = files.render_fixed_files(_attempt(), _settings(), "w1")
    assert rendered[-1].path == files.INSTALLED_MANIFEST_PATH
    lines = rendered[-1].content.decode().splitlines()
    assert lines == [f"{hashlib.sha256(f.content).hexdigest()}  {f.path}" for f in rendered[:-1]]
