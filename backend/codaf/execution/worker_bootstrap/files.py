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

import hashlib
import json
import shlex
from collections.abc import Iterable
from dataclasses import dataclass
from importlib import resources

from codaf.execution import approvals
from codaf.execution.worker_bootstrap.settings import WorkerGuardSettings, validate_warehouse_id
from codaf.interfaces.worker import (
    AGENT_BINARIES,
    APPROVED_COMMANDS_PATH,
    BOOTSTRAP_SENTINEL_PATH,
    CLAUDE_LAUNCHER_PATH,
    CLAUDE_MANAGED_SETTINGS_DROPIN,
    CODEX_REQUIREMENTS_PATH,
    CODEX_RULES_PATH,
    HOOKS_DIR,
    PARTYFACT_BIN_DIR,
    PARTYFACT_ROOT,
    WORKER_USER,
    AgentHarness,
    ApprovedCommand,
    WorkerAttempt,
)

GUARD_CONFIG_PATH = f"{PARTYFACT_ROOT}/guard.json"
PF_GUARD_PATH = f"{HOOKS_DIR}/pf-guard"
PF_JUDGE_PATH = f"{HOOKS_DIR}/pf-judge"
PF_COMMON_PATH = f"{HOOKS_DIR}/pf_common.py"
PF_OTEL_HEADERS_PATH = f"{HOOKS_DIR}/pf-otel-headers"
# The image ships a ucode-written managed config whose provider auth runs `ug`, and it wins over
# the user's $CODEX_HOME/config.toml (verified live, #140). PartyFact replaces it.
CODEX_MANAGED_CONFIG_PATH = "/etc/codex/managed_config.toml"
# sha256sum-format list of every other installed file. The wrapper checks it right before it
# launches the agent, so a late write by the image's own setup (ucode) fails closed.
INSTALLED_MANIFEST_PATH = f"{PARTYFACT_ROOT}/installed.sha256"

# The image's CLI (AGENTS.md §6). Hooks call it by absolute path, never through PATH, and only
# if it resolves to a root-owned file nobody else can write (pf_common.resolve_cli).
SANDBOX_DATABRICKS_CLI = "/usr/local/bin/databricks"
SANDBOX_DATABRICKS_CLI_CANDIDATES = (SANDBOX_DATABRICKS_CLI, "/usr/bin/databricks")
# A command that prints the token (not a token).
TOKEN_HELPER = (
    "databricks auth describe --profile DEFAULT --sensitive --output json "  # noqa: S105
    "| jq -r .details.configuration.token.value"
)
CODEX_HOME_RELATIVE = ".pfx"  # $HOME/.pfx: never under /tmp (AGENTS.md §6)

# Owner decision 2026-12-19: block at >= 0.9; flag (warn, do not block) at 0.8 <= score < 0.9.
INJECTION_BLOCK_THRESHOLD = 0.9
INJECTION_FLAG_THRESHOLD = 0.8
# Above each hook's worst case (token helper + its HTTP call): a hook that times out is a
# non-blocking error, which would let the tool call through.
GUARD_HOOK_TIMEOUT_SECONDS = 90
JUDGE_HOOK_TIMEOUT_SECONDS = 90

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
# The dispatcher's per-run work dirs (#139: /home/sandbox-agent/.partyfact/<run>/repo; the older
# SandboxTarget used /workspace/codaf/repo). pf-judge also counts the hook's cwd and the
# wrapper's PF_REPO_DIR as repo content.
REPO_ROOTS = ("/home/sandbox-agent/.partyfact", "/workspace/codaf/repo")

SELF_PROTECTED_CLI_GROUPS = ("apps", "secrets", "postgres", "database")

# #217: the Omnigent host runs claude through this root-owned launcher (CLAUDE_LAUNCHER_PATH).
# PartyFact's wrapper is no longer between the host and the agent, so the launcher repeats its
# gate (``codaf_wrapper.hardening_present``): a root-owned sentinel, and every file in the
# install manifest (the launcher included) still a root-owned regular file that nobody else can
# write, with its sha256. Otherwise it exits 3 and claude never starts. It refuses a loader
# override, clears the variables that change how bash or node start, and runs claude on a
# root-only PATH: Omnigent's terminal puts an agent-writable dir first (live, #199), and
# apiKeyHelper's `databricks … | jq` resolves through PATH.
CLAUDE_RAW_BINARY = AGENT_BINARIES[AgentHarness.CLAUDE]
CLAUDE_LAUNCHER_PATH_ENV = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
CLAUDE_LAUNCHER_SCRIPT = f"""#!/bin/sh
# PartyFact claude launcher (#217). Root-owned; generated, do not edit.
# A preload has already run inside this shell, so refuse rather than unset it.
if [ -n "${{LD_PRELOAD:-}}${{LD_AUDIT:-}}${{LD_LIBRARY_PATH:-}}" ]; then
  echo "PartyFact: a dynamic-loader override is set; claude was not started" >&2
  exit 3
fi
PATH={CLAUDE_LAUNCHER_PATH_ENV}
export PATH
unset BASH_ENV ENV NODE_OPTIONS CLAUDE_CONFIG_DIR
manifest={INSTALLED_MANIFEST_PATH}
locked() {{
  case "$(/usr/bin/stat -c '%u:%F:%A' "$1" 2>/dev/null)" in
    "0:regular file:"?????w*|"0:regular file:"????????w*) return 1 ;;
    "0:regular file:"*) return 0 ;;
    *) return 1 ;;
  esac
}}
intact() {{
  locked {BOOTSTRAP_SENTINEL_PATH} && locked "$manifest" && [ -s "$manifest" ] || return 1
  while read -r _sum path; do
    locked "$path" || return 1
  done < "$manifest"
  /usr/bin/sha256sum --check --status --strict "$manifest" 2>/dev/null
}}
if ! intact; then
  echo "PartyFact: the worker hardening is missing or changed; claude was not started" >&2
  exit 3
fi
exec {CLAUDE_RAW_BINARY} "$@"
""".encode("ascii")
# The worker's home (spec §7.3): the config pf-guard keeps the agent from writing (#217).
WORKER_HOME = f"/home/{WORKER_USER}"

# #351: the direct terminal's bridge (``bin/pf_term_bridge.py``), which the app runs over SDK
# PTY exec when Omnigent is out of reach. Root-owned and in the manifest like every other file;
# the app checks its sha256 before it starts it (``codaf.terminal.sandbox_bridge``). A new
# bridge changes the manifest, so a reusable Sandbox hardened before it reads as drifted.
TERM_BRIDGE_PATH = f"{PARTYFACT_BIN_DIR}/pf-term-bridge"


def term_bridge_source() -> bytes:
    """The bridge's bytes, exactly as the bootstrap installs them."""
    return resources.files("codaf.execution.worker_bootstrap").joinpath(
        "bin", "pf_term_bridge.py"
    ).read_bytes()

# #250: the image has no pytest (and no pip). The root bootstrap installs these exact wheels
# into the system Python with the image's own root-owned uv (``--require-hashes --no-deps
# --only-binary :all:``: no resolver, no sdist build, so no package code runs as root) before
# it drops privilege, so ``pytest`` and ``python3 -m pytest`` work and the agent cannot change
# them. Best effort: a failed download leaves the run without pytest, as before. pytest 9.2
# needs packaging and pygments too (colorama, exceptiongroup and tomli are not for Linux 3.12).
WORKER_TOOLCHAIN_PATH = f"{PARTYFACT_ROOT}/toolchain.txt"
WORKER_TOOLCHAIN: tuple[tuple[str, str, str], ...] = (
    ("pytest", "9.2.0", "07acdcf88ec174f907dc01af70bf52d49b014bbab03faeeade31c96b18c2e588"),
    ("pluggy", "1.7.0", "7dd7b0d8832ba3cb632c306926ded123429211b83641b35dc5c41ad2d34f9bec"),
    ("iniconfig", "2.3.1", "9121e2c1fdb355232495be3194c8dfe87ccc2d5dee45947b78e68f499790d7a7"),
    ("packaging", "26.4", "81383611a09c1bc0b08b76e0fd5829d7c6824c65b27a6aee339da133f4233ea2"),
    ("pygments", "2.21.0", "2363c69b61c4a97c838da3b130dcd6468f4848992b21a82f2a63ec34377137d9"),
)


def toolchain_requirements() -> bytes:
    return "".join(
        f"{name}=={version} --hash=sha256:{sha}\n" for name, version, sha in WORKER_TOOLCHAIN
    ).encode("ascii")


@dataclass(frozen=True, slots=True)
class PrefixRule:
    """One execpolicy ``forbidden`` prefix rule: each position lists the tokens it accepts.

    ``mandatory`` rules forbid only never-approvable commands and are always kept; any other
    rule is left out of an attempt in which an approved command matches it (spec §20 item 3).
    """

    pattern: tuple[tuple[str, ...], ...]
    justification: str
    mandatory: bool


CODEX_PREFIX_RULES: tuple[PrefixRule, ...] = (
    PrefixRule(
        (("databricks",), SELF_PROTECTED_CLI_GROUPS),
        "PartyFact self-protection: databricks apps/secrets/postgres/database",
        True,
    ),
)


def _words(command: str) -> list[str]:
    """Every word of ``command``, with quoted words (``bash -lc '...'``) split again, so a rule
    is matched wherever its tokens appear. Over-matching only leaves out more rules."""
    try:
        words = shlex.split(command)
    except ValueError:
        words = command.split()
    out: list[str] = []
    for word in words:
        out.append(word)
        if len(word.split()) > 1 and word != command:
            out.extend(_words(word))
    return out


def _matches(rule: PrefixRule, command: str) -> bool:
    words = _words(command)
    size = len(rule.pattern)
    return any(
        all(words[i + k] in rule.pattern[k] for k in range(size))
        for i in range(len(words) - size + 1)
    )


def execpolicy_rules(
    approved: Iterable[ApprovedCommand], rules: tuple[PrefixRule, ...] = CODEX_PREFIX_RULES
) -> tuple[PrefixRule, ...]:
    """This attempt's execpolicy rules: every rule an approved command matches is left out,
    except a mandatory one (an approved command matching it means something upstream is wrong,
    so the bootstrap refuses)."""
    commands = [c.command for c in approved]
    kept: list[PrefixRule] = []
    for rule in rules:
        hit = any(_matches(rule, c) for c in commands)
        if hit and rule.mandatory:
            raise ValueError("an approved command matches a never approvable execpolicy rule")
        if not hit:
            kept.append(rule)
    return tuple(kept)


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


def otel_endpoint(host: str) -> str:
    return f"{host}/ai-gateway/otel/v1/traces"


def _otel_env(host: str) -> dict[str, str]:
    """The image's managed OTel env (read live, #140), repeated so tracing never depends on it."""
    return {
        "CLAUDE_CODE_ENABLE_TELEMETRY": "1",
        "CLAUDE_CODE_ENHANCED_TELEMETRY_BETA": "1",
        "CLAUDE_CODE_OTEL_HEADERS_HELPER_DEBOUNCE_MS": "900000",
        "CLAUDE_CODE_PROPAGATE_TRACEPARENT": "1",
        "OTEL_TRACES_EXPORTER": "otlp",
        "OTEL_EXPORTER_OTLP_TRACES_PROTOCOL": "http/protobuf",
        "OTEL_EXPORTER_OTLP_TRACES_ENDPOINT": otel_endpoint(host),
    }


def _claude_gateway_env(attempt: WorkerAttempt, settings: WorkerGuardSettings) -> dict[str, str]:
    return {
        "ANTHROPIC_BASE_URL": f"{attempt.workspace_host}/ai-gateway/anthropic",
        "ANTHROPIC_MODEL": settings.claude_model,
        "ANTHROPIC_CUSTOM_HEADERS": "x-databricks-use-coding-agent-mode: true",
        "DISABLE_AUTOUPDATER": "1",
    }


def claude_dropin(attempt: WorkerAttempt, settings: WorkerGuardSettings) -> dict[str, object]:
    """The managed drop-in. It also carries the §7.3 gateway env and ``apiKeyHelper``: the image's
    managed ``managed-settings.json`` (ucode, ``ug auth-token``) overrides the user's
    ``~/.claude/settings.json`` (verified live, #140), so only a managed layer can pin them."""
    def hook(command: str, timeout: int) -> list[dict[str, object]]:
        entry: dict[str, object] = {"type": "command", "command": command, "timeout": timeout}
        return [{"matcher": "*", "hooks": [entry]}]

    return {
        # Kept under Omnigent too (owner decision 2026-12-21, #217): without it an agent-planted
        # hook could rewrite a call pf-guard approved (live, #199). #218 tracks the chat it costs.
        "allowManagedHooksOnly": True,
        # #217: the Omnigent MCP server's tools never reach the agent (live, #199 gate 13).
        "permissions": {"deny": ["mcp__omnigent"]},
        # #335: a skill's inline `!` shell runs outside the Bash tool, so pf-guard never sees
        # it (pf-guard lets the Skill tool through). No vendored skill uses it.
        "disableSkillShellExecution": True,
        "apiKeyHelper": TOKEN_HELPER,
        "env": {**_claude_gateway_env(attempt, settings), **_otel_env(attempt.workspace_host)},
        "otelHeadersHelper": PF_OTEL_HEADERS_PATH,
        "hooks": {
            "PreToolUse": hook(PF_GUARD_PATH, GUARD_HOOK_TIMEOUT_SECONDS),
            "PostToolUse": hook(PF_JUDGE_PATH, JUDGE_HOOK_TIMEOUT_SECONDS),
        },
    }


def codex_requirements(attempt: WorkerAttempt) -> str:
    """``/etc/codex/requirements.toml`` in the schema verified live on Codex 0.178 (#140).

    ``[features] hooks = true`` is REQUIRED: without the pin a user ``[features] hooks = false``
    or ``--disable hooks`` switches the managed hooks off. ``[otel]`` here overrides any user
    ``[otel]`` (including ``trace_exporter = "none"``). The inline ``[rules]`` repeat
    ``/etc/codex/rules/partyfact.rules``; the stricter decision always wins.
    """
    lines = [
        "# PartyFact worker enforcement (spec §9.3). Root-owned; generated, do not edit.",
        "allow_managed_hooks_only = true",
        "",
        "[hooks]",
        f"managed_dir = {_toml_str(HOOKS_DIR)}",
        "",
    ]
    for event, command, timeout in (
        ("PreToolUse", PF_GUARD_PATH, GUARD_HOOK_TIMEOUT_SECONDS),
        ("PostToolUse", PF_JUDGE_PATH, JUDGE_HOOK_TIMEOUT_SECONDS),
    ):
        lines += [
            f"[[hooks.{event}]]",
            'matcher = ".*"',
            "",
            f"[[hooks.{event}.hooks]]",
            'type = "command"',
            f"command = {_toml_str(command)}",
            f"timeout = {timeout}",
            "",
        ]
    lines += ["[features]", "hooks = true", "", "[rules]", "prefix_rules = ["]
    for rule in execpolicy_rules(attempt.approved_commands):
        parts = ", ".join(
            f"{{ token = {_toml_str(alts[0])} }}"
            if len(alts) == 1
            else f"{{ any_of = [{', '.join(_toml_str(a) for a in alts)}] }}"
            for alts in rule.pattern
        )
        lines.append(
            f'  {{ pattern = [{parts}], decision = "forbidden", '
            f'justification = {_toml_str(rule.justification)} }},'
        )
    lines += [
        "]",
        "",
        "[otel]",
        f"environment = {_toml_str('partyfact-' + attempt.run_id)}",
        f"headers_helper = {_toml_str(PF_OTEL_HEADERS_PATH)}",
        "headers_helper_refresh_interval_ms = 1740000",
        f"trace_exporter = {{ otlp-http = {{ endpoint = "
        f"{_toml_str(otel_endpoint(attempt.workspace_host))}, protocol = \"binary\" }} }}",
        "",
    ]
    return "\n".join(lines)


def codex_rules(attempt: WorkerAttempt) -> str:
    """``/etc/codex/rules/partyfact.rules`` for this attempt (approved commands left out)."""
    lines = [
        "# PartyFact execpolicy (spec §9.3). Codex reads /etc/codex/rules/ (verified, #140).",
        "# A nested `bash -lc '...'` is NOT matched here; pf-guard covers it.",
    ]
    for rule in execpolicy_rules(attempt.approved_commands):
        parts = ", ".join(
            json.dumps(alts[0]) if len(alts) == 1 else json.dumps(list(alts))
            for alts in rule.pattern
        )
        lines.append(
            f"prefix_rule(pattern=[{parts}], decision=\"forbidden\", "
            f"justification={json.dumps(rule.justification)})"
        )
    # No blanket psql rule: only PartyFact's own Lakebase host is off limits (pf-guard checks it).
    return "\n".join(lines) + "\n"


def guard_config(
    attempt: WorkerAttempt, settings: WorkerGuardSettings, warehouse_id: str
) -> dict[str, object]:
    return {
        "attempt_id": attempt.attempt_id,
        "workspace_host": attempt.workspace_host,
        "warehouse_id": validate_warehouse_id(warehouse_id),
        "judge_model": settings.judge_model,
        "databricks_cli": list(SANDBOX_DATABRICKS_CLI_CANDIDATES),
        "run_folder": attempt.run_folder,
        "protected_paths": list(settings.protected_paths),
        "lakebase_hosts": list(settings.lakebase_hosts),
        "untrusted_roots": list(UNTRUSTED_ROOTS),
        "repo_roots": list(REPO_ROOTS),
        "user_home": WORKER_HOME,
        "injection_block_threshold": INJECTION_BLOCK_THRESHOLD,
        "injection_flag_threshold": INJECTION_FLAG_THRESHOLD,
        **({"shared_sandbox": True} if attempt.shared_sandbox else {}),
    }


def render_fixed_files(
    attempt: WorkerAttempt, settings: WorkerGuardSettings, warehouse_id: str
) -> tuple[InstalledFile, ...]:
    """Every root-owned file for this attempt, in install order (the manifest last).

    Every approved command is assessed again with this install's settings (#191): a never
    approvable one raises ``ValueError``, which fails the attempt as ``hardening_failed``.
    """
    rules = approvals.guard_rules_from(settings)
    for command in attempt.approved_commands:
        ok, why = approvals.assess(command.tool, command.command, rules)
        if not ok:
            raise ValueError(f"approved command is not approvable: {why}")
    approved = {"attempt_id": attempt.attempt_id, "sha256": sorted(attempt.approved_command_hashes)}
    rendered = (
        InstalledFile(PF_COMMON_PATH, _hook_source("pf_common.py"), 0o644),
        InstalledFile(PF_GUARD_PATH, _hook_source("pf_guard.py"), 0o755),
        InstalledFile(PF_JUDGE_PATH, _hook_source("pf_judge.py"), 0o755),
        InstalledFile(PF_OTEL_HEADERS_PATH, _hook_source("pf_otel_headers.py"), 0o755),
        InstalledFile(
            GUARD_CONFIG_PATH, _json(guard_config(attempt, settings, warehouse_id)), 0o644
        ),
        InstalledFile(APPROVED_COMMANDS_PATH, _json(approved), 0o644),
        InstalledFile(
            CLAUDE_MANAGED_SETTINGS_DROPIN, _json(claude_dropin(attempt, settings)), 0o644
        ),
        InstalledFile(
            CODEX_REQUIREMENTS_PATH, codex_requirements(attempt).encode("utf-8"), 0o644
        ),
        InstalledFile(CODEX_RULES_PATH, codex_rules(attempt).encode("utf-8"), 0o644),
        InstalledFile(
            CODEX_MANAGED_CONFIG_PATH, codex_config(attempt, settings).encode("utf-8"), 0o644
        ),
        InstalledFile(CLAUDE_LAUNCHER_PATH, CLAUDE_LAUNCHER_SCRIPT, 0o755),
        InstalledFile(TERM_BRIDGE_PATH, term_bridge_source(), 0o755),
        InstalledFile(WORKER_TOOLCHAIN_PATH, toolchain_requirements(), 0o644),
    )
    manifest = "".join(
        f"{hashlib.sha256(f.content).hexdigest()}  {f.path}\n" for f in rendered
    ).encode("ascii")
    return (*rendered, InstalledFile(INSTALLED_MANIFEST_PATH, manifest, 0o644))


def codex_config(attempt: WorkerAttempt, settings: WorkerGuardSettings) -> str:
    """The §7.3 Codex recipe. Written root-owned as the managed config and again as the user's
    ``$HOME/.pfx/config.toml``."""
    host = attempt.workspace_host
    return "\n".join(
        [
            f"model = {_toml_str(settings.codex_model)}",
            'model_provider = "Databricks"',
            "",
            "[model_providers.Databricks]",
            # Required once the image's managed config is replaced: "provider name must not
            # be empty" (Codex 0.178, verified live #140).
            'name = "Databricks AI Gateway"',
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


def render_launch_files(attempt: WorkerAttempt, settings: WorkerGuardSettings) -> LaunchFiles:
    claude = {"env": _claude_gateway_env(attempt, settings), "apiKeyHelper": TOKEN_HELPER}
    return LaunchFiles(_json(claude), codex_config(attempt, settings).encode("utf-8"))
