"""Real-Chrome CUJ: one truthful Browser Terminal readiness signal (#126) and the disabled
terminal + friendly setup errors (#128). FAKE tokens only, offline installers.

A real `UgTerminalProvisioner` (fake runner / installers, a real `TerminalBearerSource` seam)
sits behind the live DualListenerServer + Postgres 16.2. Each scenario is swapped in on the server
loop, then real headless Chrome checks the pill, auth line and the topology's Unity Gateway node
agree, at 1280x840 and 390x844, light and dark.
"""

from __future__ import annotations

import asyncio
import dataclasses
import os
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import psycopg
import pytest

from codaf.config import load_settings
from codaf.db.webauthn_store import PostgresWebAuthnStore
from codaf.protocols import FakeCredentialBroker
from codaf.server import DualListenerServer
from codaf.terminal.bearer_source import Bearer, TerminalBearerSource
from codaf.terminal.tool_install import ToolInstallError
from codaf.terminal.ug_wiring import UgTerminalProvisioner
from cuj_matrix import THEMES, views
from test_e2e_playwright_cuj import (
    CHROME_PATH,
    FRONTEND_DIST,
    _assert_contained,
    _free_port,
)

pytestmark = [pytest.mark.chrome, pytest.mark.terminal]

WS = "https://dbc-cuj-126.cloud.databricks.com"
VIEWS = [
    ("desktop", {"width": 1280, "height": 840}),
    ("iphone", {"width": 390, "height": 844}),
]
BAR = '[data-testid="terminal-ug-bar"]'
# Every token that must never be split across lines (#126: "ai-gateway" wrapped on iPhone).
_SPLIT_TOKENS_JS = """() => {
    const out = [];
    const sel = '.codaf-ug-scope, .codaf-pill, .codaf-ug-auth-badge, '
        + '[data-testid="terminal-ug-bar"] button';
    for (const el of document.querySelectorAll(sel)) {
        if (el.getClientRects().length === 0) continue;
        const range = document.createRange();
        range.selectNodeContents(el);
        const tops = new Set([...range.getClientRects()].map((r) => Math.round(r.top)));
        const words = (el.textContent || '').trim().split(/\\s+/).length;
        if (el.classList.contains('codaf-ug-scope') && tops.size > 1) out.push(el.textContent);
        else if (words === 1 && tops.size > 1) out.push(el.textContent);
    }
    return out;
}"""


def _exe(path: Path, body: str = "#!/bin/sh\n") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    path.chmod(0o755)


class _Switch:
    def __init__(self, serving: bool = True) -> None:
        self.serving = serving

    async def __call__(self) -> Bearer | None:
        if not self.serving:
            return None
        return Bearer(token="fake-cuj-126", expires_on=2_000_000_000, origin="obo")


class _Runner:
    def __init__(self, *, uv_missing: bool = False, uv_stderr: str = "") -> None:
        self.uv_missing = uv_missing
        self.uv_stderr = uv_stderr

    async def __call__(
        self, argv: list[str], env: dict[str, str], _timeout: float
    ) -> tuple[int, str, str]:
        name = Path(argv[0]).name
        if name == "uv":
            if self.uv_missing:
                raise FileNotFoundError(2, "No such file or directory", "uv")
            if self.uv_stderr:
                return (2, "", self.uv_stderr)
        if argv[-1] == "--version":
            return (0, "Databricks CLI v1.31.0" if name == "databricks" else "0.2.5", "")
        return (0, "Configured", "")


def _fail_with(exc: BaseException) -> Any:
    async def _install(**_kwargs: Any) -> Path:
        raise exc

    return _install


def _chained(outer: Exception, inner: Exception) -> Exception:
    try:
        raise outer from inner
    except Exception as exc:  # noqa: BLE001 - a real __cause__ chain
        return exc


def _scenario(
    root: Path,
    name: str,
    *,
    agents: tuple[str, ...] = ("claude", "codex"),
    ug: bool = True,
    cli: bool = True,
    configured: bool = True,
    serving: bool = True,
    runner: _Runner | None = None,
    cli_installer: Any = None,
    agent_fallbacks: dict[str, Any] | None = None,
) -> UgTerminalProvisioner:
    home = root / name / "home"
    sys_dir = root / name / "sys"
    sys_dir.mkdir(parents=True, exist_ok=True)
    if ug:
        _exe(home / ".local" / "bin" / "ug")
    if cli:
        _exe(sys_dir / "databricks")
    for agent in agents:
        _exe(sys_dir / agent)
    switch = _Switch(serving)
    seam = TerminalBearerSource(switch)
    prov = UgTerminalProvisioner(
        workspace_host=WS,
        home_dir=home,
        metadata_service_url="http://127.0.0.1:9/cuj-126",
        bearer_source=seam,
        uv_bin="uv",
        search_path=f"{sys_dir}{os.pathsep}/usr/bin{os.pathsep}/bin",
        runner=runner or _Runner(),
        cli_installer=cli_installer,
        agent_fallbacks=agent_fallbacks if agent_fallbacks is not None else {},
        bearer_probe=lambda: _has(seam),
    )
    prov._configured = configured
    return prov


async def _has(seam: TerminalBearerSource) -> bool:
    return (await seam()) is not None


def test_terminal_truthful_readiness_and_disabled_in_real_chrome(
    pg_dsn: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from playwright.sync_api import sync_playwright

    from codaf.db.migrations import run_migrations

    monkeypatch.setenv("HOME", str(tmp_path / "home"))  # never the developer's ~/.databrickscfg
    port = _free_port()
    shots = Path(os.environ.get("CODAF_CUJ_SCREENSHOT_DIR", str(tmp_path / "shots")))
    shots.mkdir(parents=True, exist_ok=True)
    started = threading.Event()
    holder: dict[str, Any] = {}

    async def _serve() -> None:
        async with await psycopg.AsyncConnection.connect(pg_dsn, autocommit=True) as conn:
            await conn.execute("DROP SCHEMA IF EXISTS codaf CASCADE")
            await run_migrations(conn)
            settings = load_settings(
                {
                    "CODAF_DEV_MODE": "true",
                    "CODAF_OWNER_USER": "owner-126",
                    "CODAF_APP_HOST": f"127.0.0.1:{port}",
                    "CODAF_ALLOWED_ORIGINS": f"http://127.0.0.1:{port}",
                    "CODAF_PORT": str(port),
                    "CODAF_PATH_A_SOCKET": str(tmp_path / "sock" / "a.sock"),
                    "CODAF_ENABLE_TERMINAL": "true",
                }
            )
            srv = DualListenerServer(
                settings=settings,
                webauthn_store=PostgresWebAuthnStore(conn),
                broker=FakeCredentialBroker(state="RUNNING", remaining_ttl_seconds=22000),
            )
            srv.main_app.state.db_conn = conn
            srv.path_a_app.state.db_conn = conn
            srv.main_app.state.frontend_dist_dir = FRONTEND_DIST
            holder.update(loop=asyncio.get_running_loop(), srv=srv, settings=settings)
            task = asyncio.create_task(srv.serve())
            await asyncio.wait_for(srv.ready.wait(), timeout=5.0)
            started.set()
            await task

    thread = threading.Thread(target=lambda: asyncio.run(_serve()), daemon=True)
    thread.start()
    assert started.wait(timeout=15.0)

    def _on_loop(fn: Callable[[], Any]) -> Any:
        async def _run() -> Any:
            out = fn()
            if asyncio.iscoroutine(out):
                out = await out
            return out

        return asyncio.run_coroutine_threadsafe(_run(), holder["loop"]).result(10)

    def _use(prov: UgTerminalProvisioner, *, enabled: bool = True) -> None:
        def _swap() -> None:
            app = holder["srv"].main_app
            app.state.settings = dataclasses.replace(holder["settings"], enable_terminal=enabled)
            app.state.ug_provisioner = prov

        _on_loop(_swap)

    async def _settle(prov: UgTerminalProvisioner) -> None:
        if prov.kick() is not None:
            await prov.wait_idle()

    console_errors: list[str] = []
    page_errors: list[str] = []
    seen: dict[str, dict[str, str]] = {}
    base = f"http://127.0.0.1:{port}/#/terminal"
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(
                executable_path=CHROME_PATH, headless=True, args=["--no-sandbox"]
            )

            def _shoot(name: str, phase: str, *, topology: bool = False) -> None:
                for view, viewport in views(VIEWS):
                    for theme in THEMES:
                        ctx = browser.new_context(viewport=viewport, device_scale_factor=2)
                        ctx.add_init_script(
                            f"window.localStorage.setItem('codaf-theme', '{theme}')"
                        )
                        page = ctx.new_page()
                        page.on(
                            "console",
                            lambda m: console_errors.append(m.text)
                            if m.type == "error"
                            else None,
                        )
                        page.on("pageerror", lambda e: page_errors.append(str(e)))
                        page.goto(base, wait_until="networkidle")
                        if phase == "disabled":
                            page.get_by_test_id("terminal-disabled").wait_for()
                        else:
                            page.wait_for_function(
                                "(s) => document.querySelector('[data-testid=\"terminal-ug-bar\"]')"
                                "?.dataset.phase === s",
                                arg=phase,
                            )
                        where = f"{name} {view} {theme}"
                        _assert_contained(page, where)
                        assert page.evaluate(_SPLIT_TOKENS_JS) == [], f"mid-token wrap in {where}"
                        text = page.locator('section[aria-label="Browser Terminal"]').inner_text()
                        assert "[Errno" not in text and "Traceback" not in text, where
                        gateway = page.evaluate(
                            "() => [...document.querySelectorAll('.codaf-fabric-label')]"
                            ".find((e) => (e.textContent || '').includes('Unity Gateway'))"
                            "?.querySelector('.codaf-fabric-label-detail')?.textContent ?? null"
                        )
                        seen[where] = {
                            "pill": page.locator('[data-testid="terminal-ug-status-pill"]')
                            .all_inner_texts()[0]
                            if phase != "disabled"
                            else "",
                            "text": text,
                            "gateway": gateway or "",
                        }
                        page.locator('section[aria-label="Browser Terminal"]').screenshot(
                            path=str(shots / f"126-{name}-{view}-{theme}.png")
                        )
                        if topology:
                            page.get_by_test_id("factory-topology").screenshot(
                                path=str(shots / f"126-topology-{name}-{view}-{theme}.png")
                            )
                        ctx.close()

            root = tmp_path / "scenarios"
            # 1. Ready: the selected mode (OBO) serves a bearer
            _use(_scenario(root, "ready"))
            _shoot("ready", "ready", topology=True)
            # 2. Configured, but no bearer served: never Ready beside "Waiting"
            _use(_scenario(root, "waiting", serving=False))
            _shoot("waiting", "awaiting_session", topology=True)
            # 3. Nothing set up yet: the gateway node says so
            _use(_scenario(root, "no-agents", agents=(), configured=False))
            _shoot("no-agents", "idle", topology=True)
            # 4. Terminal disabled (Marketplace default): one line, no dead buttons
            _use(_scenario(root, "disabled"), enabled=False)
            _shoot("disabled", "disabled", topology=True)

            # 5. Each friendly setup error (raw errno / stderr only in the server log)
            tls = _chained(
                ToolInstallError("Download failed (ConnectError)"),
                httpx.ConnectError("[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed"),
            )
            net = _chained(
                ToolInstallError("Download failed (ConnectError)"),
                httpx.ConnectError("[Errno -2] Name or service not known"),
            )
            bad_sum = ToolInstallError("databricks_cli.zip: checksum mismatch (download rejected)")
            errors = {
                "err-uv": _scenario(root, "err-uv", ug=False, runner=_Runner(uv_missing=True)),
                "err-npm": _scenario(
                    root,
                    "err-npm",
                    agents=(),
                    configured=False,
                    agent_fallbacks={
                        "claude": _fail_with(ToolInstallError("Claude Code: bad version")),
                        "codex": _fail_with(ToolInstallError("Codex: missing bin/codex")),
                    },
                ),
                "err-tls": _scenario(
                    root, "err-tls", cli=False, configured=False, cli_installer=_fail_with(tls)
                ),
                "err-network": _scenario(
                    root, "err-network", cli=False, configured=False, cli_installer=_fail_with(net)
                ),
                "err-checksum": _scenario(
                    root,
                    "err-checksum",
                    cli=False,
                    configured=False,
                    cli_installer=_fail_with(bad_sum),
                ),
            }
            for name, prov in errors.items():
                _use(prov)
                _on_loop(lambda prov=prov: _settle(prov))
                _shoot(name, "error")
            browser.close()

        assert page_errors == []
        assert console_errors == []
        for where, got in seen.items():
            name = where.split(" ")[0]
            expect = {
                "ready": ("Ready · system.ai", "databricks runs as you", "Ready · system.ai"),
                "waiting": ("Waiting for your session", "Waiting for your session", "Waiting"),
            }.get(name)
            if expect:
                pill, line, gateway = expect
                assert got["pill"] == pill, (where, got)
                assert line in got["text"], (where, got)
                assert got["gateway"].startswith(gateway) or not got["gateway"], (where, got)
                assert ("Ready" in got["text"]) == (name == "ready"), (where, got)
        disabled = seen["disabled desktop light"]["text"]
        assert "enable_terminal" in disabled and "New Terminal Tab" not in disabled
        assert seen["disabled desktop light"]["gateway"] == "Terminal off"
        assert seen["ready desktop light"]["gateway"] == "Ready · system.ai"
        assert seen["no-agents desktop light"]["gateway"] == "Coding agents not set up"
        for name, needle in {
            "err-uv": "uv isn't installed",
            "err-npm": "npm",
            "err-tls": "TLS",
            "err-network": "network",
            "err-checksum": "checksum",
        }.items():
            assert needle in seen[f"{name} desktop light"]["text"], name
    finally:
        srv = holder.get("srv")
        loop = holder.get("loop")
        if srv is not None and loop is not None:
            loop.call_soon_threadsafe(srv.request_shutdown)
        thread.join(timeout=5.0)
