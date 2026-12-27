"""Real-Chrome CUJ for zero-click Browser Terminal coding agents (#120).

Drives a real `UgTerminalProvisioner` (offline runner + installers) behind the live
DualListenerServer + Postgres 16.2 through provisioning -> ready -> error, and proves the
`claude` quick-launch chip runs plain `claude` inside a real PTY.
"""

from __future__ import annotations

import asyncio
import os
import threading
from pathlib import Path
from typing import Any

import psycopg
import pytest

from codaf.config import load_settings
from codaf.protocols import FakeCredentialBroker
from codaf.server import DualListenerServer
from codaf.terminal.bearer_sidecar import OboTokenCache
from codaf.terminal.manager import PtySessionManager
from codaf.terminal.ug_wiring import UgTerminalProvisioner
from cuj_matrix import THEMES, developer_view, views
from test_e2e_floor_cuj import (
    CHROME_PATH,
    FRONTEND_DIST,
    TERMINAL_HIDDEN,
    _assert_contained,
    _free_port,
)

# No route reaches the hidden terminal since S9 (#249): kept, not run (xfail, never a skip, so
# CODAF_REQUIRE_CHROME's "any skip fails" still holds for every CUJ that runs)
pytestmark = [
    pytest.mark.chrome,
    pytest.mark.terminal,
    pytest.mark.xfail(run=False, reason=TERMINAL_HIDDEN),
]

WS = "https://dbc-cuj-120.cloud.databricks.com"
VIEWS = [
    ("desktop", {"width": 1280, "height": 840}),
    ("iphone", {"width": 390, "height": 844}),
]
_NO_MID_TOKEN_WRAP_JS = """() => {
    const out = [];
    for (const el of document.querySelectorAll(
        '[data-testid="terminal-ug-bar"] .codaf-pill, [data-testid="terminal-ug-bar"] button,'
        + ' [data-testid="terminal-ug-bar"] .codaf-ug-component')) {
        const r = el.getBoundingClientRect();
        const lh = parseFloat(getComputedStyle(el).lineHeight) || 18;
        if (r.width > 0 && r.height > lh * 1.9 + 12) out.push((el.textContent || '').trim());
    }
    return out;
}"""


def _exe(path: Path, body: str = "#!/bin/sh\n") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    path.chmod(0o755)


class _GatedRunner:
    """Offline uv/npm/ug emulation; npm for codex blocks until released (provisioning state)."""

    def __init__(self, home: Path, gate: asyncio.Event, *, configure_rc: int = 0) -> None:
        self.home = home
        self.gate = gate
        self.configure_rc = configure_rc

    async def __call__(
        self, argv: list[str], env: dict[str, str], _timeout: float
    ) -> tuple[int, str, str]:
        name = Path(argv[0]).name
        if argv[-1] == "--version":
            return (0, "Databricks CLI v1.31.0" if name == "databricks" else "0.2.5", "")
        if name == "npm":
            binary = {"@anthropic-ai/claude-code": "claude", "@openai/codex": "codex"}[argv[-1]]
            if binary == "codex":
                await self.gate.wait()
            _exe(
                Path(env["NPM_CONFIG_PREFIX"]) / "bin" / binary,
                f"#!/bin/sh\necho CODAF_FAKE_{binary.upper()}_OK\n",
            )
            return (0, "", "")
        if len(argv) > 1 and argv[1] == "configure":
            if self.configure_rc:
                return (1, "", "sh: 1: sudo: not found\ncurl: (23) Failed writing body\n" * 8)
            return (0, "Configured", "")
        return (0, "", "")


def _provisioner(home: Path, runner: _GatedRunner, cache: OboTokenCache, sys_dir: Path) -> Any:
    _exe(home / ".local" / "bin" / "ug")
    _exe(sys_dir / "npm")

    async def _cli(**kwargs: Any) -> Path:
        dest = kwargs["home_dir"] / ".local" / "bin" / "databricks"
        _exe(dest)
        return dest

    return UgTerminalProvisioner(
        workspace_host=WS,
        home_dir=home,
        obo_cache=cache,
        search_path=f"{sys_dir}{os.pathsep}/usr/bin{os.pathsep}/bin",
        runner=runner,
        cli_installer=_cli,
        agent_fallbacks={},
        auto_provision=True,
    )


def test_terminal_agents_bar_provisioning_ready_error_in_real_chrome(
    pg_dsn: str, tmp_path: Path
) -> None:
    from playwright.sync_api import sync_playwright

    from codaf.db.migrations import run_migrations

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
                    "CODAF_DEVELOPER_MODE": "true",
                    "CODAF_OWNER_USER": "owner-42",
                    "CODAF_APP_HOST": f"127.0.0.1:{port}",
                    "CODAF_ALLOWED_ORIGINS": f"http://127.0.0.1:{port}",
                    "CODAF_PORT": str(port),
                    "CODAF_PATH_A_SOCKET": str(tmp_path / "sock" / "a.sock"),
                    "CODAF_ENABLE_TERMINAL": "true",
                }
            )
            srv = DualListenerServer(
                settings=settings,
                broker=FakeCredentialBroker(state="RUNNING", remaining_ttl_seconds=22000),
            )
            gate = asyncio.Event()
            cache = OboTokenCache()
            cache.update("cuj-fake-obo")  # bearer present -> configure runs once codex lands
            prov = _provisioner(
                tmp_path / "home", _GatedRunner(tmp_path / "home", gate), cache, tmp_path / "sys"
            )
            srv.main_app.state.db_conn = conn
            srv.path_a_app.state.db_conn = conn
            srv.main_app.state.frontend_dist_dir = FRONTEND_DIST
            srv.main_app.state.obo_token_cache = cache
            srv.main_app.state.ug_provisioner = prov
            srv.main_app.state.terminal_manager = PtySessionManager(
                extra_env_provider=prov.build_pty_env
            )
            holder.update(loop=asyncio.get_running_loop(), gate=gate, srv=srv, cache=cache)
            prov.kick()
            task = asyncio.create_task(srv.serve())
            await asyncio.wait_for(srv.ready.wait(), timeout=5.0)
            started.set()
            await task

    thread = threading.Thread(target=lambda: asyncio.run(_serve()), daemon=True)
    thread.start()
    assert started.wait(timeout=15.0)

    def _on_loop(fn: Any) -> None:
        holder["loop"].call_soon_threadsafe(fn)

    console_errors: list[str] = []
    page_errors: list[str] = []
    base = f"http://127.0.0.1:{port}/#/terminal"
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(
                executable_path=CHROME_PATH, headless=True, args=["--no-sandbox"]
            )

            def _shoot(state: str, *, open_tab: bool = False) -> None:
                for view, viewport in views(VIEWS):
                    for theme in THEMES:
                        ctx = browser.new_context(viewport=viewport, device_scale_factor=2)
                        developer_view(ctx)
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
                        bar = page.locator('[data-testid="terminal-ug-bar"]')
                        bar.wait_for()
                        page.wait_for_function(
                            "(s) => document.querySelector('[data-testid=\"terminal-ug-bar\"]')"
                            "?.dataset.phase === s",
                            arg=state,
                        )
                        assert page.evaluate("() => document.documentElement.dataset.theme") == (
                            theme
                        )
                        if open_tab and view == "desktop" and theme == "light":
                            page.get_by_role("button", name="New Terminal Tab").click()
                            page.wait_for_selector('[data-testid="terminal-ws-status"]')
                            page.wait_for_function(
                                "() => document.querySelector("
                                "'[data-testid=\"terminal-ws-status\"]')"
                                "?.textContent.startsWith('Connected')"
                            )
                            page.get_by_role("button", name="Launch claude").first.click()
                            page.wait_for_function(
                                "() => (document.querySelector("
                                "'[data-testid=\"terminal-output\"]')?.textContent || '')"
                                ".includes('CODAF_FAKE_CLAUDE_OK')"
                            )
                        _assert_contained(page, f"terminal bar {state} {view} {theme}")
                        assert page.evaluate(_NO_MID_TOKEN_WRAP_JS) == [], (
                            f"wrapped controls in {state} {view} {theme}"
                        )
                        page.locator('section[aria-label="Browser Terminal"]').screenshot(
                            path=str(shots / f"120-{state}-{view}-{theme}.png")
                        )
                        ctx.close()

            # 1. Provisioning: codex install is in flight
            _shoot("provisioning")
            # 2. Ready: release codex -> ug configure -> Ready; chip runs plain `claude` in a PTY
            _on_loop(holder["gate"].set)
            _shoot("ready", open_tab=True)

            # 3. Error: a failing `ug configure` surfaces one short line + Retry
            err_home = tmp_path / "err-home"
            gate_open = asyncio.Event()
            gate_open.set()
            err_prov = _provisioner(
                err_home,
                _GatedRunner(err_home, gate_open, configure_rc=1),
                holder["cache"],
                tmp_path / "sys2",
            )

            def _swap() -> None:
                holder["srv"].main_app.state.ug_provisioner = err_prov
                err_prov.kick()

            _on_loop(_swap)
            _shoot("error")

            # 4. Awaiting bearer: everything installed, no owner session yet -> Connect now
            wait_home = tmp_path / "wait-home"
            wait_prov = _provisioner(
                wait_home, _GatedRunner(wait_home, gate_open), OboTokenCache(), tmp_path / "sys3"
            )

            def _swap_wait() -> None:
                holder["srv"].main_app.state.ug_provisioner = wait_prov
                wait_prov.kick()

            _on_loop(_swap_wait)
            _shoot("awaiting_bearer")
            browser.close()

        assert page_errors == []
        assert console_errors == []
        err = asyncio.run_coroutine_threadsafe(err_prov.status(), holder["loop"]).result(10)
        assert err["phase"] == "error"
        assert "sudo" not in err["error"] and "\n" not in err["error"]
    finally:
        srv = holder.get("srv")
        loop = holder.get("loop")
        if srv is not None and loop is not None:
            mgr: PtySessionManager = srv.main_app.state.terminal_manager

            async def _close_ptys() -> None:
                for sess in mgr.list_sessions():
                    await mgr.close_session(sess["session_id"])

            asyncio.run_coroutine_threadsafe(_close_ptys(), loop).result(10)
            loop.call_soon_threadsafe(srv.request_shutdown)
        thread.join(timeout=5.0)
