"""Unity Gateway (`ug`) CLI installer & headless `system.ai.*` coding-agent wiring for terminals."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import shlex
import shutil
import sys
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from codaf.security.child_env import build_child_env
from codaf.terminal.bearer_sidecar import OboTokenCache

logger = logging.getLogger(__name__)

DEFAULT_MODEL_LOCATION = "system.ai"
DEFAULT_SYSTEM_AI_CLAUDE_MODEL = "system.ai.claude-opus-5-5"
DEFAULT_SYSTEM_AI_CODEX_MODEL = "system.ai.gpt-5-5"
UG_PYPI_PACKAGE = "unity-gateway"
UG_GIT_FALLBACK_URL = "git+https://github.com/databricks/unity-gateway"

CommandRunner = Callable[[list[str], dict[str, str], float], Awaitable[tuple[int, str, str]]]


def normalize_workspace_url(workspace_host: str) -> str:
    cleaned = workspace_host.strip().rstrip("/")
    if not cleaned:
        return ""
    if not cleaned.startswith(("http://", "https://")):
        return f"https://{cleaned}"
    return cleaned


def _prepend_path(existing_path: str, dirs: list[str]) -> str:
    seen: set[str] = set()
    ordered: list[str] = []
    for entry in [*dirs, *existing_path.split(os.pathsep)]:
        entry = entry.strip()
        if entry and entry not in seen:
            seen.add(entry)
            ordered.append(entry)
    return os.pathsep.join(ordered)


def build_terminal_ug_env(
    *,
    workspace_host: str,
    bearer_socket: Path | None,
    home_dir: Path | None = None,
    python_executable: str | None = None,
    base_path: str | None = None,
) -> dict[str, str]:
    """Build non-secret environment additions wiring `ug` and coding agents to Unity Gateway.

    Contains ZERO tokens, PATs, or service-principal secrets. Auth flows on demand through
    `DATABRICKS_BEARER_COMMAND` -> `codaf.terminal.bearer_helper` -> `0600` Unix socket.
    """
    home = home_dir or Path.home()
    py = python_executable or sys.executable
    ws_url = normalize_workspace_url(workspace_host)
    local_bin = str(home / ".local" / "bin")
    py_bin = str(Path(py).resolve().parent) if py else ""
    current_path = base_path if base_path is not None else os.environ.get("PATH", "")
    path_dirs = [d for d in (local_bin, py_bin) if d]

    env: dict[str, str] = {
        "PATH": _prepend_path(current_path or "/usr/local/bin:/usr/bin:/bin", path_dirs),
        "UG_AUTO_UPGRADE_AGENT": "0",
        # Rootless container (#120): `npm install -g` (ug's agent installer) targets
        # ~/.local instead of the root-owned global prefix, and ug never tries the
        # sudo-only machine-wide (OS-managed) settings path.
        "NPM_CONFIG_PREFIX": str(home / ".local"),
        "UG_SKIP_OS_SETTINGS": "1",
    }
    if ws_url:
        env["UG_WORKSPACE"] = ws_url
        env["DATABRICKS_HOST"] = ws_url
    if bearer_socket is not None:
        env["CODAF_BEARER_SOCKET"] = str(bearer_socket)
        env["DATABRICKS_BEARER_COMMAND"] = (
            f"{shlex.quote(py)} -m codaf.terminal.bearer_helper"
        )
    return env


async def _default_runner(
    argv: list[str],
    env: dict[str, str],
    timeout: float,
) -> tuple[int, str, str]:
    proc = await asyncio.create_subprocess_exec(
        *argv,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env=env,
    )
    try:
        out_b, err_b = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except TimeoutError:
        proc.kill()
        await proc.communicate()
        return (124, "", f"command timed out after {timeout:.0f}s")
    return (
        int(proc.returncode or 0),
        out_b.decode("utf-8", errors="replace"),
        err_b.decode("utf-8", errors="replace"),
    )


CODAF_CODEX_MARKER = "# Managed by CoDAF Browser Terminal"
CODEX_AUTH_TIMEOUT_MS = 60000
CODEX_AUTH_REFRESH_MS = 900000


def _toml_str(value: str) -> str:
    # JSON string escaping is a valid TOML basic string for the ASCII URLs/paths we emit.
    return json.dumps(value)


def _render_codex_config(*, workspace_url: str, codex_model: str, ug_bin: str) -> str:
    args = ", ".join(_toml_str(a) for a in ("auth-token", "--host", workspace_url))
    return (
        f"{CODAF_CODEX_MARKER} (plain `codex` -> Databricks system.ai via `ug auth-token`).\n"
        "# Holds no credentials: the bearer is minted on demand by the auth command below.\n"
        f"model = {_toml_str(codex_model)}\n"
        'model_provider = "databricks"\n'
        "\n"
        "[model_providers.databricks]\n"
        'name = "Databricks"\n'
        f"base_url = {_toml_str(workspace_url + '/ai-gateway/codex/v1')}\n"
        'wire_api = "responses"\n'
        "\n"
        "[model_providers.databricks.auth]\n"
        f"command = {_toml_str(ug_bin)}\n"
        f"args = [{args}]\n"
        f"timeout_ms = {CODEX_AUTH_TIMEOUT_MS}\n"
        f"refresh_interval_ms = {CODEX_AUTH_REFRESH_MS}\n"
    )


def _codex_config_is_codaf_owned(text: str) -> bool:
    """True for configs CoDAF wrote (marker, or the #119 shape that lacked an auth command)."""
    if CODAF_CODEX_MARKER in text:
        return True
    legacy_119 = (
        'model_provider = "databricks"' in text
        and "[model_providers.databricks]" in text
        and "/ai-gateway/codex/v1" in text
        and "requires_openai_auth = false" in text
        and "auth" not in text.replace("requires_openai_auth", "")
    )
    return legacy_119


def _write_system_ai_agent_configs(
    *,
    home_dir: Path,
    workspace_url: str,
    claude_model: str,
    codex_model: str,
    ug_bin: str | None = None,
) -> None:
    """Write non-destructive Claude Code & Codex defaults wired to Databricks `system.ai.*`.

    Never clobbers a config `ug configure` or the owner wrote; both agents authenticate by
    running `ug auth-token`, which resolves the bearer via DATABRICKS_BEARER_COMMAND.
    """
    if not workspace_url:
        return
    helper_bin = ug_bin or "ug"
    helper_cmd = f"{shlex.quote(helper_bin)} auth-token --host {shlex.quote(workspace_url)}"

    # 1. Claude Code (~/.claude/settings.json) using `ug auth-token` (no static API key!)
    claude_dir = home_dir / ".claude"
    claude_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    claude_settings_path = claude_dir / "settings.json"
    existing_claude: dict[str, Any] = {}
    if claude_settings_path.is_file():
        try:
            parsed = json.loads(claude_settings_path.read_text(encoding="utf-8"))
            if isinstance(parsed, dict):
                existing_claude = parsed
        except (OSError, json.JSONDecodeError):
            existing_claude = {}

    claude_env = dict(existing_claude.get("env") or {})
    # Never leave conflicting Anthropic API key env vars that override apiKeyHelper (ES-2297582)
    claude_env.pop("ANTHROPIC_API_KEY", None)
    claude_env.pop("ANTHROPIC_AUTH_TOKEN", None)
    claude_env["ANTHROPIC_BASE_URL"] = f"{workspace_url}/ai-gateway/anthropic"
    claude_env["ANTHROPIC_MODEL"] = claude_model
    claude_env.setdefault(
        "ANTHROPIC_CUSTOM_HEADERS", "x-databricks-use-coding-agent-mode: true"
    )
    current_helper = str(existing_claude.get("apiKeyHelper") or "")
    if "auth-token" not in current_helper:
        existing_claude["apiKeyHelper"] = helper_cmd
    existing_claude["env"] = claude_env
    claude_settings_path.write_text(
        json.dumps(existing_claude, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )

    # 2. Codex (~/.codex/config.toml): plain `codex` reads only this file (ug's own config is
    # ~/.codex/ucode.config.toml, selected by `ug codex`).
    codex_dir = home_dir / ".codex"
    codex_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    codex_cfg_path = codex_dir / "config.toml"
    if codex_cfg_path.is_file():
        try:
            current = codex_cfg_path.read_text(encoding="utf-8")
        except OSError:
            return
        if not _codex_config_is_codaf_owned(current):
            return
    codex_cfg_path.write_text(
        _render_codex_config(
            workspace_url=workspace_url, codex_model=codex_model, ug_bin=helper_bin
        ),
        encoding="utf-8",
    )


class UgTerminalProvisioner:
    """Installs `ug` CLI and configures coding agents against Databricks `system.ai.*` models."""

    def __init__(
        self,
        *,
        workspace_host: str,
        home_dir: Path | None = None,
        bearer_socket: Path | None = None,
        obo_cache: OboTokenCache | None = None,
        claude_model: str = DEFAULT_SYSTEM_AI_CLAUDE_MODEL,
        codex_model: str = DEFAULT_SYSTEM_AI_CODEX_MODEL,
        uv_bin: str | None = None,
        python_executable: str | None = None,
        search_path: str | None = None,
        runner: CommandRunner | None = None,
    ) -> None:
        self._workspace_url = normalize_workspace_url(workspace_host)
        self._home_dir = home_dir or Path.home()
        self._bearer_socket = bearer_socket
        self._obo_cache = obo_cache
        self._claude_model = claude_model
        self._codex_model = codex_model
        self._uv_bin = uv_bin or shutil.which("uv") or "uv"
        self._python = python_executable or sys.executable
        self._search_path = search_path
        self._runner = runner or _default_runner
        self._lock = asyncio.Lock()
        self._installing = False
        self._configured = False
        self._ug_version: str | None = None
        self._last_error: str | None = None

    def set_bearer_socket(self, socket_path: Path | None) -> None:
        self._bearer_socket = socket_path

    def build_pty_env(self) -> dict[str, str]:
        return build_terminal_ug_env(
            workspace_host=self._workspace_url,
            bearer_socket=self._bearer_socket,
            home_dir=self._home_dir,
            python_executable=self._python,
        )

    def find_ug_binary(self) -> str | None:
        override = (os.environ.get("CODAF_UG_BIN") or "").strip()
        if override and Path(override).is_file():
            return override
        local_candidate = self._home_dir / ".local" / "bin" / "ug"
        if local_candidate.is_file() and os.access(local_candidate, os.X_OK):
            return str(local_candidate)
        return shutil.which("ug", path=self._search_path)

    def _detect_agents(self) -> dict[str, bool]:
        pty_path = self.build_pty_env().get("PATH", "")
        return {
            "claude": shutil.which("claude", path=pty_path) is not None,
            "codex": shutil.which("codex", path=pty_path) is not None,
            "gemini": shutil.which("gemini", path=pty_path) is not None,
            "opencode": shutil.which("opencode", path=pty_path) is not None,
        }

    def _has_local_system_ai_config(self) -> bool:
        claude_cfg = self._home_dir / ".claude" / "settings.json"
        if not claude_cfg.is_file():
            return False
        try:
            data = json.loads(claude_cfg.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return False
        env = data.get("env") if isinstance(data, dict) else None
        if not isinstance(env, dict):
            return False
        base_url = str(env.get("ANTHROPIC_BASE_URL") or "")
        model = str(env.get("ANTHROPIC_MODEL") or "")
        return "/ai-gateway/" in base_url and model.startswith("system.ai.")

    def _subprocess_env(self) -> dict[str, str]:
        extra = self.build_pty_env()
        extra["HOME"] = str(self._home_dir)
        backend_dir = str(Path(__file__).resolve().parents[2])
        existing_py = os.environ.get("PYTHONPATH", "")
        extra["PYTHONPATH"] = (
            f"{backend_dir}{os.pathsep}{existing_py}" if existing_py else backend_dir
        )
        return build_child_env(os.environ, extra_safe=extra)

    async def _probe_ug_version(self, ug_bin: str) -> str | None:
        rc, out, _err = await self._runner([ug_bin, "--version"], self._subprocess_env(), 10.0)
        if rc == 0 and out.strip():
            return out.strip().splitlines()[0][:64]
        return None

    async def status(self) -> dict[str, Any]:
        ug_bin = self.find_ug_binary()
        if ug_bin and not self._ug_version:
            self._ug_version = await self._probe_ug_version(ug_bin)
        configured = self._configured or (bool(ug_bin) and self._has_local_system_ai_config())
        bearer_ready = bool(self._bearer_socket and self._bearer_socket.exists()) or bool(
            self._obo_cache and self._obo_cache.has_valid()
        )
        return {
            "installed": ug_bin is not None,
            "ug_path": ug_bin,
            "ug_version": self._ug_version if ug_bin else None,
            "configured": configured,
            "workspace_host": self._workspace_url,
            "model_location": DEFAULT_MODEL_LOCATION,
            "default_claude_model": self._claude_model,
            "default_codex_model": self._codex_model,
            "bearer_ready": bearer_ready,
            "agents_detected": self._detect_agents(),
            "installing": self._installing,
            "last_error": self._last_error,
        }

    async def install_ug(self) -> str:
        """Install `unity-gateway` (`ug` CLI) idempotently via `uv tool install --python 3.12`."""
        existing = self.find_ug_binary()
        if existing:
            self._ug_version = await self._probe_ug_version(existing)
            return existing

        env = self._subprocess_env()
        attempts = [
            [self._uv_bin, "tool", "install", "--python", "3.12", UG_PYPI_PACKAGE],
            [self._uv_bin, "tool", "install", "--python", "3.12", UG_GIT_FALLBACK_URL],
        ]
        last_err = ""
        for argv in attempts:
            rc, _out, err = await self._runner(argv, env, 180.0)
            if rc == 0:
                found = self.find_ug_binary()
                if found:
                    self._ug_version = await self._probe_ug_version(found)
                    return found
            last_err = (err or f"exit {rc}").strip()[:300]
            logger.warning("ug install attempt failed (%s): %s", " ".join(argv), last_err)

        raise RuntimeError(f"Failed to install unity-gateway (ug) CLI: {last_err}")

    async def configure_system_ai(self, *, ug_bin: str | None = None) -> None:
        """Wire `ug` and coding agent configs to Databricks `system.ai.*` via headless bearer."""
        _write_system_ai_agent_configs(
            home_dir=self._home_dir,
            workspace_url=self._workspace_url,
            claude_model=self._claude_model,
            codex_model=self._codex_model,
        )
        binary = ug_bin or self.find_ug_binary()
        if not binary or not self._workspace_url:
            self._configured = bool(binary and self._has_local_system_ai_config())
            return

        argv = [
            binary,
            "configure",
            "--workspace",
            self._workspace_url,
            "--agents",
            "claude,codex",
            "--model-location",
            DEFAULT_MODEL_LOCATION,
            "--verbose",
            "low",
        ]
        rc, _out, err = await self._runner(argv, self._subprocess_env(), 60.0)
        if rc != 0:
            detail = (err or f"exit {rc}").strip()[:300]
            logger.warning("ug configure returned non-zero (%s): %s", rc, detail)
            self._last_error = f"ug configure exited {rc}: {detail}"
        else:
            self._last_error = None
        if not self._has_local_system_ai_config():
            _write_system_ai_agent_configs(
                home_dir=self._home_dir,
                workspace_url=self._workspace_url,
                claude_model=self._claude_model,
                codex_model=self._codex_model,
            )
        self._configured = True

    async def ensure_ready(self) -> dict[str, Any]:
        """Install `ug` (if needed) and wire coding agents to Databricks `system.ai.*` models."""
        async with self._lock:
            self._installing = True
            self._last_error = None
            try:
                ug_bin = await self.install_ug()
                await self.configure_system_ai(ug_bin=ug_bin)
            except Exception as exc:
                self._last_error = str(exc)[:300]
                logger.exception("UgTerminalProvisioner.ensure_ready failed")
                raise
            finally:
                self._installing = False
        return await self.status()
