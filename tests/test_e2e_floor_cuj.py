"""Real-Chrome CUJ for the Floorplan preview (#201, Floorplan spec §7.4 S0). FAKE data only.

Serves the built SPA from the live ``DualListenerServer`` (real CSP, real ``pgserver`` Postgres)
and drives headless Chrome:

- ``#floor`` renders the Floor shell from its lazy chunk on the live API: the top bar (mark,
  Connections control, Cmd-K, theme, Agent), a Next line the backend answered, no layout spill
  and no sideways scroll, at 1440x900 and 390x844, light and dark.
- The Connections popover opens from the top bar through the hash and Escape closes it (S0).
- Both device flows run in it on the live backend (S3, #211): GitHub through the real
  ``GitHubTokenVault`` on a mock github.com, Databricks through the loopback secure-code IdP.
  The two codes sit side by side, Copy puts the code on the clipboard, approving on GitHub
  reveals "Connected as …", the confirmation code signs Databricks in, and the hairline joins
  them. On a phone the cards stack and a flow can be cancelled.
- ``#floor?fake=runsInFlight`` stays on the live API in a production build: the in-memory fake
  never ships.
- ``#workspace`` still opens the old workstation, unchanged (D7).

Later slices (S1 to S6) extend this file; S9 folds it into the rewritten CUJs.
"""

from __future__ import annotations

import asyncio
import os
import threading
from pathlib import Path
from typing import Any

import httpx
import psycopg
import pytest

from codaf.config import load_settings
from codaf.github.vault import GitHubTokenVault
from codaf.runtime import bootstrap_runtime
from codaf.server import DualListenerServer
from cuj_matrix import THEMES, views
from secure_code_idp import SecureCodeIdP, serve_http
from test_e2e_playwright_cuj import CHROME_PATH, _free_port

pytestmark = pytest.mark.chrome

REPO = Path(__file__).resolve().parents[1]
VIEWS = {"1440x900": (1440, 900), "390x844": (390, 844)}
GROUND = {"light": "rgb(249, 247, 244)", "dark": "rgb(11, 32, 38)"}

_CSP_PROBE = """
window.__csp = [];
document.addEventListener('securitypolicyviolation', (e) => window.__csp.push(e.violatedDirective));
"""

# Nothing inside the Floor column or the top bar spills out of it, and the page never scrolls
# sideways. [] means contained.
_FLOOR_VIOLATIONS_JS = """() => {
    const out = [];
    for (const box of document.querySelectorAll('.fp-bar, .fp-floor')) {
        const b = box.getBoundingClientRect();
        for (const el of box.querySelectorAll('*')) {
            const r = el.getBoundingClientRect();
            if (r.width === 0 && r.height === 0) continue;
            if (r.left < b.left - 1 || r.right > b.right + 1) {
                out.push(`${el.className?.baseVal ?? el.className ?? el.tagName} spills out of `
                    + `${box.className}: ${(el.textContent || '').trim().slice(0, 40)}`);
            }
        }
    }
    const doc = document.documentElement;
    if (doc.scrollWidth > doc.clientWidth) {
        out.push(`page scrolls sideways: ${doc.scrollWidth} > ${doc.clientWidth}`);
    }
    return out;
}"""

_NEXT_SETTLED_JS = """() => {
    const line = document.querySelector('[data-testid=next-line]');
    return line && !line.textContent.includes('Checking');
}"""


# A mock github.com behind the real vault: the device flow stays pending until the test approves
_GITHUB: dict[str, Any] = {"approved": False, "polls": 0}


def _github(request: httpx.Request) -> httpx.Response:
    path = request.url.path
    if path == "/login/device/code":
        return httpx.Response(
            200,
            json={
                "device_code": "dc-cuj-211-server-only",
                "user_code": "WDJB-MJHT",
                "verification_uri": "https://github.com/login/device",
                "expires_in": 900,
                "interval": 1,
            },
        )
    if path == "/login/oauth/access_token":
        _GITHUB["polls"] += 1
        if not _GITHUB["approved"]:
            return httpx.Response(200, json={"error": "authorization_pending"})
        return httpx.Response(
            200, json={"access_token": "gho_cuj211_fake", "scope": "repo", "token_type": "bearer"}
        )
    if path == "/user":
        return httpx.Response(200, json={"login": "cuj-dev", "name": "CUJ Dev"})
    return httpx.Response(404, json={"message": "Not Found"})


_CARDS_JS = """() => {
    const box = (p) => document.querySelector(`.fp-dcc[data-provider="${p}"]`)
        .getBoundingClientRect();
    const d = box('databricks'), g = box('github');
    return {dTop: d.top, dRight: d.right, dBottom: d.bottom, gTop: g.top, gLeft: g.left};
}"""


def test_floor_preview_shell_in_real_chrome(
    pg_dsn: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from playwright.sync_api import sync_playwright

    import codaf.runtime as runtime

    monkeypatch.setattr(runtime, "COMPONENTS", runtime.build_component_registry())
    _GITHUB.update(approved=False, polls=0)
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    port = _free_port()
    origin = f"http://127.0.0.1:{port}"
    shots = Path(os.environ.get("CODAF_CUJ_SCREENSHOT_DIR", str(tmp_path / "shots")))
    shots.mkdir(parents=True, exist_ok=True)
    started = threading.Event()
    holder: dict[str, Any] = {}

    idp = SecureCodeIdP()
    with serve_http(idp) as ws:

        async def _serve() -> None:
            async with await psycopg.AsyncConnection.connect(pg_dsn, autocommit=True) as prep:
                await prep.execute("DROP SCHEMA IF EXISTS codaf CASCADE")
            settings = load_settings(
                {
                    "CODAF_DEV_MODE": "true",
                    "CODAF_OWNER_USER": "owner-201",
                    "CODAF_APP_HOST": f"127.0.0.1:{port}",
                    "CODAF_ALLOWED_ORIGINS": origin,
                    "CODAF_PORT": str(port),
                    "CODAF_PATH_A_SOCKET": str(tmp_path / "sock" / "a.sock"),
                    "CODAF_ENABLE_TERMINAL": "false",
                }
            )
            async with bootstrap_runtime(
                settings, dsn=pg_dsn, workspace_host=ws, cred_key="v1:cuj-201-key"
            ) as rt:
                srv = DualListenerServer(settings=settings, broker=rt.broker)
                rt.attach_to(srv.main_app, srv.path_a_app)
                srv.main_app.state.github_vault = GitHubTokenVault(
                    client_id="Iv1.cuj-211", transport=httpx.MockTransport(_github)
                )
                srv.main_app.state.frontend_dist_dir = REPO / "frontend" / "dist"
                holder.update(loop=asyncio.get_running_loop(), srv=srv)
                task = asyncio.create_task(srv.serve())
                await asyncio.wait_for(srv.ready.wait(), timeout=5.0)
                started.set()
                await task

        thread = threading.Thread(target=lambda: asyncio.run(_serve()), daemon=True)
        thread.start()
        assert started.wait(timeout=20.0)

        console_errors: list[str] = []
        page_errors: list[str] = []
        foreign_requests: list[str] = []
        csp: list[str] = []
        try:
            with sync_playwright() as p:
                browser = p.chromium.launch(
                    executable_path=CHROME_PATH, headless=True, args=["--no-sandbox"]
                )

                def _open(size: tuple[int, int], theme: str, path: str) -> Any:
                    ctx = browser.new_context(viewport={"width": size[0], "height": size[1]})
                    ctx.add_init_script(f"window.localStorage.setItem('codaf-theme', '{theme}')")
                    ctx.add_init_script(_CSP_PROBE)
                    page = ctx.new_page()
                    page.on(
                        "console",
                        lambda m: console_errors.append(m.text) if m.type == "error" else None,
                    )
                    page.on("pageerror", lambda e: page_errors.append(str(e)))
                    page.on(
                        "request",
                        lambda r: (
                            None
                            if r.url.startswith(origin) or r.url.startswith("data:")
                            else foreign_requests.append(r.url)
                        ),
                    )
                    page.goto(origin + path, wait_until="networkidle")
                    return ctx, page

                for theme in THEMES:
                    for name, size in views(VIEWS).items():
                        ctx, page = _open(size, theme, "/#floor")
                        page.get_by_test_id("floor-shell").wait_for()
                        page.wait_for_function(_NEXT_SETTLED_JS)
                        assert page.evaluate("document.documentElement.dataset.theme") == theme
                        # The live API answered: neither still loading nor unreachable
                        next_text = page.get_by_test_id("next-line").inner_text()
                        assert "Can't reach PartyFact" not in next_text, next_text
                        style = page.evaluate(
                            """() => {
                                const bar = document.querySelector('.fp-bar')
                                    .getBoundingClientRect();
                                return {
                                    ground: getComputedStyle(document.querySelector('.fp-shell'))
                                        .backgroundColor,
                                    barTop: bar.top, barHeight: bar.height,
                                    lava: document.querySelectorAll('.fp-next-action').length,
                                };
                            }"""
                        )
                        assert style["ground"] == GROUND[theme], name
                        assert (style["barTop"], style["barHeight"]) == (0, 56), name
                        assert style["lava"] <= 1, name
                        violations = page.evaluate(_FLOOR_VIOLATIONS_JS)
                        assert violations == [], f"Layout overflow in {name}: {violations[:5]}"
                        page.screenshot(path=str(shots / f"201-floor-{name}-{theme}.png"))
                        csp.extend(page.evaluate("window.__csp"))
                        ctx.close()

                ctx, page = _open(VIEWS["1440x900"], "light", "/#floor")
                page.wait_for_function(_NEXT_SETTLED_JS)
                page.get_by_role("button", name="Connections:").click()
                dialog = page.get_by_role("dialog", name="Connections")
                dialog.wait_for()
                assert page.evaluate("location.hash") == "#floor/connections"
                assert "owner-201" in dialog.inner_text()

                # S3: both device flows, side by side
                page.context.grant_permissions(["clipboard-read", "clipboard-write"], origin=origin)
                db_card = dialog.locator('.fp-dcc[data-provider="databricks"]')
                gh_card = dialog.locator('.fp-dcc[data-provider="github"]')
                gh_card.get_by_role("button", name="Connect GitHub").click()
                gh_card.get_by_text("WDJB-MJHT").wait_for()
                gh_card.get_by_text("Waiting for you to approve on GitHub.").wait_for()
                db_card.get_by_role("button", name="Sign in with a code").click()
                db_code = db_card.locator(".fp-dcc-code")
                db_code.wait_for()
                cards = page.evaluate(_CARDS_JS)
                assert abs(cards["dTop"] - cards["gTop"]) <= 1, cards
                assert cards["gLeft"] > cards["dRight"], cards
                assert gh_card.get_by_role("link", name="Open GitHub").get_attribute(
                    "href"
                ) == "https://github.com/login/device"
                gh_card.get_by_role("button", name="Copy the code WDJB-MJHT").click()
                gh_card.get_by_role("button", name="Copied").wait_for()
                assert page.evaluate("navigator.clipboard.readText()") == "WDJB-MJHT"
                page.wait_for_timeout(300)
                page.screenshot(path=str(shots / "211-connections-flows-1440x900-light.png"))
                # GitHub says "pending" at least once and the card keeps waiting through it
                for _ in range(50):
                    if _GITHUB["polls"] >= 1:
                        break
                    page.wait_for_timeout(100)
                assert _GITHUB["polls"] >= 1
                assert gh_card.get_by_text("Waiting for you to approve on GitHub.").is_visible()

                _GITHUB["approved"] = True
                connected = gh_card.locator(".fp-dcc-line", has_text="Connected as cuj-dev")
                connected.wait_for(timeout=10_000)
                # The card reveals from the poll reply; the top bar follows the Connections re-read
                page.wait_for_function(
                    "document.querySelector('.fp-conn').getAttribute('aria-label')"
                    ".includes('GitHub connected')"
                )
                db_card.get_by_label("Enter the confirmation code").fill(
                    idp.confirmation_code_for(db_code.inner_text())
                )
                db_card.get_by_role("button", name="Confirm").click()
                db_card.get_by_text("Runs keep going until").wait_for()
                dialog.locator('.fp-conns[data-joined="true"]').wait_for()
                page.wait_for_timeout(500)
                page.screenshot(path=str(shots / "211-connections-joined-1440x900-light.png"))
                assert "gho_cuj211_fake" not in page.content()
                assert "dc-cuj-211-server-only" not in page.content()

                page.keyboard.press("Escape")
                dialog.wait_for(state="detached")
                assert page.evaluate("location.hash") == "#floor"
                csp.extend(page.evaluate("window.__csp"))
                ctx.close()

                # On a phone the two cards stack; a flow can be cancelled
                ctx, page = _open(VIEWS["390x844"], "dark", "/#floor/connections")
                dialog = page.get_by_role("dialog", name="Connections")
                db_card = dialog.locator('.fp-dcc[data-provider="databricks"]')
                db_card.get_by_role("button", name="Sign in again").click()
                db_card.locator(".fp-dcc-code").wait_for()
                cards = page.evaluate(_CARDS_JS)
                assert cards["gTop"] > cards["dBottom"], cards
                page.screenshot(path=str(shots / "211-connections-stacked-390x844-dark.png"))
                db_card.get_by_role("button", name="Cancel").click()
                db_card.locator(".fp-dcc-steps").wait_for(state="detached")
                assert "Connected as cuj-dev" in dialog.inner_text()
                csp.extend(page.evaluate("window.__csp"))
                ctx.close()
                ctx, page = _open(VIEWS["1440x900"], "light", "/#floor")
                page.wait_for_function(_NEXT_SETTLED_JS)

                # The in-memory fake is development-only: production stays on the live API
                page.goto(origin + "/#floor?fake=runsInFlight", wait_until="networkidle")
                page.wait_for_function(_NEXT_SETTLED_JS)
                assert page.locator(".fp-row").count() == 0
                assert "acme/connector" not in page.inner_text("body")

                # The old workstation is untouched beside the preview (D7)
                page.goto(origin + "/#workspace", wait_until="networkidle")
                page.locator(".codaf-shell").wait_for()
                assert page.locator(".codaf-topbar-title").inner_text() == "Chat"
                assert page.locator(".fp-shell").count() == 0
                csp.extend(page.evaluate("window.__csp"))
                ctx.close()
                browser.close()
        finally:
            srv = holder.get("srv")
            if srv is not None:
                holder["loop"].call_soon_threadsafe(srv.request_shutdown)
            thread.join(timeout=15.0)

    assert page_errors == []
    assert console_errors == []
    assert csp == []
    assert foreign_requests == []
