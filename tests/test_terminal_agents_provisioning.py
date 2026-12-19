"""TDD tests for zero-click Browser Terminal coding-agent provisioning (#120)."""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
from typing import Any

import pytest

from codaf.terminal.bearer_sidecar import OboTokenCache
from codaf.terminal.ug_wiring import UgTerminalProvisioner

pytestmark = pytest.mark.terminal

WS = "https://fevm-serverless-9cefok.cloud.databricks.com"
FORBIDDEN_ENV = (
    "DATABRICKS_CLIENT_ID",
    "DATABRICKS_CLIENT_SECRET",
    "DATABRICKS_BEARER",
    "DATABRICKS_TOKEN",
    "ANTHROPIC_API_KEY",
    "ANTHROPIC_AUTH_TOKEN",
)


def _exe(path: Path, body: str = "#!/bin/sh\n") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    path.chmod(0o755)


class _Recorder:
    """Fake subprocess runner emulating uv / npm / ug without touching the network."""

    def __init__(self, home: Path, *, configure_rc: int = 0, npm_rc: int = 0) -> None:
        self.home = home
        self.calls: list[tuple[list[str], dict[str, str]]] = []
        self.configure_rc = configure_rc
        self.npm_rc = npm_rc

    async def __call__(
        self, argv: list[str], env: dict[str, str], _timeout: float
    ) -> tuple[int, str, str]:
        self.calls.append((argv, env))
        bin_dir = self.home / ".local" / "bin"
        if argv[:3] == ["uv", "tool", "install"]:
            _exe(bin_dir / "ug")
            return (0, "", "")
        if argv[-1] == "--version":
            name = Path(argv[0]).name
            versions = {"ug": "0.2.5", "databricks": "Databricks CLI v1.31.0"}
            return (0, versions.get(name, "1.0.0"), "")
        if Path(argv[0]).name == "npm":
            if self.npm_rc:
                return (self.npm_rc, "", "npm ERR! EACCES\n" * 20)
            # npm honours NPM_CONFIG_PREFIX -> <prefix>/bin
            prefix = Path(env["NPM_CONFIG_PREFIX"])
            binary = {"@anthropic-ai/claude-code": "claude", "@openai/codex": "codex"}[argv[-1]]
            _exe(prefix / "bin" / binary)
            return (0, "added 1 package", "")
        if len(argv) > 1 and argv[1] == "configure":
            if self.configure_rc:
                return (self.configure_rc, "", "Traceback...\nsh: 1: sudo: not found\n" * 10)
            return (0, "Configured", "")
        return (0, "", "")

    def argv_strs(self) -> list[str]:
        return [" ".join(a) for a, _ in self.calls]


class _FakeNet:
    def __init__(self) -> None:
        self.urls: list[str] = []

    async def fetch_text(self, url: str) -> str:
        self.urls.append(url)
        raise AssertionError(f"unexpected fetch {url}")

    async def download(self, url: str, dest: Path) -> None:
        self.urls.append(url)
        raise AssertionError(f"unexpected download {url}")


def _make(
    tmp_path: Path,
    runner: _Recorder,
    *,
    cache: OboTokenCache,
    search_path: str,
    cli_installer: Any = None,
    agent_fallbacks: Any = None,
) -> UgTerminalProvisioner:
    net = _FakeNet()

    async def _fake_cli_install(**kwargs: Any) -> Path:
        dest = kwargs["home_dir"] / ".local" / "bin" / "databricks"
        _exe(dest)
        return dest

    return UgTerminalProvisioner(
        workspace_host=WS,
        home_dir=tmp_path,
        bearer_socket=tmp_path / "bearer.sock",
        obo_cache=cache,
        uv_bin="uv",
        search_path=search_path,
        runner=runner,
        download=net.download,
        fetch_text=net.fetch_text,
        cli_installer=cli_installer or _fake_cli_install,
        agent_fallbacks=agent_fallbacks,
        auto_provision=True,
    )


async def test_boot_provisioning_installs_everything_then_configures_when_bearer_arrives(
    tmp_path: Path,
) -> None:
    npm_dir = tmp_path / "sys"
    _exe(npm_dir / "npm")
    cache = OboTokenCache()
    runner = _Recorder(tmp_path)
    prov = _make(tmp_path, runner, cache=cache, search_path=str(npm_dir))

    before = await prov.status()
    assert before["phase"] == "idle"
    assert set(before["components"]) == {
        "ug", "databricks_cli", "claude", "codex", "configured", "bearer",
    }

    # Boot: no owner request yet -> no bearer -> install everything, defer `ug configure`
    st = await prov.ensure_ready()
    assert st["phase"] == "awaiting_bearer"
    comps = st["components"]
    assert comps["ug"]["ready"] and comps["databricks_cli"]["ready"]
    assert comps["claude"]["ready"] and comps["codex"]["ready"]
    assert comps["configured"]["ready"] is False
    assert comps["bearer"]["ready"] is False
    assert not any(" configure " in f" {c} " for c in runner.argv_strs())
    for binary in ("ug", "databricks", "claude", "codex"):
        assert (tmp_path / ".local" / "bin" / binary).is_file()
    # Plain claude/codex already have fallback configs pointing at ug auth-token
    assert (tmp_path / ".codex" / "config.toml").is_file()
    assert (tmp_path / ".claude" / "settings.json").is_file()

    npm_calls = [(a, e) for a, e in runner.calls if Path(a[0]).name == "npm"]
    assert [a[-1] for a, _ in npm_calls] == ["@anthropic-ai/claude-code", "@openai/codex"]
    for _argv, env in npm_calls:
        assert env["NPM_CONFIG_PREFIX"] == str(tmp_path / ".local")

    # First owner request records an OBO token -> configure retries automatically (no click)
    cache.update("obo-first-request")
    await prov.wait_idle()
    cfg = [(a, e) for a, e in runner.calls if len(a) > 1 and a[1] == "configure"]
    assert len(cfg) == 1
    argv, env = cfg[0]
    assert argv[argv.index("--agents") + 1] == "claude,codex"
    assert argv[argv.index("--model-location") + 1] == "system.ai"
    assert env["UG_SKIP_OS_SETTINGS"] == "1"
    assert env["NPM_CONFIG_PREFIX"] == str(tmp_path / ".local")
    assert "codaf.terminal.bearer_helper" in env["DATABRICKS_BEARER_COMMAND"]
    assert env["PATH"].split(os.pathsep)[0] == str(tmp_path / ".local" / "bin")
    for forbidden in FORBIDDEN_ENV:
        assert forbidden not in env
    assert "obo-first-request" not in " ".join(f"{k}={v}" for k, v in env.items())

    final = await prov.status()
    assert final["phase"] == "ready"
    assert final["configured"] is True
    assert final["error"] is None


async def test_skips_cli_download_and_npm_when_tools_already_present(tmp_path: Path) -> None:
    sys_dir = tmp_path / "sys"
    for b in ("databricks", "claude", "codex", "npm"):
        _exe(sys_dir / b)
    cache = OboTokenCache()
    cache.update("tok")
    runner = _Recorder(tmp_path)

    async def _must_not_install(**_kwargs: Any) -> Path:
        raise AssertionError("CLI already present; must not download")

    prov = _make(
        tmp_path, runner, cache=cache, search_path=str(sys_dir), cli_installer=_must_not_install
    )
    st = await prov.ensure_ready()
    assert st["phase"] == "ready"
    assert not any(Path(a[0]).name == "npm" for a, _ in runner.calls)
    assert st["components"]["databricks_cli"]["version"] == "1.31.0"


async def test_agent_fallback_used_when_npm_absent(tmp_path: Path) -> None:
    cache = OboTokenCache()
    cache.update("tok")
    runner = _Recorder(tmp_path)
    used: list[str] = []

    def _fallback(name: str) -> Any:
        async def _install(**kwargs: Any) -> Path:
            used.append(name)
            dest = kwargs["home_dir"] / ".local" / "bin" / name
            _exe(dest)
            return dest

        return _install

    prov = _make(
        tmp_path,
        runner,
        cache=cache,
        search_path=str(tmp_path / "empty"),
        agent_fallbacks={"claude": _fallback("claude"), "codex": _fallback("codex")},
    )
    st = await prov.ensure_ready()
    assert used == ["claude", "codex"]
    assert st["phase"] == "ready"


async def test_failure_reports_short_human_error_never_raw_stderr(tmp_path: Path) -> None:
    npm_dir = tmp_path / "sys"
    _exe(npm_dir / "npm")
    cache = OboTokenCache()
    cache.update("tok")
    runner = _Recorder(tmp_path, configure_rc=1)
    prov = _make(tmp_path, runner, cache=cache, search_path=str(npm_dir))
    try:
        await prov.ensure_ready()
    except RuntimeError as exc:
        assert "\n" not in str(exc)
    st = await prov.status()
    assert st["phase"] == "error"
    err = st["error"]
    assert err and "\n" not in err and len(err) <= 160
    assert "Traceback" not in err and "sudo" not in err
    assert st["last_error"] == err

    # Retry (WebAuthn-guarded setup endpoint path) recovers once configure works
    runner.configure_rc = 0
    st2 = await prov.ensure_ready()
    assert st2["phase"] == "ready"
    assert st2["error"] is None


async def test_kick_is_noop_while_running_and_survives_without_loop(tmp_path: Path) -> None:
    cache = OboTokenCache()
    runner = _Recorder(tmp_path)
    prov = _make(tmp_path, runner, cache=cache, search_path=str(tmp_path / "none"))
    t1 = prov.kick()
    t2 = prov.kick()
    assert t1 is not None and t1 is t2
    await prov.wait_idle()
    await asyncio.sleep(0)
    await prov.aclose()


async def test_bearer_arriving_mid_provisioning_is_not_lost(tmp_path: Path) -> None:
    """Bearer lands after the bearer check but while the boot task is still running."""
    cache = OboTokenCache()
    runner = _Recorder(tmp_path)
    gate = asyncio.Event()
    _exe(tmp_path / "sys" / "npm")
    prov = _make(tmp_path, runner, cache=cache, search_path=str(tmp_path / "sys"))
    probes = 0

    async def _probe() -> bool:
        nonlocal probes
        probes += 1
        if probes == 1:
            gate.set()  # boot sees "no bearer"...
            await asyncio.sleep(0.01)  # ...then the owner's first request lands mid-flight
            return False
        return cache.has_valid()

    prov._bearer_probe = _probe
    prov.kick()
    await asyncio.wait_for(gate.wait(), timeout=5)
    cache.update("obo-mid-flight")
    await asyncio.wait_for(prov.wait_idle(), timeout=5)
    assert (await prov.status())["configured"] is True


async def test_api_status_shape_and_session_creation_retries_deferred_configure(
    tmp_path: Path,
) -> None:
    import httpx

    from codaf.app import create_main_app
    from codaf.auth.middleware import issue_csrf_token
    from codaf.config import load_settings
    from codaf.protocols import FakeCredentialBroker, InMemoryWebAuthnStore
    from codaf.terminal.capacity import CapacityGuard
    from codaf.terminal.manager import PtySessionManager

    _exe(tmp_path / "sys" / "npm")
    cache = OboTokenCache()
    runner = _Recorder(tmp_path)
    prov = _make(tmp_path, runner, cache=cache, search_path=str(tmp_path / "sys"))
    await prov.ensure_ready()  # boot with no bearer -> awaiting_bearer
    assert (await prov.status())["phase"] == "awaiting_bearer"

    settings = load_settings(
        {"CODAF_DEV_MODE": "true", "CODAF_OWNER_USER": "owner-42", "CODAF_ENABLE_TERMINAL": "true"}
    )
    app = create_main_app(
        settings=settings, webauthn_store=InMemoryWebAuthnStore(), broker=FakeCredentialBroker()
    )
    app.state.obo_token_cache = cache
    app.state.ug_provisioner = prov
    mgr = PtySessionManager(
        capacity=CapacityGuard(max_sessions=2, memory_reader=lambda: None),
        extra_env_provider=prov.build_pty_env,
    )
    app.state.terminal_manager = mgr
    headers = {
        "X-Forwarded-User": "owner-42",
        "Origin": "http://localhost:8000",
        "X-CoDAF-CSRF": issue_csrf_token(settings.csrf_secret, settings.owner_user),
    }
    transport = httpx.ASGITransport(app=app, client=("203.0.113.5", 44444))
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost:8000") as client:
        st = (await client.get("/api/terminal/ug/status", headers=headers)).json()
        assert st["phase"] == "awaiting_bearer"
        assert st["components"]["claude"]["ready"] is True
        assert st["error"] is None

        # Opening a terminal carries the owner's OBO token -> deferred configure runs by itself
        res = await client.post(
            "/api/terminal/sessions",
            json={},
            headers={**headers, "X-Forwarded-Access-Token": "obo-from-browser"},
        )
        assert res.status_code == 200
        await asyncio.wait_for(prov.wait_idle(), timeout=5)
        st2 = (await client.get("/api/terminal/ug/status", headers=headers)).json()
        assert st2["phase"] == "ready"
        assert st2["components"]["configured"]["ready"] is True
        await mgr.close_session(res.json()["session_id"])


async def test_session_creation_kicks_pending_configure_when_broker_bearer_appears(
    tmp_path: Path,
) -> None:
    import httpx

    from codaf.app import create_main_app
    from codaf.auth.middleware import issue_csrf_token
    from codaf.config import load_settings
    from codaf.protocols import FakeCredentialBroker, InMemoryWebAuthnStore
    from codaf.terminal.capacity import CapacityGuard
    from codaf.terminal.manager import PtySessionManager

    _exe(tmp_path / "sys" / "npm")
    runner = _Recorder(tmp_path)
    prov = _make(tmp_path, runner, cache=OboTokenCache(), search_path=str(tmp_path / "sys"))
    broker_ready = False

    async def _probe() -> bool:
        return broker_ready

    prov._bearer_probe = _probe
    await prov.ensure_ready()
    assert (await prov.status())["phase"] == "awaiting_bearer"
    broker_ready = True  # e.g. owner finished device-code login; no OBO cache update

    settings = load_settings(
        {"CODAF_DEV_MODE": "true", "CODAF_OWNER_USER": "owner-42", "CODAF_ENABLE_TERMINAL": "true"}
    )
    app = create_main_app(
        settings=settings, webauthn_store=InMemoryWebAuthnStore(), broker=FakeCredentialBroker()
    )
    app.state.ug_provisioner = prov
    mgr = PtySessionManager(
        capacity=CapacityGuard(max_sessions=2, memory_reader=lambda: None),
        extra_env_provider=prov.build_pty_env,
    )
    app.state.terminal_manager = mgr
    headers = {
        "X-Forwarded-User": "owner-42",
        "Origin": "http://localhost:8000",
        "X-CoDAF-CSRF": issue_csrf_token(settings.csrf_secret, settings.owner_user),
    }
    transport = httpx.ASGITransport(app=app, client=("203.0.113.5", 44444))
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost:8000") as client:
        res = await client.post("/api/terminal/sessions", json={}, headers=headers)
        assert res.status_code == 200
        await asyncio.wait_for(prov.wait_idle(), timeout=5)
        assert (await prov.status())["phase"] == "ready"
        await mgr.close_session(res.json()["session_id"])


async def test_partial_install_failure_still_configures_when_bearer_arrives(
    tmp_path: Path,
) -> None:
    """Review #1: a failed codex install must not block the deferred ug configure."""
    _exe(tmp_path / "sys" / "npm")
    cache = OboTokenCache()
    runner = _Recorder(tmp_path, npm_rc=1)
    calls: list[str] = []

    async def _claude_ok(**kwargs: Any) -> Path:
        calls.append("claude")
        dest = kwargs["home_dir"] / ".local" / "bin" / "claude"
        _exe(dest)
        return dest

    async def _codex_boom(**_kwargs: Any) -> Path:
        calls.append("codex")
        raise OSError("disk full")  # review #5: non-ToolInstallError must not abort the run

    prov = _make(
        tmp_path, runner, cache=cache, search_path=str(tmp_path / "sys"),
        agent_fallbacks={"claude": _claude_ok, "codex": _codex_boom},
    )
    try:
        await prov.ensure_ready()
    except RuntimeError as exc:
        assert "Codex" in str(exc)
    assert (await prov.status())["phase"] == "error"

    cache.update("first-owner-request")
    await asyncio.wait_for(prov.wait_idle(), timeout=5)
    st = await prov.status()
    assert st["configured"] is True
    assert any(len(a) > 1 and a[1] == "configure" for a, _ in runner.calls)
    assert st["components"]["claude"]["ready"] is True


async def test_cancelled_runner_kills_its_child(tmp_path: Path) -> None:
    """Review #6: shutdown must not leave npm / ug configure running."""
    from codaf.terminal.ug_wiring import _default_runner

    pid_file = tmp_path / "pid"
    script = f"echo $$ > {pid_file}; exec sleep 30"
    task = asyncio.create_task(
        _default_runner(["/bin/sh", "-c", script], {"PATH": "/bin:/usr/bin"}, 60)
    )
    for _ in range(100):
        if pid_file.exists() and pid_file.read_text().strip():
            break
        await asyncio.sleep(0.02)
    pid = int(pid_file.read_text())
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass
    await asyncio.sleep(0.05)
    try:
        os.kill(pid, 0)
        alive = True
    except ProcessLookupError:
        alive = False
    assert alive is False
