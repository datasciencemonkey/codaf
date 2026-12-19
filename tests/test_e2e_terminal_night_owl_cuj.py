"""Real-Chrome CUJ for the Night Owl terminal knob (#122). FAKE tokens only, no real workspace.

The real runtime (`bootstrap_runtime`) loads the real plugin from `extras/codaf_night_owl` via
`CODAF_AUTH_PLUGIN_PATHS`, talks to a loopback mock IdP + workspace (device-code + token
endpoints issuing short-lived fake tokens; SCIM `Me` recording `Authorization`), and real headless
Chrome drives the toggle: OFF -> device code -> approve -> ACTIVE (rotating unattended) ->
IdP revokes -> PAUSED_AUTH -> declined re-login (error line) -> re-login -> OBO -> Forget.
"""

from __future__ import annotations

import asyncio
import os
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

import psycopg
import pytest

from codaf.config import load_settings
from codaf.runtime import bootstrap_runtime
from codaf.server import DualListenerServer
from night_owl_idp import MockIdP, serve_http
from test_e2e_playwright_cuj import (
    CHROME_PATH,
    _assert_contained,
    _free_port,
    _has_playwright_and_chrome,
)

REPO = Path(__file__).resolve().parents[1]
PLUGIN_PROJECT = REPO / "extras" / "codaf_night_owl"
VIEWS = [
    ("desktop", {"width": 1280, "height": 840}),
    ("iphone", {"width": 390, "height": 844}),
]
KNOB = '[data-testid="terminal-auth-knob"]'


def _helper_bearer(env: dict[str, str]) -> str:
    """Run the PTY's exact DATABRICKS_BEARER_COMMAND (ug/claude/codex path) with env -i."""
    clean = {k: env[k] for k in ("HOME", "PATH", "CODAF_BEARER_SOCKET")}
    out = subprocess.run(  # noqa: S603
        ["/usr/bin/env", "-i", *[f"{k}={v}" for k, v in clean.items()], "/bin/sh", "-c",
         env["DATABRICKS_BEARER_COMMAND"]],
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    return out.stdout.strip() if out.returncode == 0 else f"ERR:{out.stderr.strip()[:200]}"


@pytest.mark.skipif(
    not _has_playwright_and_chrome(),
    reason="Playwright, google-chrome, or built frontend/dist not available in this environment",
)
def test_night_owl_knob_device_code_rotation_pause_and_off_in_real_chrome(
    pg_dsn: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # #138: the secure-code provider now owns the broker slot and keeps its session in its own
    # row, which the legacy Night Owl device client does not write. This CUJ covers the legacy
    # plugin on the legacy broker, so stub the provider out (Night Owl is retired by PartyFact).
    from playwright.sync_api import sync_playwright

    import codaf.auth.secure_code as secure_code
    import codaf.runtime as runtime

    monkeypatch.setattr(runtime, "COMPONENTS", runtime.build_component_registry())
    monkeypatch.setattr(secure_code, "register_components", lambda registry: None)
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))  # never the developer's real ~/.databrickscfg
    monkeypatch.delenv("CODAF_AUTO_INSTALL_UG", raising=False)
    idp = MockIdP(access_ttl=90, pending_polls=10**6)
    port = _free_port()
    shots = Path(os.environ.get("CODAF_CUJ_SCREENSHOT_DIR", str(tmp_path / "shots")))
    shots.mkdir(parents=True, exist_ok=True)
    started = threading.Event()
    holder: dict[str, Any] = {}

    with serve_http(idp) as ws:

        async def _serve() -> None:
            async with await psycopg.AsyncConnection.connect(pg_dsn, autocommit=True) as prep:
                await prep.execute("DROP SCHEMA IF EXISTS codaf CASCADE")
            settings = load_settings(
                {
                    "CODAF_DEV_MODE": "true",
                    "CODAF_OWNER_USER": "owner-122",
                    "CODAF_APP_HOST": f"127.0.0.1:{port}",
                    "CODAF_ALLOWED_ORIGINS": f"http://127.0.0.1:{port}",
                    "CODAF_PORT": str(port),
                    "CODAF_PATH_A_SOCKET": str(tmp_path / "sock" / "a.sock"),
                    "CODAF_ENABLE_TERMINAL": "true",
                    "CODAF_BUILD_VARIANT": "dev",
                    "CODAF_AUTH_PLUGIN_PATHS": str(PLUGIN_PROJECT),
                    "CODAF_ENABLE_OFFLINE_OAUTH": "true",
                    "CODAF_OAUTH_CLIENT_ID": "codaf-cuj-oauth-app",
                }
            )
            async with bootstrap_runtime(
                settings, dsn=pg_dsn, workspace_host=ws, cred_key="v1:cuj-122-key"
            ) as rt:
                srv = DualListenerServer(
                    settings=settings, webauthn_store=rt.webauthn_store, broker=rt.broker
                )
                rt.attach_to(srv.main_app, srv.path_a_app)
                srv.main_app.state.frontend_dist_dir = REPO / "frontend" / "dist"
                holder.update(loop=asyncio.get_running_loop(), srv=srv, rt=rt)
                task = asyncio.create_task(srv.serve())
                await asyncio.wait_for(srv.ready.wait(), timeout=5.0)
                started.set()
                await task

        thread = threading.Thread(target=lambda: asyncio.run(_serve()), daemon=True)
        thread.start()
        assert started.wait(timeout=20.0)
        rt = holder["rt"]
        assert rt.terminal_auth_modes is not None and rt.terminal_auth_modes.has_modes
        pty_env = rt.ug_provisioner.build_pty_env()

        console_errors: list[str] = []
        page_errors: list[str] = []
        base = f"http://127.0.0.1:{port}/#/terminal"
        try:
            with sync_playwright() as p:
                browser = p.chromium.launch(
                    executable_path=CHROME_PATH, headless=True, args=["--no-sandbox"]
                )

                def _open(view: str, theme: str) -> Any:
                    viewport = dict(VIEWS)[view]
                    ctx = browser.new_context(viewport=viewport, device_scale_factor=2)
                    ctx.add_init_script(f"window.localStorage.setItem('codaf-theme', '{theme}')")
                    page = ctx.new_page()
                    page.on(
                        "console",
                        lambda m: console_errors.append(m.text) if m.type == "error" else None,
                    )
                    page.on("pageerror", lambda e: page_errors.append(str(e)))
                    page.goto(base, wait_until="networkidle")
                    page.locator(KNOB).wait_for()
                    return ctx, page

                def _wait_state(page: Any, state: str, timeout: int = 20000) -> None:
                    page.wait_for_function(
                        "(s) => document.querySelector('[data-testid=\"terminal-auth-knob\"]')"
                        "?.dataset.state === s",
                        arg=state,
                        timeout=timeout,
                    )

                def _shoot(name: str, state: str) -> None:
                    for view, _ in VIEWS:
                        for theme in ("light", "dark"):
                            ctx, page = _open(view, theme)
                            _wait_state(page, state)
                            text = page.locator(KNOB).text_content() or ""
                            assert "SERVER-ONLY" not in text and "fake-night-owl" not in text
                            _assert_contained(page, f"night owl {name} {view} {theme}")
                            page.locator('[data-testid="terminal-ug-bar"]').screenshot(
                                path=str(shots / f"122-{name}-{view}-{theme}.png")
                            )
                            ctx.close()

                # 1. OFF: OBO pressed, the server's labels.
                _shoot("off", "off")

                # 2. ON -> device code shown in the bar (the code stays server-side).
                ctx, page = _open("desktop", "light")
                page.get_by_role("radio", name="Night Owl").click()
                _wait_state(page, "enabling")
                code = page.locator('[data-testid="terminal-auth-knob-code"]').text_content()
                assert "OWL-" in (code or "")
                ctx.close()
                _shoot("enabling", "enabling")
                assert idp.device_scopes == [
                    "model-serving ai-gateway genie files offline_access"
                ]

                # 3. The owner approves on the IdP; the page flips to ACTIVE by itself.
                ctx, page = _open("desktop", "light")
                idp.approved = True
                _wait_state(page, "active", timeout=30000)
                assert page.locator('[data-testid="terminal-auth-mode-label"]').text_content() == (
                    "Night Owl"
                )
                ctx.close()
                _shoot("active", "active")

                # 4. Owner absent (no browser): the token rotates and every consumer follows.
                first = _helper_bearer(pty_env)
                assert first == idp.issued_access[-1], first
                deadline = time.time() + 75
                while idp.refreshes < 1 and time.time() < deadline:
                    time.sleep(1)
                assert idp.refreshes >= 1, "no unattended rotation happened"
                second = _helper_bearer(pty_env)
                assert second != first and second == idp.issued_access[-1]

                # 5. The IdP revokes: PAUSED_AUTH, nothing is served, the bar asks for sign-in.
                idp.revoke_all()
                deadline = time.time() + 75
                while time.time() < deadline:
                    if _helper_bearer(pty_env).startswith("ERR:"):
                        break
                    time.sleep(1)
                assert _helper_bearer(pty_env).startswith("ERR:")
                _shoot("paused", "paused_auth")

                # 6. A declined re-login leaves one calm error line.
                ctx, page = _open("desktop", "light")
                idp.revoked = False
                idp.approved = False
                idp.deny = True
                page.get_by_test_id("terminal-auth-knob-relogin").click()
                page.wait_for_function(
                    "() => (document.querySelector('[data-testid=\"terminal-auth-knob-error\"]')"
                    "?.textContent || '').includes('declined')",
                    timeout=30000,
                )
                ctx.close()
                _shoot("error", "paused_auth")

                # 7. Re-login works; OFF reverts to OBO at once; Forget wipes the credential.
                idp.deny = False
                idp.approved = True
                ctx, page = _open("desktop", "light")
                page.get_by_test_id("terminal-auth-knob-relogin").click()
                _wait_state(page, "active", timeout=30000)
                assert _helper_bearer(pty_env) == idp.issued_access[-1]
                page.get_by_role("radio", name="OBO").click()
                _wait_state(page, "off")
                assert page.locator('[data-testid="terminal-auth-mode-label"]').text_content() == (
                    "OBO"
                )
                page.get_by_test_id("terminal-auth-knob-forget").click()
                page.wait_for_function(
                    "() => !document.querySelector('[data-testid=\"terminal-auth-knob-forget\"]')"
                )
                ctx.close()
                browser.close()

            assert page_errors == []
            assert console_errors == []
        finally:
            srv = holder.get("srv")
            loop = holder.get("loop")
            if srv is not None and loop is not None:
                loop.call_soon_threadsafe(srv.request_shutdown)
            thread.join(timeout=15.0)
