"""TDD tests for TerminalBearerSidecar, bearer_helper, UgTerminalProvisioner & PTY ug wiring."""

from __future__ import annotations

import asyncio
import json
import os
import stat
import subprocess
import sys
from pathlib import Path
from typing import Any

import httpx
import pytest

from codaf.app import create_main_app
from codaf.auth.middleware import issue_csrf_token
from codaf.config import load_settings
from codaf.protocols import FakeCredentialBroker
from codaf.terminal.bearer_sidecar import OboTokenCache, TerminalBearerSidecar
from codaf.terminal.capacity import CapacityGuard
from codaf.terminal.env import build_safe_pty_env
from codaf.terminal.manager import PtySessionManager
from codaf.terminal.ug_wiring import (
    DEFAULT_SYSTEM_AI_CLAUDE_MODEL,
    DEFAULT_SYSTEM_AI_CODEX_MODEL,
    UgTerminalProvisioner,
    build_terminal_ug_env,
)

pytestmark = pytest.mark.terminal


async def _offline_cli_installer(**kwargs: Any) -> Path:
    dest = kwargs["home_dir"] / ".local" / "bin" / "databricks"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text("#!/bin/sh\necho 'Databricks CLI v1.31.0'\n", encoding="utf-8")
    dest.chmod(0o755)
    return dest


def _offline_agents(home: Path) -> dict[str, Any]:
    async def _install(name: str, home_dir: Path) -> Path:
        dest = home_dir / ".local" / "bin" / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text("#!/bin/sh\n", encoding="utf-8")
        dest.chmod(0o755)
        return dest

    return {
        "claude": lambda **kw: _install("claude", kw["home_dir"]),
        "codex": lambda **kw: _install("codex", kw["home_dir"]),
    }


def test_obo_token_cache_respects_ttl_and_never_persists() -> None:
    now = 1000.0
    cache = OboTokenCache(ttl_seconds=60.0, clock=lambda: now)
    assert cache.get() is None
    assert cache.has_valid() is False

    cache.update("obo-fresh-1")
    assert cache.get() == "obo-fresh-1"
    assert cache.has_valid() is True

    now = 1061.0
    assert cache.get() is None
    assert cache.has_valid() is False


async def test_bearer_sidecar_0600_uds_and_helper_cli(tmp_path: Path) -> None:
    cache = OboTokenCache(ttl_seconds=300.0)
    broker = FakeCredentialBroker()
    sidecar = TerminalBearerSidecar(
        obo_cache=cache,
        broker=broker,
        runtime_dir=tmp_path / "bearer_rt",
    )
    await sidecar.start()
    try:
        sock_path = sidecar.socket_path
        assert sock_path is not None and sock_path.exists()
        assert stat.S_IMODE(sock_path.parent.stat().st_mode) == 0o700
        assert stat.S_IMODE(sock_path.stat().st_mode) == 0o600

        def _run_helper() -> subprocess.CompletedProcess[str]:
            env = {
                "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "backend"),
                "CODAF_BEARER_SOCKET": str(sock_path),
            }
            return subprocess.run(  # noqa: S603
                [sys.executable, "-m", "codaf.terminal.bearer_helper"],
                capture_output=True,
                text=True,
                env=env,
                timeout=10,
                check=False,
            )

        # 1. With no OBO cached, falls back to authenticated CredentialBroker
        res_broker = await asyncio.to_thread(_run_helper)
        assert res_broker.returncode == 0
        assert res_broker.stdout.strip() == "fake-databricks-token"

        # 2. Fresh OBO token takes priority over broker fallback
        cache.update("live-obo-token-xyz")
        res_obo = await asyncio.to_thread(_run_helper)
        assert res_obo.returncode == 0
        assert res_obo.stdout.strip() == "live-obo-token-xyz"

        # 3. Fails closed (non-zero, empty stdout) when neither OBO nor broker token exists
        cache.clear()
        broker._state = "UNAUTHENTICATED"
        res_unauth = await asyncio.to_thread(_run_helper)
        assert res_unauth.returncode != 0
        assert res_unauth.stdout.strip() == ""
    finally:
        await sidecar.aclose()
        assert not (tmp_path / "bearer_rt" / "bearer.sock").exists()


def test_build_terminal_ug_env_sets_non_secret_wiring_and_strips_all_secrets(
    tmp_path: Path,
) -> None:
    dirty_host_env = {
        "PATH": "/usr/bin:/bin",
        "HOME": str(tmp_path),
        "DATABRICKS_CLIENT_ID": "sp-client-id",
        "DATABRICKS_CLIENT_SECRET": "sp-super-secret",
        "DATABRICKS_TOKEN": "dapi_raw_pat",
        "DATABRICKS_BEARER": "raw_bearer_in_host_env",
        "ANTHROPIC_API_KEY": "sk-ant-bad",
        "ANTHROPIC_AUTH_TOKEN": "bad-auth-tok",
        "GH_TOKEN": "gho_secret",
    }
    ug_extra = build_terminal_ug_env(
        workspace_host="fevm-serverless-9cefok.cloud.databricks.com",
        bearer_socket=tmp_path / "bearer.sock",
        home_dir=tmp_path,
        python_executable=sys.executable,
    )
    clean = build_safe_pty_env(dirty_host_env, extra_safe=ug_extra)

    # Non-secret Unity Gateway wiring present
    assert clean["UG_WORKSPACE"] == "https://fevm-serverless-9cefok.cloud.databricks.com"
    assert clean["DATABRICKS_HOST"] == "https://fevm-serverless-9cefok.cloud.databricks.com"
    assert clean["CODAF_BEARER_SOCKET"] == str(tmp_path / "bearer.sock")
    assert "codaf.terminal.bearer_helper" in clean["DATABRICKS_BEARER_COMMAND"]
    assert clean["UG_AUTO_UPGRADE_AGENT"] == "0"
    assert str(tmp_path / ".local" / "bin") in clean["PATH"]
    # Rootless installs (#120): npm -g lands in ~/.local/bin, ug never reaches for sudo
    assert clean["NPM_CONFIG_PREFIX"] == str(tmp_path / ".local")
    assert clean["UG_SKIP_OS_SETTINGS"] == "1"
    assert clean["PATH"].split(os.pathsep)[0] == str(tmp_path / ".local" / "bin")

    # Every secret, SP credential, and conflicting Claude env var MUST stay stripped
    for forbidden in (
        "DATABRICKS_CLIENT_ID",
        "DATABRICKS_CLIENT_SECRET",
        "DATABRICKS_TOKEN",
        "DATABRICKS_BEARER",
        "ANTHROPIC_API_KEY",
        "ANTHROPIC_AUTH_TOKEN",
        "GH_TOKEN",
    ):
        assert forbidden not in clean


async def test_ug_provisioner_install_pypi_fallback_and_system_ai_configure(
    tmp_path: Path,
) -> None:
    calls: list[tuple[list[str], dict[str, str]]] = []
    ug_bin = tmp_path / ".local" / "bin" / "ug"

    async def _fake_runner(
        argv: list[str],
        env: dict[str, str],
        _timeout: float,
    ) -> tuple[int, str, str]:
        calls.append((argv, env))
        # Simulate PyPI failing first, then git+https succeeding and creating ~/.local/bin/ug
        if argv[:4] == ["uv", "tool", "install", "--python"] and "unity-gateway" in argv:
            return (1, "", "network proxy blocked pypi.org")
        if any("git+https://github.com/databricks/unity-gateway" in a for a in argv):
            ug_bin.parent.mkdir(parents=True, exist_ok=True)
            ug_bin.write_text("#!/bin/sh\necho 0.2.4\n", encoding="utf-8")
            ug_bin.chmod(0o755)
            return (0, "Installed unity-gateway 0.2.4", "")
        if argv[0] == str(ug_bin) and argv[1] == "--version":
            return (0, "0.2.4\n", "")
        if argv[0] == str(ug_bin) and argv[1] == "configure":
            return (0, "Configured claude,codex against system.ai\n", "")
        return (0, "", "")

    cache = OboTokenCache()
    cache.update("obo-live-token")
    prov = UgTerminalProvisioner(
        workspace_host="https://fevm-serverless-9cefok.cloud.databricks.com",
        home_dir=tmp_path,
        bearer_socket=tmp_path / "bearer.sock",
        obo_cache=cache,
        uv_bin="uv",
        search_path="/nonexistent",
        runner=_fake_runner,
        cli_installer=_offline_cli_installer,
        agent_fallbacks=_offline_agents(tmp_path),
    )
    before = await prov.status()
    assert before["installed"] is False
    assert before["configured"] is False
    assert before["model_location"] == "system.ai"

    after = await prov.ensure_ready()
    assert after["installed"] is True
    assert after["ug_version"] == "0.2.4"
    assert after["configured"] is True
    assert after["default_claude_model"] == DEFAULT_SYSTEM_AI_CLAUDE_MODEL
    assert after["default_codex_model"] == DEFAULT_SYSTEM_AI_CODEX_MODEL

    # Verify uv fallback + headless ug configure with --model-location system.ai & zero PATs
    cmd_strs = [" ".join(argv) for argv, _ in calls]
    assert any("uv tool install --python 3.12 unity-gateway" in c for c in cmd_strs)
    assert any("git+https://github.com/databricks/unity-gateway" in c for c in cmd_strs)
    cfg_calls = [(argv, env) for argv, env in calls if len(argv) > 1 and argv[1] == "configure"]
    assert len(cfg_calls) == 1
    cfg_argv, cfg_env = cfg_calls[0]
    assert "--model-location" in cfg_argv
    assert cfg_argv[cfg_argv.index("--model-location") + 1] == "system.ai"
    assert "--use-pat" not in cfg_argv
    assert "codaf.terminal.bearer_helper" in cfg_env["DATABRICKS_BEARER_COMMAND"]
    assert "DATABRICKS_BEARER" not in cfg_env
    assert "DATABRICKS_CLIENT_SECRET" not in cfg_env

    # Verify non-destructive fallback configs written with system.ai.* models & ug auth-token
    claude_cfg = json.loads((tmp_path / ".claude" / "settings.json").read_text(encoding="utf-8"))
    assert "auth-token --host https://fevm-serverless-9cefok" in claude_cfg["apiKeyHelper"]
    assert (
        claude_cfg["env"]["ANTHROPIC_BASE_URL"]
        == "https://fevm-serverless-9cefok.cloud.databricks.com/ai-gateway/anthropic"
    )
    assert claude_cfg["env"]["ANTHROPIC_MODEL"] == DEFAULT_SYSTEM_AI_CLAUDE_MODEL
    assert (
        claude_cfg["env"]["ANTHROPIC_CUSTOM_HEADERS"]
        == "x-databricks-use-coding-agent-mode: true"
    )

    codex_cfg = (tmp_path / ".codex" / "config.toml").read_text(encoding="utf-8")
    assert DEFAULT_SYSTEM_AI_CODEX_MODEL in codex_cfg
    assert "https://fevm-serverless-9cefok.cloud.databricks.com/ai-gateway/codex/v1" in codex_cfg


async def test_terminal_ug_api_routes_status_and_setup(tmp_path: Path) -> None:
    ug_bin = tmp_path / ".local" / "bin" / "ug"
    ug_bin.parent.mkdir(parents=True, exist_ok=True)
    ug_bin.write_text("#!/bin/sh\necho 0.2.4\n", encoding="utf-8")
    ug_bin.chmod(0o755)

    async def _ok_runner(
        argv: list[str],
        _env: dict[str, str],
        _timeout: float,
    ) -> tuple[int, str, str]:
        if len(argv) > 1 and argv[1] == "--version":
            return (0, "0.2.4\n", "")
        return (0, "ok\n", "")

    cache = OboTokenCache()
    prov = UgTerminalProvisioner(
        workspace_host="https://fevm-serverless-9cefok.cloud.databricks.com",
        home_dir=tmp_path,
        bearer_socket=tmp_path / "bearer.sock",
        obo_cache=cache,
        runner=_ok_runner,
        search_path="/nonexistent",
        cli_installer=_offline_cli_installer,
        agent_fallbacks=_offline_agents(tmp_path),
    )
    settings = load_settings(
        {"CODAF_DEV_MODE": "true", "CODAF_DEVELOPER_MODE": "true",
         "CODAF_OWNER_USER": "owner-42", "CODAF_ENABLE_TERMINAL": "true"}
    )
    app = create_main_app(
        settings=settings,
        broker=FakeCredentialBroker(),
    )
    app.state.obo_token_cache = cache
    app.state.ug_provisioner = prov
    app.state.terminal_manager = PtySessionManager(
        capacity=CapacityGuard(max_sessions=2, memory_reader=lambda: None),
        extra_env_provider=prov.build_pty_env,
    )

    csrf = issue_csrf_token(settings.csrf_secret, settings.owner_user)
    headers = {
        "X-Forwarded-User": "owner-42",
        "Origin": "http://localhost:8000",
        "X-CoDAF-CSRF": csrf,
        "X-Forwarded-Access-Token": "fresh-obo-from-browser",
    }
    transport = httpx.ASGITransport(app=app, client=("203.0.113.5", 44444))
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost:8000") as client:
        st = await client.get("/api/terminal/ug/status", headers=headers)
        assert st.status_code == 200
        assert st.json()["installed"] is True
        assert st.json()["model_location"] == "system.ai"

        res = await client.post("/api/terminal/ug/setup", json={}, headers=headers)
        assert res.status_code == 200
        body: dict[str, Any] = res.json()
        assert body["configured"] is True
        assert cache.get() == "fresh-obo-from-browser"


WS = "https://fevm-serverless-9cefok.cloud.databricks.com"


def test_codex_fallback_config_carries_ug_auth_command(tmp_path: Path) -> None:
    import tomllib

    from codaf.terminal.ug_wiring import _write_system_ai_agent_configs

    ug = str(tmp_path / ".local" / "bin" / "ug")
    _write_system_ai_agent_configs(
        home_dir=tmp_path,
        workspace_url=WS,
        claude_model=DEFAULT_SYSTEM_AI_CLAUDE_MODEL,
        codex_model=DEFAULT_SYSTEM_AI_CODEX_MODEL,
        ug_bin=ug,
    )
    doc = tomllib.loads((tmp_path / ".codex" / "config.toml").read_text(encoding="utf-8"))
    assert doc["model"] == DEFAULT_SYSTEM_AI_CODEX_MODEL
    assert doc["model_provider"] == "databricks"
    provider = doc["model_providers"]["databricks"]
    assert provider["base_url"] == f"{WS}/ai-gateway/codex/v1"
    assert provider["wire_api"] == "responses"
    # Same shape ug writes: run `ug auth-token` directly (no shell) for a fresh bearer
    assert provider["auth"]["command"] == ug
    assert provider["auth"]["args"] == ["auth-token", "--host", WS]
    assert provider["auth"]["timeout_ms"] >= 5000
    assert "requires_openai_auth" not in provider
    text = (tmp_path / ".codex" / "config.toml").read_text(encoding="utf-8")
    assert "token" not in text.replace("auth-token", "")
    # Claude: apiKeyHelper is the same ug helper
    claude = json.loads((tmp_path / ".claude" / "settings.json").read_text(encoding="utf-8"))
    assert claude["apiKeyHelper"].endswith(f"auth-token --host {WS}")


def test_codex_fallback_never_clobbers_ug_or_user_config(tmp_path: Path) -> None:
    from codaf.terminal.ug_wiring import _write_system_ai_agent_configs

    codex_cfg = tmp_path / ".codex" / "config.toml"
    codex_cfg.parent.mkdir(parents=True)
    claude_cfg = tmp_path / ".claude" / "settings.json"
    claude_cfg.parent.mkdir(parents=True)
    ug_written_helper = f"/opt/ug auth-token --host {WS} --profile x"
    claude_cfg.write_text(
        json.dumps({"apiKeyHelper": ug_written_helper, "env": {"ANTHROPIC_BASE_URL": "x"}}),
        encoding="utf-8",
    )
    kwargs: dict[str, Any] = {
        "home_dir": tmp_path,
        "workspace_url": WS,
        "claude_model": DEFAULT_SYSTEM_AI_CLAUDE_MODEL,
        "codex_model": DEFAULT_SYSTEM_AI_CODEX_MODEL,
        "ug_bin": "/opt/ug",
    }
    for existing in (
        # ug's legacy-layout (< Codex 0.134) shared config
        'profile = "ucode"\n[profiles.ucode]\nmodel_provider = "Databricks"\n',
        # a user's own config
        'model = "o4"\n',
    ):
        codex_cfg.write_text(existing, encoding="utf-8")
        _write_system_ai_agent_configs(**kwargs)
        assert codex_cfg.read_text(encoding="utf-8") == existing

    # ug's own Claude helper is kept verbatim (never downgraded to a CoDAF one)
    assert json.loads(claude_cfg.read_text(encoding="utf-8"))["apiKeyHelper"] == ug_written_helper

    # A #119-era CoDAF config (no auth command -> codex sends no bearer) IS upgraded in place
    codex_cfg.write_text(
        'model = "system.ai.gpt-5-5"\nmodel_provider = "databricks"\n\n'
        '[model_providers.databricks]\nname = "Databricks"\n'
        f'base_url = "{WS}/ai-gateway/codex/v1"\nwire_api = "responses"\n'
        "requires_openai_auth = false\n",
        encoding="utf-8",
    )
    _write_system_ai_agent_configs(**kwargs)
    assert 'command = "/opt/ug"' in codex_cfg.read_text(encoding="utf-8")


def test_pty_path_uses_venv_bin_not_resolved_system_python_dir(tmp_path: Path) -> None:
    """A venv python symlinked to /usr/bin/python3 must not put /usr/bin (sudo...) first."""
    venv_bin = tmp_path / "venv" / "bin"
    venv_bin.mkdir(parents=True)
    py = venv_bin / "python"
    py.symlink_to(sys.executable)
    env = build_terminal_ug_env(
        workspace_host=WS,
        bearer_socket=None,
        home_dir=tmp_path,
        python_executable=str(py),
        base_path="/opt/base",
    )
    assert env["PATH"].split(os.pathsep) == [
        str(tmp_path / ".local" / "bin"),
        str(venv_bin),
        "/opt/base",
    ]


def test_claude_fallback_keeps_owner_model_and_gateway_url(tmp_path: Path) -> None:
    """Review #2: never reset an owner/ug-chosen system.ai model or gateway base URL."""
    from codaf.terminal.ug_wiring import _write_system_ai_agent_configs

    cfg = tmp_path / ".claude" / "settings.json"
    cfg.parent.mkdir(parents=True)
    cfg.write_text(
        json.dumps(
            {
                "env": {
                    "ANTHROPIC_MODEL": "system.ai.claude-sonnet-5",
                    "ANTHROPIC_BASE_URL": f"{WS}/ai-gateway/anthropic",
                    "ANTHROPIC_API_KEY": "sk-stale",
                },
                "theme": "dark",
            }
        ),
        encoding="utf-8",
    )
    _write_system_ai_agent_configs(
        home_dir=tmp_path, workspace_url=WS, claude_model=DEFAULT_SYSTEM_AI_CLAUDE_MODEL,
        codex_model=DEFAULT_SYSTEM_AI_CODEX_MODEL, ug_bin="/opt/ug",
    )
    data = json.loads(cfg.read_text(encoding="utf-8"))
    assert data["env"]["ANTHROPIC_MODEL"] == "system.ai.claude-sonnet-5"
    assert data["theme"] == "dark"
    assert "ANTHROPIC_API_KEY" not in data["env"]

    # A non-gateway base URL is still corrected (otherwise claude bypasses Databricks)
    data["env"]["ANTHROPIC_BASE_URL"] = "https://api.anthropic.com"
    cfg.write_text(json.dumps(data), encoding="utf-8")
    _write_system_ai_agent_configs(
        home_dir=tmp_path, workspace_url=WS, claude_model=DEFAULT_SYSTEM_AI_CLAUDE_MODEL,
        codex_model=DEFAULT_SYSTEM_AI_CODEX_MODEL, ug_bin="/opt/ug",
    )
    fixed = json.loads(cfg.read_text(encoding="utf-8"))
    assert fixed["env"]["ANTHROPIC_BASE_URL"] == f"{WS}/ai-gateway/anthropic"
