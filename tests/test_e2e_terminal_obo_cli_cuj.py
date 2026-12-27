"""Real-Chrome CUJ for the Browser Terminal OBO auth indicator + `databricks` chip (#121).

Live DualListenerServer + Postgres 16.2 + a real `TerminalMetadataService` backed by a FAKE
bearer. Clicking the `databricks current-user me` chip runs the CLI inside a real PTY; when a
real Databricks CLI binary is available it authenticates via metadata-service against a local
mock workspace that records the Authorization header.
"""

from __future__ import annotations

import asyncio
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import psycopg
import pytest

from codaf.config import load_settings
from codaf.protocols import FakeCredentialBroker
from codaf.server import DualListenerServer
from codaf.terminal.bearer_sidecar import OboTokenCache
from codaf.terminal.bearer_source import TerminalBearerSource, obo_bearer_source
from codaf.terminal.manager import PtySessionManager
from codaf.terminal.metadata_service import TerminalMetadataService
from codaf.terminal.ug_wiring import UgTerminalProvisioner
from cuj_matrix import THEMES, developer_view, views
from test_e2e_floor_cuj import (
    CHROME_PATH,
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

FAKE = "fake-obo-cuj-121"
VIEWS = [
    ("desktop", {"width": 1280, "height": 840}),
    ("iphone", {"width": 390, "height": 844}),
]


def _real_cli() -> str | None:
    """A genuine Databricks CLI binary, opted in via CODAF_CUJ_DATABRICKS_CLI.

    Never auto-discovered from PATH: dev hosts can ship wrapper scripts that inject their own
    credentials (an Arca's /usr/local/bin/databricks execs `dbexec`). Only an ELF binary counts.
    """
    cand = os.environ.get("CODAF_CUJ_DATABRICKS_CLI", "").strip()
    if not cand or not Path(cand).is_file() or not os.access(cand, os.X_OK):
        return None
    with open(cand, "rb") as fh:
        return cand if fh.read(4) == b"\x7fELF" else None


class _MockWorkspace(BaseHTTPRequestHandler):
    seen: list[tuple[str, str | None]] = []

    def do_GET(self) -> None:  # noqa: N802
        _MockWorkspace.seen.append((self.path, self.headers.get("Authorization")))
        if self.path.startswith("/api/2.0/preview/scim/v2/Me"):
            body = json.dumps({"id": "42", "userName": "cuj-owner@example.com"}).encode()
            self.send_response(200)
        else:
            body = b'{"error_code":"NOT_FOUND"}'
            self.send_response(404)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_a: Any) -> None:
        return


def _exe(path: Path, body: str = "#!/bin/sh\n") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    path.chmod(0o755)


def test_terminal_obo_badge_and_databricks_chip_in_real_chrome(
    pg_dsn: str, tmp_path: Path
) -> None:
    from playwright.sync_api import sync_playwright

    from codaf.db.migrations import run_migrations

    mock = ThreadingHTTPServer(("127.0.0.1", 0), _MockWorkspace)
    threading.Thread(target=mock.serve_forever, daemon=True).start()
    ws = f"http://127.0.0.1:{mock.server_address[1]}"
    home = tmp_path / "home"
    real_cli = _real_cli()
    for name in ("ug", "claude", "codex"):
        _exe(home / ".local" / "bin" / name)
    if real_cli:
        (home / ".local" / "bin" / "databricks").symlink_to(real_cli)
    else:
        _exe(home / ".local" / "bin" / "databricks", "#!/bin/sh\necho CODAF_FAKE_DATABRICKS_OK\n")

    port = _free_port()
    shots = Path(os.environ.get("CODAF_CUJ_SCREENSHOT_DIR", str(tmp_path / "shots")))
    shots.mkdir(parents=True, exist_ok=True)
    started = threading.Event()
    holder: dict[str, Any] = {}

    async def _runner(argv: list[str], _env: dict[str, str], _t: float) -> tuple[int, str, str]:
        if argv[-1] == "--version":
            return (0, "Databricks CLI v1.31.0", "")
        return (0, "", "")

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
                broker=FakeCredentialBroker(state="UNAUTHENTICATED"),
            )
            cache = OboTokenCache()
            cache.update(FAKE)
            seam = TerminalBearerSource(obo_bearer_source(cache, None))
            md = TerminalMetadataService(workspace_host=ws, bearer_source=seam)
            md_url = await md.start()

            async def _probe() -> bool:
                return (await seam()) is not None

            prov = UgTerminalProvisioner(
                workspace_host=ws,
                home_dir=home,
                metadata_service_url=md_url,
                bearer_source=seam,
                search_path="/usr/bin:/bin",
                runner=_runner,
                agent_fallbacks={},
                bearer_probe=_probe,
            )
            await prov.ensure_ready()
            srv.main_app.state.db_conn = conn
            srv.path_a_app.state.db_conn = conn
            srv.main_app.state.frontend_dist_dir = Path(__file__).resolve().parents[1] / (
                "frontend/dist"
            )
            srv.main_app.state.ug_provisioner = prov
            srv.main_app.state.terminal_manager = PtySessionManager(
                extra_env_provider=prov.build_pty_env
            )
            holder.update(loop=asyncio.get_running_loop(), srv=srv, cache=cache)
            task = asyncio.create_task(srv.serve())
            await asyncio.wait_for(srv.ready.wait(), timeout=5.0)
            started.set()
            try:
                await task
            finally:
                await md.aclose()

    thread = threading.Thread(target=lambda: asyncio.run(_serve()), daemon=True)
    thread.start()
    assert started.wait(timeout=15.0)

    console_errors: list[str] = []
    page_errors: list[str] = []
    base = f"http://127.0.0.1:{port}/#/terminal"
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(
                executable_path=CHROME_PATH, headless=True, args=["--no-sandbox"]
            )

            def _shoot(state: str, *, run_chip: bool = False) -> None:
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
                        badge = page.locator('[data-testid="terminal-auth-mode"]')
                        badge.wait_for()
                        page.wait_for_function(
                            "(s) => document.querySelector('[data-testid=\"terminal-auth-mode\"]')"
                            "?.dataset.state === s",
                            arg=state,
                        )
                        title = badge.get_attribute("title") or ""
                        assert title and ("files" in title or state == "conflict")
                        chip = page.get_by_role("button", name="Run databricks current-user me")
                        assert chip.count() == (0 if state == "pending" else 1)
                        if run_chip and view == "desktop" and theme == "light":
                            chip.click()
                            marker = "cuj-owner@example.com" if real_cli else (
                                "CODAF_FAKE_DATABRICKS_OK"
                            )
                            out_loc = page.locator('[data-testid="terminal-output"]')
                            try:
                                page.wait_for_function(
                                    "(m) => (document.querySelector("
                                    "'[data-testid=\"terminal-output\"]')?.textContent || '')"
                                    ".includes(m)",
                                    arg=marker,
                                    timeout=30000,
                                )
                            except Exception as exc:
                                head = (out_loc.text_content() or "")[:700]
                                raise AssertionError(
                                    f"chip output never showed {marker}: {head}"
                                ) from exc
                            assert FAKE not in (out_loc.text_content() or "")
                        _assert_contained(page, f"terminal obo {state} {view} {theme}")
                        page.locator('[data-testid="terminal-ug-bar"]').screenshot(
                            path=str(shots / f"121-{state}-{view}-{theme}.png")
                        )
                        ctx.close()

            _shoot("ready", run_chip=True)
            holder["loop"].call_soon_threadsafe(holder["cache"].clear)
            _shoot("pending")
            # A CLI default profile outranks the env wiring: the badge says so, calmly.
            holder["loop"].call_soon_threadsafe(holder["cache"].update, FAKE)
            (home / ".databrickscfg").write_text(
                "[__settings__]\ndefault_profile = mine\n\n[mine]\nhost = https://x\n"
            )
            _shoot("conflict")
            browser.close()

        assert page_errors == []
        assert console_errors == []
        if real_cli:
            me = [a for path, a in _MockWorkspace.seen if path.startswith("/api/2.0/preview/scim")]
            assert me and all(a == f"Bearer {FAKE}" for a in me)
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
        mock.shutdown()
