"""Unity Gateway (`ug`) CLI installer & headless `system.ai.*` coding-agent wiring for terminals."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import shlex
import shutil
import sys
from collections.abc import Awaitable, Callable, Mapping
from pathlib import Path
from typing import Any

from codaf.security.child_env import build_child_env
from codaf.terminal.auth_modes import TerminalAuthModes
from codaf.terminal.bearer_sidecar import OboTokenCache
from codaf.terminal.bearer_source import (
    OBO_MODE,
    OBO_USER_API_SCOPES,
    Bearer,
    TerminalBearerSource,
)
from codaf.terminal.setup_errors import (
    SetupStepError,
    combine,
    configure_failure_line,
    friendly_setup_error,
)
from codaf.terminal.tool_install import (
    Downloader,
    TextFetcher,
    ToolInstallError,
    find_databricks_cli,
    httpx_download,
    httpx_fetch_text,
    install_claude_native,
    install_codex_release,
    install_databricks_cli,
    parse_semver,
)

logger = logging.getLogger(__name__)

DEFAULT_MODEL_LOCATION = "system.ai"
DEFAULT_SYSTEM_AI_CLAUDE_MODEL = "system.ai.claude-opus-5-5"
DEFAULT_SYSTEM_AI_CODEX_MODEL = "system.ai.gpt-5-5"
UG_PYPI_PACKAGE = "unity-gateway"
UG_GIT_FALLBACK_URL = "git+https://github.com/databricks/unity-gateway"
METADATA_SERVICE_AUTH_TYPE = "metadata-service"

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
    metadata_service_url: str | None = None,
    home_dir: Path | None = None,
    python_executable: str | None = None,
    base_path: str | None = None,
) -> dict[str, str]:
    """Build non-secret environment additions wiring `ug`, coding agents and the Databricks CLI.

    Contains ZERO tokens, PATs, or service-principal secrets. Auth flows on demand through
    `DATABRICKS_BEARER_COMMAND` -> `codaf.terminal.bearer_helper` -> `0600` Unix socket (`ug`,
    claude, codex) and `DATABRICKS_AUTH_TYPE=metadata-service` -> loopback endpoint (plain
    `databricks` / SDKs, #121). Both resolve the same `TerminalBearerSource`.
    """
    home = home_dir or Path.home()
    py = python_executable or sys.executable
    ws_url = normalize_workspace_url(workspace_host)
    local_bin = str(home / ".local" / "bin")
    # The venv's bin dir (not the symlink-resolved interpreter dir, which is often /usr/bin).
    py_bin = str(Path(py).absolute().parent) if py else ""
    current_path = base_path if base_path is not None else os.environ.get("PATH", "")
    path_dirs = [d for d in (local_bin, py_bin) if d]

    env: dict[str, str] = {
        # The home CoDAF provisioned (agent configs, ~/.databrickscfg), not an inherited HOME.
        "HOME": str(home),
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
    if ws_url and metadata_service_url:
        env["DATABRICKS_AUTH_TYPE"] = METADATA_SERVICE_AUTH_TYPE
        env["DATABRICKS_METADATA_SERVICE_URL"] = metadata_service_url
    return env


async def _default_runner(
    argv: list[str],
    env: dict[str, str],
    timeout: float,
) -> tuple[int, str, str]:
    proc = await asyncio.create_subprocess_exec(
        *argv,
        stdin=asyncio.subprocess.DEVNULL,  # headless: ug prompts take defaults / fail fast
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
    except asyncio.CancelledError:
        # Shutdown: never leave npm / ug configure writing into ~/.local after we exit.
        with contextlib.suppress(ProcessLookupError):
            proc.kill()
        with contextlib.suppress(Exception):
            await asyncio.shield(proc.wait())
        raise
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
    # Keep an owner/ug-chosen gateway URL & model; only correct a non-gateway base URL.
    if "/ai-gateway/" not in str(claude_env.get("ANTHROPIC_BASE_URL") or ""):
        claude_env["ANTHROPIC_BASE_URL"] = f"{workspace_url}/ai-gateway/anthropic"
    claude_env.setdefault("ANTHROPIC_MODEL", claude_model)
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


AGENT_NPM_PACKAGES: dict[str, str] = {
    "claude": "@anthropic-ai/claude-code",
    "codex": "@openai/codex",
}
AGENT_DISPLAY = {"claude": "Claude Code", "codex": "Codex"}
AgentFallback = Callable[..., Awaitable[Path]]
CliInstaller = Callable[..., Awaitable[Path]]
BearerProbe = Callable[[], Awaitable[bool]]
_MAX_ERROR_CHARS = 160


# Neutral badge copy for knob states whose plugin badge may promise coding agents (#126).
_NO_AGENT_BADGES = {
    "active": "On · the terminal stays signed in while you're away",
    "off": "Off · the terminal uses your browser session",
}


_NO_AGENT_PAUSED_ERROR = (
    "Databricks ended this session. Sign in again to keep the terminal signed in."
)


def _without_agent_claims(knob: dict[str, Any]) -> dict[str, Any]:
    """With neither claude nor codex installed, no knob copy may claim agents are running."""
    options = []
    for o in knob.get("options") or []:
        if not isinstance(o, Mapping):
            options.append(o)
            continue
        o = dict(o)
        badge = _NO_AGENT_BADGES.get(str(o.get("state")))
        if badge and o.get("badge"):
            o["badge"] = badge
        if o.get("state") == "paused_auth" and "agent" in str(o.get("error") or "").lower():
            o["error"] = _NO_AGENT_PAUSED_ERROR
        options.append(o)
    return {**knob, "options": options}


def _selected_mode_paused(knob: Mapping[str, Any] | None) -> bool:
    """The knob's selected plugin mode reports `paused_auth` (its session needs a re-login)."""
    if not knob:
        return False
    selected = knob.get("selected")
    return any(
        o.get("id") == selected and o.get("state") == "paused_auth"
        for o in knob.get("options") or []
        if isinstance(o, Mapping)
    )


def _log_detail(text: str) -> str:
    return " | ".join(line.strip() for line in (text or "").splitlines() if line.strip())[-500:]


def disabled_terminal_status() -> dict[str, Any]:
    """Status for an app whose Browser Terminal is off (`enable_terminal=false`, #128).

    Static: nothing is probed or installed, and no bearer is looked at.
    """
    components = {
        key: {"ready": False}
        for key in ("ug", "databricks_cli", "claude", "codex", "configured", "bearer")
    }
    return {
        "phase": "disabled",
        "enabled": False,
        "step": None,
        "components": components,
        "error": None,
        "auto_provision": False,
        "installed": False,
        "ug_path": None,
        "ug_version": None,
        "configured": False,
        "workspace_host": "",
        "model_location": DEFAULT_MODEL_LOCATION,
        "default_claude_model": DEFAULT_SYSTEM_AI_CLAUDE_MODEL,
        "default_codex_model": DEFAULT_SYSTEM_AI_CODEX_MODEL,
        "bearer_ready": False,
        "agents_detected": {},
        "installing": False,
        "last_error": None,
        "auth": None,
    }


class UgTerminalProvisioner:
    """Bakes `ug`, the Databricks CLI, Claude Code & Codex into the container (rootless) and wires
    them to Databricks `system.ai.*` via headless bearer auth — zero setup clicks (#120)."""

    def __init__(
        self,
        *,
        workspace_host: str,
        home_dir: Path | None = None,
        bearer_socket: Path | None = None,
        metadata_service_url: str | None = None,
        bearer_source: TerminalBearerSource | None = None,
        auth_modes: TerminalAuthModes | None = None,
        obo_cache: OboTokenCache | None = None,
        claude_model: str = DEFAULT_SYSTEM_AI_CLAUDE_MODEL,
        codex_model: str = DEFAULT_SYSTEM_AI_CODEX_MODEL,
        uv_bin: str | None = None,
        python_executable: str | None = None,
        search_path: str | None = None,
        runner: CommandRunner | None = None,
        download: Downloader | None = None,
        fetch_text: TextFetcher | None = None,
        cli_installer: CliInstaller | None = None,
        agent_fallbacks: Mapping[str, AgentFallback] | None = None,
        bearer_probe: BearerProbe | None = None,
        machine: str | None = None,
        auto_provision: bool = False,
    ) -> None:
        self._workspace_url = normalize_workspace_url(workspace_host)
        self._home_dir = home_dir or Path.home()
        self._bearer_socket = bearer_socket
        self._metadata_service_url = metadata_service_url
        self._bearer_source = bearer_source
        self.auth_modes = auth_modes
        self._obo_cache = obo_cache
        self._claude_model = claude_model
        self._codex_model = codex_model
        self._uv_bin = uv_bin or shutil.which("uv") or "uv"
        self._python = python_executable or sys.executable
        self._search_path = search_path
        self._runner = runner or _default_runner
        self._download = download or httpx_download
        self._fetch_text = fetch_text or httpx_fetch_text
        self._cli_installer = cli_installer or install_databricks_cli
        self._agent_fallbacks: Mapping[str, AgentFallback] = (
            agent_fallbacks
            if agent_fallbacks is not None
            else {"claude": install_claude_native, "codex": install_codex_release}
        )
        self._bearer_probe = bearer_probe
        self._machine = machine
        self.auto_provision = auto_provision
        self._lock = asyncio.Lock()
        self._bg_task: asyncio.Task[Any] | None = None
        self._installing = False
        self._step: str | None = None
        self._configured = False
        self._awaiting_bearer = False
        self._ug_version: str | None = None
        self._cli_version: str | None = None
        self._cli_probed: str | None = None
        self._last_error: str | None = None
        if obo_cache is not None:
            obo_cache.add_listener(self._on_bearer_available)
        if bearer_source is not None:
            bearer_source.add_listener(self._on_bearer_available)

    # ----------------------------------------------------------------- env & discovery
    def set_bearer_socket(self, socket_path: Path | None) -> None:
        self._bearer_socket = socket_path

    def build_pty_env(self) -> dict[str, str]:
        return build_terminal_ug_env(
            workspace_host=self._workspace_url,
            bearer_socket=self._bearer_socket,
            metadata_service_url=self._metadata_service_url,
            home_dir=self._home_dir,
            python_executable=self._python,
            base_path=self._search_path,
        )

    def _pty_path(self) -> str:
        return self.build_pty_env().get("PATH", "")

    def find_ug_binary(self) -> str | None:
        override = (os.environ.get("CODAF_UG_BIN") or "").strip()
        if override and Path(override).is_file():
            return override
        local_candidate = self._home_dir / ".local" / "bin" / "ug"
        if local_candidate.is_file() and os.access(local_candidate, os.X_OK):
            return str(local_candidate)
        return shutil.which("ug", path=self._search_path)

    def _which(self, binary: str) -> str | None:
        return shutil.which(binary, path=self._pty_path())

    def _detect_agents(self) -> dict[str, bool]:
        names = ("claude", "codex", "gemini", "opencode")
        return {name: self._which(name) is not None for name in names}

    def _subprocess_env(self) -> dict[str, str]:
        extra = self.build_pty_env()
        extra["HOME"] = str(self._home_dir)
        backend_dir = str(Path(__file__).resolve().parents[2])
        existing_py = os.environ.get("PYTHONPATH", "")
        extra["PYTHONPATH"] = (
            f"{backend_dir}{os.pathsep}{existing_py}" if existing_py else backend_dir
        )
        return build_child_env(os.environ, extra_safe=extra)

    async def _probe_version(self, binary: str) -> str | None:
        rc, out, err = await self._runner([binary, "--version"], self._subprocess_env(), 15.0)
        text = (out or err or "").strip()
        if rc == 0 and text:
            return text.splitlines()[0][:64]
        return None

    async def _bearer_ready(self) -> bool:
        if self._bearer_probe is not None:
            try:
                return bool(await self._bearer_probe())
            except Exception:
                return False
        return bool(self._obo_cache and self._obo_cache.has_valid())

    # ----------------------------------------------------------------- status
    async def status(self) -> dict[str, Any]:
        ug_bin = self.find_ug_binary()
        if ug_bin and not self._ug_version:
            self._ug_version = await self._probe_ug_version(ug_bin)
        cli_bin = self._which("databricks")
        if cli_bin and not self._cli_version and cli_bin != self._cli_probed:
            self._cli_probed = cli_bin  # probe each binary once, not on every 3s poll
            self._cli_version = self._format_semver(await self._probe_version(cli_bin))
        agents = self._detect_agents()
        # The selected mode's seam is the truth: Ready means a bearer is being served right now.
        serving: Bearer | None = None
        if self._bearer_source is not None:
            serving = await self._bearer_source()
            bearer_ready = serving is not None
        else:
            bearer_ready = await self._bearer_ready()
        knob = await self.auth_modes.knob() if self.auth_modes is not None else None
        if knob is not None and not (agents["claude"] or agents["codex"]):
            knob = _without_agent_claims(knob)
        paused = not bearer_ready and _selected_mode_paused(knob)
        components = {
            "ug": {"ready": ug_bin is not None, "version": self._ug_version if ug_bin else None},
            "databricks_cli": {
                "ready": cli_bin is not None,
                "version": self._cli_version if cli_bin else None,
            },
            "claude": {"ready": agents["claude"]},
            "codex": {"ready": agents["codex"]},
            "configured": {"ready": self._configured},
            "bearer": {"ready": bearer_ready},
        }
        required = ("ug", "databricks_cli", "claude", "codex", "configured")
        all_ready = all(components[k]["ready"] for k in required)
        if self._installing:
            phase = "provisioning"
        elif paused:
            # The selected unattended mode needs one re-login; a stored setup error stays in
            # `error` so the bar shows it beside Retry, but the pill and auth line agree.
            phase = "paused_auth"
        elif self._last_error:
            phase = "error"
        elif all_ready:
            phase = "ready" if bearer_ready else "awaiting_session"
        elif self._awaiting_bearer:
            phase = "awaiting_bearer"
        else:
            phase = "idle"
        return {
            "phase": phase,
            "enabled": True,
            "step": self._step if self._installing else None,
            "components": components,
            "error": self._last_error,
            "auto_provision": self.auto_provision,
            "installed": ug_bin is not None,
            "ug_path": ug_bin,
            "ug_version": self._ug_version if ug_bin else None,
            "configured": self._configured,
            "workspace_host": self._workspace_url,
            "model_location": DEFAULT_MODEL_LOCATION,
            "default_claude_model": self._claude_model,
            "default_codex_model": self._codex_model,
            "bearer_ready": bearer_ready,
            "agents_detected": agents,
            "installing": self._installing,
            "last_error": self._last_error,
            "auth": self._auth_status(
                bearer_ready, serving=serving, knob=knob, paused=paused
            ),
        }

    def _auth_status(
        self,
        bearer_ready: bool,
        *,
        serving: Bearer | None,
        knob: dict[str, Any] | None,
        paused: bool,
    ) -> dict[str, Any] | None:
        """Terminal auth indicator: active bearer mode, origin, scope limits (#121). No secrets."""
        if not self._metadata_service_url or not self._workspace_url:
            return None
        seam = self._bearer_source
        mode = seam.mode if seam is not None else OBO_MODE
        scopes = list(seam.scopes if seam is not None else OBO_USER_API_SCOPES)
        origin = serving.origin if serving is not None else None
        ready = bearer_ready
        if mode == OBO_MODE and origin == "broker":
            scopes = []  # the owner's offline session token, not limited to user_api_scopes
        return {
            "mode": mode,
            "cli_auth": METADATA_SERVICE_AUTH_TYPE,
            "scopes": scopes,
            "ready": ready,
            # The selected plugin mode's session ended and it serves nothing until a re-login.
            "paused": paused,
            "origin": origin,
            "conflict": self._cli_profile_conflict(),
            # The OBO <-> plugin-mode knob (#122); None when no auth plugin added a mode.
            "knob": knob,
        }

    def _cli_profile_conflict(self) -> str | None:
        """`default_profile` when ~/.databrickscfg has a [__settings__] default_profile.

        Databricks CLI 1.31.0 then selects that profile over the PTY's metadata-service wiring.
        Only section/key names are inspected; no value ever leaves this function.
        """
        try:
            text = (self._home_dir / ".databrickscfg").read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            return None
        in_settings = False
        for raw in text.splitlines():
            line = raw.strip()
            if line.startswith("[") and line.endswith("]"):
                in_settings = line[1:-1].strip() == "__settings__"
            elif in_settings and line.partition("=")[0].strip() == "default_profile":
                if line.partition("=")[2].strip():
                    return "default_profile"
        return None

    @staticmethod
    def _format_semver(text: str | None) -> str | None:
        parsed = parse_semver(text)
        return ".".join(str(n) for n in parsed) if parsed else None

    async def _probe_ug_version(self, ug_bin: str) -> str | None:
        return await self._probe_version(ug_bin)

    # ----------------------------------------------------------------- install steps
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
        what = "the Unity Gateway CLI"
        stderr = ""
        for argv in attempts:
            try:
                rc, _out, err = await self._runner(argv, env, 300.0)
            except OSError as exc:  # e.g. uv itself is missing: [Errno 2] ... 'uv'
                logger.warning("ug install could not run %s: %s", argv[0], exc)
                raise SetupStepError.from_failure(what, exc, launching=True) from exc
            if rc == 0:
                found = self.find_ug_binary()
                if found:
                    self._ug_version = await self._probe_ug_version(found)
                    return found
            stderr = f"{stderr}\n{err}"
            logger.warning("ug install attempt failed (%s): %s", " ".join(argv), _log_detail(err))
        raise SetupStepError.from_failure(what, detail=stderr)

    async def ensure_databricks_cli(self) -> str:
        """Use a good-enough `databricks` on PATH, else install the verified release rootless."""
        found = await find_databricks_cli(
            search_path=self._pty_path(), probe=self._probe_version
        )
        if found is not None:
            self._cli_version = ".".join(str(n) for n in found[1])
            return found[0]
        try:
            dest = await self._cli_installer(
                home_dir=self._home_dir,
                download=self._download,
                fetch_text=self._fetch_text,
                machine=self._machine,
            )
        except (ToolInstallError, OSError) as exc:
            logger.warning("Databricks CLI install failed: %r (cause: %r)", exc, exc.__cause__)
            raise SetupStepError.from_failure("the Databricks CLI", exc) from exc
        self._cli_version = self._format_semver(await self._probe_version(str(dest)))
        return str(dest)

    async def ensure_agent(self, name: str) -> str:
        """Install `claude` / `codex` rootless: npm with a ~/.local prefix, else verified binary."""
        existing = self._which(name)
        if existing:
            return existing
        npm = self._which("npm")
        npm_err = ""
        if npm:
            rc, _out, npm_err = await self._runner(
                [npm, "install", "-g", AGENT_NPM_PACKAGES[name]], self._subprocess_env(), 600.0
            )
            found = self._which(name)
            if rc == 0 and found:
                return found
            logger.warning("npm install of %s failed (rc=%s): %s", name, rc, _log_detail(npm_err))
        fallback = self._agent_fallbacks.get(name)
        fallback_exc: BaseException | None = None
        if fallback is not None:
            try:
                dest = await fallback(
                    home_dir=self._home_dir,
                    download=self._download,
                    fetch_text=self._fetch_text,
                    machine=self._machine,
                )
                return str(dest)
            except Exception as exc:  # disk full, odd archives... never abort the whole run
                fallback_exc = exc
                logger.warning(
                    "%s fallback install failed: %r (cause: %r)", name, exc, exc.__cause__
                )
        raise SetupStepError.from_failure(
            AGENT_DISPLAY[name], fallback_exc, detail=npm_err, npm_missing=npm is None
        )

    def _write_fallback_configs(self, ug_bin: str | None) -> None:
        _write_system_ai_agent_configs(
            home_dir=self._home_dir,
            workspace_url=self._workspace_url,
            claude_model=self._claude_model,
            codex_model=self._codex_model,
            ug_bin=ug_bin,
        )

    def _served_by_browser_session(self) -> bool:
        """True in OBO mode: reloading the app refreshes (and re-consents) the OBO token.

        That includes the broker fallback, which only serves while no OBO token is cached.
        """
        seam = self._bearer_source
        return seam is None or seam.mode == OBO_MODE

    async def configure_system_ai(self, *, ug_bin: str | None = None) -> None:
        """Run headless `ug configure` (bearer via DATABRICKS_BEARER_COMMAND, never a PAT)."""
        binary = ug_bin or self.find_ug_binary()
        self._write_fallback_configs(binary)
        if not binary or not self._workspace_url:
            raise RuntimeError("Workspace host is unknown; can't connect coding agents.")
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
        rc, out, err = await self._runner(argv, self._subprocess_env(), 300.0)
        if rc != 0:
            # Raw ug text goes to the logs only; the bar gets one next step (#131).
            logger.warning(
                "ug configure exited %s: %s | stdout: %s", rc, _log_detail(err), _log_detail(out)
            )
            seam = self._bearer_source
            raise RuntimeError(
                configure_failure_line(
                    f"{err}\n{out}",
                    browser_session=self._served_by_browser_session(),
                    requested=seam.scopes if seam is not None else OBO_USER_API_SCOPES,
                )
            )
        self._write_fallback_configs(binary)
        self._configured = True

    # ----------------------------------------------------------------- orchestration
    async def _provision(self) -> None:
        self._step = "Installing Unity Gateway CLI"
        ug_bin = await self.install_ug()
        self._step = "Installing Databricks CLI"
        await self.ensure_databricks_cli()
        problems: list[SetupStepError] = []
        for name in ("claude", "codex"):
            self._step = f"Installing {AGENT_DISPLAY[name]}"
            try:
                await self.ensure_agent(name)
            except SetupStepError as exc:
                problems.append(exc)
        self._write_fallback_configs(ug_bin)
        if not await self._bearer_ready():
            # Boot before any owner request: retried automatically when a bearer arrives.
            self._awaiting_bearer = True
        else:
            self._awaiting_bearer = False
            self._step = "Connecting agents to Databricks system.ai"
            await self.configure_system_ai(ug_bin=ug_bin)
        if problems:
            raise combine(problems)

    async def ensure_ready(self) -> dict[str, Any]:
        """Idempotently provision everything; raises RuntimeError with a short human message."""
        async with self._lock:
            self._installing = True
            self._last_error = None
            try:
                await self._provision()
            except Exception as exc:
                # Raw errno / stderr text goes to the logs only; the bar gets a next action.
                logger.warning("Coding agent provisioning failed: %r", exc)
                self._last_error = friendly_setup_error(exc)[:_MAX_ERROR_CHARS]
                raise RuntimeError(self._last_error) from exc
            finally:
                self._installing = False
                self._step = None
        return await self.status()

    def _pending(self) -> bool:
        # Independent of agent install errors: a working `claude` still gets wired up when the
        # bearer arrives even if `codex` failed to install (the error stays visible).
        return self._awaiting_bearer and not self._configured

    async def _run_background(self) -> None:
        with contextlib.suppress(Exception):
            await self.ensure_ready()
        # A bearer that landed after the check but before this run finished is not lost.
        if self._pending() and await self._bearer_ready():
            with contextlib.suppress(Exception):
                await self.ensure_ready()

    def kick(self) -> asyncio.Task[Any] | None:
        """Start background provisioning unless it is already running (never blocks)."""
        if self._bg_task is not None and not self._bg_task.done():
            return self._bg_task
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return None
        self._bg_task = loop.create_task(self._run_background(), name="codaf-agents-provision")
        return self._bg_task

    def kick_if_pending(self) -> None:
        """Retry the deferred `ug configure` once a bearer exists (e.g. a terminal was opened)."""
        if self._pending():
            self.kick()

    def _on_bearer_available(self) -> None:
        self.kick_if_pending()

    async def wait_idle(self) -> None:
        while self._bg_task is not None and not self._bg_task.done():
            with contextlib.suppress(Exception):
                await asyncio.shield(self._bg_task)

    async def aclose(self) -> None:
        task = self._bg_task
        if task is not None and not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
