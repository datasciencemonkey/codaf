"""The fixed files PartyFact installs into a worker Sandbox (spec §9.0 steps 1-5, §7.3).

``render_fixed_files`` returns everything the **root** bootstrap writes. Each file's content is
fixed by PartyFact: the hook scripts are this package's sources byte for byte, and the configs
are templates filled only with validated install settings and attempt identifiers. Nothing from
the run plan, the repo or an agent is ever installed or executed as root.

``render_launch_files`` returns the two **user** files (written later as ``sandbox-agent``): the
Claude ``~/.claude/settings.json`` and the Codex ``$CODEX_HOME/config.toml`` from the AGENTS.md
§6 launch recipes.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from importlib import resources

from codaf.execution.worker_bootstrap.settings import WorkerGuardSettings, validate_warehouse_id
from codaf.interfaces.worker import (
    APPROVED_COMMANDS_PATH,
    CLAUDE_MANAGED_SETTINGS_DROPIN,
    CODEX_REQUIREMENTS_PATH,
    CODEX_RULES_PATH,
    HOOKS_DIR,
    PARTYFACT_ROOT,
    WorkerAttempt,
)

GUARD_CONFIG_PATH = f"{PARTYFACT_ROOT}/guard.json"
PF_GUARD_PATH = f"{HOOKS_DIR}/pf-guard"
PF_JUDGE_PATH = f"{HOOKS_DIR}/pf-judge"
PF_COMMON_PATH = f"{HOOKS_DIR}/pf_common.py"

# The image's CLI (AGENTS.md §6). Hooks call it by absolute path, never through PATH.
SANDBOX_DATABRICKS_CLI = "/usr/local/bin/databricks"
# A command that prints the token (not a token).
TOKEN_HELPER = (
    "databricks auth describe --profile DEFAULT --sensitive --output json "  # noqa: S105
    "| jq -r .details.configuration.token.value"
)
CODEX_HOME_RELATIVE = ".pfx"  # $HOME/.pfx: never under /tmp (AGENTS.md §6)

INJECTION_THRESHOLD = 0.8
# Above each hook's worst case (token helper + its HTTP call): a hook that times out is a
# non-blocking error, which would let the tool call through.
GUARD_HOOK_TIMEOUT_SECONDS = 90
JUDGE_HOOK_TIMEOUT_SECONDS = 90
CONTINUE_ON_BLOCK = False

# Paths whose content counts as downloaded or agent-controlled for the injection judge.
UNTRUSTED_ROOTS = (
    "/workspace",
    "/tmp",  # noqa: S108 - paths inside the Sandbox, classified, never written
    "/var/tmp",  # noqa: S108
    "/dev/shm",  # noqa: S108
    "/home",
    "/Workspace",
    "/Volumes",
)
REPO_ROOTS = ("/workspace/codaf/repo",)

SELF_PROTECTED_CLI_GROUPS = ("apps", "secrets", "postgres", "database")


@dataclass(frozen=True, slots=True)
class InstalledFile:
    path: str
    content: bytes
    mode: int


@dataclass(frozen=True, slots=True)
class LaunchFiles:
    claude_settings: bytes
    codex_config: bytes


def _hook_source(name: str) -> bytes:
    return resources.files("codaf.execution.worker_bootstrap").joinpath("hooks", name).read_bytes()


def _json(obj: object) -> bytes:
    return (json.dumps(obj, indent=2, sort_keys=True) + "\n").encode("utf-8")


def _toml_str(value: str) -> str:
    """A TOML basic string. ``json.dumps`` escapes are valid TOML for these ASCII values."""
    return json.dumps(value)


def _otel_env(host: str) -> dict[str, str]:
    return {
        "CLAUDE_CODE_ENABLE_TELEMETRY": "1",
        "CLAUDE_CODE_ENHANCED_TELEMETRY_BETA": "1",
        "OTEL_TRACES_EXPORTER": "otlp",
        "OTEL_EXPORTER_OTLP_TRACES_PROTOCOL": "http/protobuf",
        "OTEL_EXPORTER_OTLP_TRACES_ENDPOINT": f"{host}/ai-gateway/otel/v1/traces",
    }


def claude_dropin(attempt: WorkerAttempt) -> dict[str, object]:
    def hook(command: str, timeout: int) -> list[dict[str, object]]:
        entry: dict[str, object] = {"type": "command", "command": command, "timeout": timeout}
        return [{"matcher": "*", "hooks": [entry]}]

    return {
        "allowManagedHooksOnly": True,
        "env": _otel_env(attempt.workspace_host),
        "hooks": {
            "PreToolUse": hook(PF_GUARD_PATH, GUARD_HOOK_TIMEOUT_SECONDS),
            "PostToolUse": hook(PF_JUDGE_PATH, JUDGE_HOOK_TIMEOUT_SECONDS),
        },
    }


def codex_requirements() -> str:
    lines = ["# PartyFact worker enforcement (spec §9.3). Root-owned; generated, do not edit.", ""]
    for event, command, timeout in (
        ("PreToolUse", PF_GUARD_PATH, GUARD_HOOK_TIMEOUT_SECONDS),
        ("PostToolUse", PF_JUDGE_PATH, JUDGE_HOOK_TIMEOUT_SECONDS),
    ):
        lines += [
            f"[[hooks.{event}]]",
            'matcher = "*"',
            f"[[hooks.{event}.hooks]]",
            'type = "command"',
            f"command = {_toml_str(command)}",
            f"timeout = {timeout}",
            "",
        ]
    return "\n".join(lines)


def codex_rules() -> str:
    lines = ["# PartyFact execpolicy (spec §9.3): the self-protection CLI groups are forbidden."]
    for group in SELF_PROTECTED_CLI_GROUPS:
        lines.append(
            f'prefix_rule(pattern=["databricks", "{group}"], decision="forbidden", '
            f'justification="PartyFact self-protection: databricks {group} is never allowed")'
        )
    for program in ("psql", "pg_dump", "pg_restore"):
        lines.append(
            f'prefix_rule(pattern=["{program}"], decision="forbidden", '
            'justification="PartyFact self-protection: no Postgres clients")'
        )
    return "\n".join(lines) + "\n"


def guard_config(
    attempt: WorkerAttempt, settings: WorkerGuardSettings, warehouse_id: str
) -> dict[str, object]:
    return {
        "attempt_id": attempt.attempt_id,
        "workspace_host": attempt.workspace_host,
        "warehouse_id": validate_warehouse_id(warehouse_id),
        "judge_model": settings.judge_model,
        "databricks_cli": SANDBOX_DATABRICKS_CLI,
        "run_folder": attempt.run_folder,
        "protected_paths": list(settings.protected_paths),
        "lakebase_hosts": list(settings.lakebase_hosts),
        "untrusted_roots": list(UNTRUSTED_ROOTS),
        "repo_roots": list(REPO_ROOTS),
        "continue_on_block": CONTINUE_ON_BLOCK,
        "injection_threshold": INJECTION_THRESHOLD,
    }


def render_fixed_files(
    attempt: WorkerAttempt, settings: WorkerGuardSettings, warehouse_id: str
) -> tuple[InstalledFile, ...]:
    """Every root-owned file for this attempt, in install order."""
    approved = {"attempt_id": attempt.attempt_id, "sha256": sorted(attempt.approved_command_hashes)}
    return (
        InstalledFile(PF_COMMON_PATH, _hook_source("pf_common.py"), 0o644),
        InstalledFile(PF_GUARD_PATH, _hook_source("pf_guard.py"), 0o755),
        InstalledFile(PF_JUDGE_PATH, _hook_source("pf_judge.py"), 0o755),
        InstalledFile(
            GUARD_CONFIG_PATH, _json(guard_config(attempt, settings, warehouse_id)), 0o644
        ),
        InstalledFile(APPROVED_COMMANDS_PATH, _json(approved), 0o644),
        InstalledFile(CLAUDE_MANAGED_SETTINGS_DROPIN, _json(claude_dropin(attempt)), 0o644),
        InstalledFile(CODEX_REQUIREMENTS_PATH, codex_requirements().encode("utf-8"), 0o644),
        InstalledFile(CODEX_RULES_PATH, codex_rules().encode("utf-8"), 0o644),
    )


def render_launch_files(attempt: WorkerAttempt, settings: WorkerGuardSettings) -> LaunchFiles:
    host = attempt.workspace_host
    claude = {
        "env": {
            "ANTHROPIC_BASE_URL": f"{host}/ai-gateway/anthropic",
            "ANTHROPIC_MODEL": settings.claude_model,
            "ANTHROPIC_CUSTOM_HEADERS": "x-databricks-use-coding-agent-mode: true",
            "DISABLE_AUTOUPDATER": "1",
        },
        "apiKeyHelper": TOKEN_HELPER,
    }
    codex = "\n".join(
        [
            f"model = {_toml_str(settings.codex_model)}",
            'model_provider = "Databricks"',
            "",
            "[model_providers.Databricks]",
            f"base_url = {_toml_str(host + '/ai-gateway/codex/v1')}",
            'wire_api = "responses"',
            "",
            "[model_providers.Databricks.auth]",
            'command = "sh"',
            f"args = [\"-c\", {_toml_str(TOKEN_HELPER)}]",
            "timeout_ms = 5000",
            "refresh_interval_ms = 1800000",
            "",
        ]
    )
    return LaunchFiles(_json(claude), codex.encode("utf-8"))
