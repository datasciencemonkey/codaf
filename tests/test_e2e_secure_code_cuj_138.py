"""Real-Chrome CUJ for "Sign in with secure code" (#138). FAKE tokens only, no real workspace.

The real runtime (``bootstrap_runtime``) loads ``codaf.auth.secure_code`` into the ``broker`` slot
and talks to a loopback mock two-code IdP. Real headless Chrome drives the header control at
desktop and 390×844, light and dark: signed out -> code shown -> confirm (wrong code, tries left)
-> signed in -> sign out -> not enabled -> error -> sign in again (24 h session ended).
"""

from __future__ import annotations

import asyncio
import os
import threading
import time
from pathlib import Path
from typing import Any

import psycopg
import pytest

from codaf.auth.broker import OAuthTokenBundle
from codaf.auth.secure_code import SECURE_CODE_ROW_KEY
from codaf.config import load_settings
from codaf.runtime import bootstrap_runtime
from codaf.server import DualListenerServer
from secure_code_idp import SecureCodeIdP, serve_http
from test_e2e_playwright_cuj import (
    CHROME_PATH,
    _assert_contained,
    _free_port,
    _has_playwright_and_chrome,
)

REPO = Path(__file__).resolve().parents[1]
VIEWS = [
    ("desktop", {"width": 1280, "height": 840}),
    ("iphone", {"width": 390, "height": 844}),
]
ROOT = '[data-testid="secure-code-signin"]'
PANEL = ".codaf-sc-panel"


@pytest.mark.skipif(
    not _has_playwright_and_chrome(),
    reason="Playwright, google-chrome, or built frontend/dist not available in this environment",
)
def test_secure_code_sign_in_states_in_real_chrome(
    pg_dsn: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from playwright.sync_api import sync_playwright

    import codaf.runtime as runtime

    monkeypatch.setattr(runtime, "COMPONENTS", runtime.build_component_registry())
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    idp = SecureCodeIdP()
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
                    "CODAF_OWNER_USER": "owner-138",
                    "CODAF_APP_HOST": f"127.0.0.1:{port}",
                    "CODAF_ALLOWED_ORIGINS": f"http://127.0.0.1:{port}",
                    "CODAF_PORT": str(port),
                    "CODAF_PATH_A_SOCKET": str(tmp_path / "sock" / "a.sock"),
                    "CODAF_ENABLE_TERMINAL": "false",
                }
            )
            async with bootstrap_runtime(
                settings, dsn=pg_dsn, workspace_host=ws, cred_key="v1:cuj-138-key"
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
        loop = holder["loop"]

        def _on_server(coro: Any) -> Any:
            return asyncio.run_coroutine_threadsafe(coro, loop).result(timeout=10)

        console_errors: list[str] = []
        page_errors: list[str] = []
        base = f"http://127.0.0.1:{port}/#attention"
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
                    page.locator(ROOT).wait_for()
                    return ctx, page

                def _shoot(page: Any, name: str, view: str, theme: str) -> None:
                    page.wait_for_timeout(250)
                    html = page.content()
                    for secret in [*idp.issued, *idp.devices.keys(), "SERVER-ONLY"]:
                        assert secret not in html, f"secret leaked into the page ({name})"
                    _assert_contained(page, f"secure code {name} {view} {theme}")
                    panel = page.locator(PANEL)
                    if panel.count():
                        box = panel.bounding_box()
                        vw = dict(VIEWS)[view]["width"]
                        assert box is not None and box["x"] >= 0 and box["x"] + box["width"] <= vw
                    page.screenshot(path=str(shots / f"138-{name}-{view}-{theme}.png"))

                for view, _ in VIEWS:
                    for theme in ("light", "dark"):
                        ctx, page = _open(view, theme)
                        trigger = page.get_by_role("button", name="Sign in with secure code")
                        trigger.wait_for()
                        _shoot(page, "signed-out", view, theme)

                        trigger.click()
                        user_code = page.get_by_test_id("secure-code-user-code")
                        user_code.wait_for()
                        code_text = (user_code.text_content() or "").strip()
                        assert code_text.startswith("WXYZ-")
                        _shoot(page, "code-shown", view, theme)

                        box = page.get_by_label("Confirmation code")
                        box.fill("WRONG1")
                        _shoot(page, "confirm", view, theme)
                        page.get_by_role("button", name="Finish sign-in").click()
                        page.get_by_role("alert").wait_for()
                        assert "2 tries left" in (page.get_by_role("alert").text_content() or "")
                        _shoot(page, "confirm-error", view, theme)

                        box.fill(idp.confirmation_code_for(code_text))
                        page.get_by_role("button", name="Finish sign-in").click()
                        pill = page.get_by_test_id("secure-code-signed-in")
                        pill.wait_for()
                        assert "renews until" in (pill.text_content() or "")
                        _shoot(page, "signed-in-pill", view, theme)
                        pill.click()
                        page.get_by_role("button", name="Sign out").wait_for()
                        _shoot(page, "signed-in", view, theme)
                        raw, _ = _on_server(rt.cred_store.load(SECURE_CODE_ROW_KEY))
                        assert raw is not None

                        page.get_by_role("button", name="Sign out").click()
                        trigger.wait_for()
                        raw, _ = _on_server(rt.cred_store.load(SECURE_CODE_ROW_KEY))
                        assert raw is None

                        idp.advertise_device_code = False
                        trigger.click()
                        page.get_by_test_id("secure-code-not-enabled").wait_for()
                        _shoot(page, "not-enabled", view, theme)
                        page.get_by_role("button", name="Close").click()
                        idp.advertise_device_code = True

                        idp.start_error = (500, {"error": "server_error"})
                        trigger.click()
                        page.get_by_role("button", name="Try again").wait_for()
                        _shoot(page, "error", view, theme)
                        page.get_by_role("button", name="Close").click()
                        idp.start_error = None

                        # The 24 h session ended: the row is still there, so "Sign in again".
                        now = time.time()
                        expired = OAuthTokenBundle(
                            "fake-expired-at", "fake-expired-rt", now - 7200, now - 60
                        )
                        _on_server(rt.cred_store.save(SECURE_CODE_ROW_KEY, expired.to_dict()))
                        page.reload(wait_until="networkidle")
                        page.get_by_role("button", name="Sign in again").wait_for()
                        _shoot(page, "sign-in-again", view, theme)
                        _on_server(rt.cred_store.delete(SECURE_CODE_ROW_KEY))
                        ctx.close()
                browser.close()
        finally:
            srv = holder.get("srv")
            if srv is not None:
                loop.call_soon_threadsafe(srv.request_shutdown)
            thread.join(timeout=15.0)

    assert page_errors == []
    assert [e for e in console_errors if "Content Security Policy" in e] == []
    assert idp.wrong_path_hits == 0
    assert all(
        s == {"client_id": "databricks-cli", "scope": "all-apis offline_access"}
        for s in idp.device_starts
    )
