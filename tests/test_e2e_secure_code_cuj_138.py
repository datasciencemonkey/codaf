"""Real-Chrome CUJ for "Sign in with secure code" (#138). FAKE tokens only, no real workspace.

The real runtime (``bootstrap_runtime``) loads ``codaf.auth.secure_code`` into the ``broker`` slot
and talks to a loopback mock two-code IdP. Real headless Chrome drives the header control at
desktop and 390×844, light and dark: signed out -> code shown -> confirm (wrong code, tries left)
-> signed in -> sign out -> not enabled -> error -> sign in again (24 h session ended).

Then the PartyFact launch journey (#150): Home -> Launch with the request carried over -> the
Launch page's own secure-code sign-in against the same mock IdP -> workstation Chat with the
turn sent to the (mocked) orchestrator, with zero console errors and zero CSP violations. On the
way (#152, design spec §9) the sign-in flashes the rings and fills the step circle, and the
submit expands the vertex ring before the workstation appears.
"""

from __future__ import annotations

import asyncio
import json
import os
import threading
import time
from pathlib import Path
from typing import Any

import httpx2
import psycopg
import pytest

from codaf.auth.broker import OAuthTokenBundle
from codaf.auth.secure_code import SECURE_CODE_ROW_KEY
from codaf.config import load_settings
from codaf.runtime import bootstrap_runtime
from codaf.server import DualListenerServer
from cuj_matrix import THEMES, views
from secure_code_idp import SecureCodeIdP, serve_http
from test_e2e_playwright_cuj import (
    CHROME_PATH,
    _assert_contained,
    _free_port,
)

pytestmark = pytest.mark.chrome

REPO = Path(__file__).resolve().parents[1]
VIEWS = [
    ("desktop", {"width": 1280, "height": 840}),
    ("iphone", {"width": 390, "height": 844}),
]
ROOT = '[data-testid="secure-code-signin"]'
PANEL = ".codaf-sc-panel"


def test_secure_code_sign_in_states_in_real_chrome(
    pg_dsn: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from playwright.sync_api import sync_playwright

    import codaf.runtime as runtime

    monkeypatch.setattr(runtime, "COMPONENTS", runtime.build_component_registry())
    monkeypatch.delenv("CODAF_JUDGE_WAREHOUSE_ID", raising=False)
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    idp = SecureCodeIdP()
    port = _free_port()
    shots = Path(os.environ.get("CODAF_CUJ_SCREENSHOT_DIR", str(tmp_path / "shots")))
    shots.mkdir(parents=True, exist_ok=True)
    started = threading.Event()
    holder: dict[str, Any] = {}
    model_requests: list[dict[str, Any]] = []

    def _model(request: httpx2.Request) -> httpx2.Response:
        """The orchestrator's model call: record the request, answer with plain text."""
        model_requests.append(json.loads(request.content.decode("utf-8")))
        return httpx2.Response(
            200,
            json={
                "id": "msg_cuj_150",
                "type": "message",
                "role": "assistant",
                "model": "system.ai.claude-opus-5-5",
                "content": [{"type": "text", "text": "Launch request received by the planner."}],
                "stop_reason": "end_turn",
                "stop_sequence": None,
                "usage": {"input_tokens": 50, "output_tokens": 9},
            },
        )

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
                    # #257: this CUJ mocks the orchestrator's model call; agentbricks is the
                    # default now, and the orchestrator's retirement moves the CUJ to it.
                    "CODAF_MAIN_AGENT": "orchestrator",
                }
            )
            async with bootstrap_runtime(
                settings,
                dsn=pg_dsn,
                workspace_host=ws,
                cred_key="v1:cuj-138-key",
                orchestrator_transport=httpx2.MockTransport(_model),
            ) as rt:
                srv = DualListenerServer(
                    settings=settings, broker=rt.broker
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

                for view, _ in views(VIEWS):
                    for theme in THEMES:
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

                _launch_journey(browser, port, idp, shots, model_requests)
                browser.close()
        finally:
            srv = holder.get("srv")
            if srv is not None:
                loop.call_soon_threadsafe(srv.request_shutdown)
            thread.join(timeout=15.0)

    assert page_errors == []
    assert [e for e in console_errors if "Content Security Policy" in e] == []
    assert idp.wrong_path_hits == 0
    # The readout's Sandboxes row only ever lists, one page of one (#163): it never creates
    assert idp.sandbox_calls and set(idp.sandbox_calls) == {("GET", "/api/2.0/sandboxes")}
    assert all(
        s == {"client_id": "databricks-cli", "scope": "all-apis offline_access"}
        for s in idp.device_starts
    )


_LAUNCH_ERRORS_JS = """
    window.__cspViolations = [];
    document.addEventListener('securitypolicyviolation',
        (e) => window.__cspViolations.push(`${e.violatedDirective} ${e.blockedURI}`));
    // §9 motion that ends before an assertion could see it: the sign-in flash and the vertex
    // ring expansion, as (attribute, value, ms) when each is set
    window.__motion = [];
    new MutationObserver((records) => records.forEach((m) => {
        const value = m.target.getAttribute(m.attributeName);
        if (value !== null) window.__motion.push([m.attributeName, value, performance.now()]);
    })).observe(document, {attributes: true, subtree: true,
        attributeFilter: ['data-flash', 'data-fire']});
    // The step circle's Lava fill really transitions (not just a rule that exists)
    document.addEventListener('transitionrun', (e) => {
        if (e.target.classList?.contains('pf-step-n')) {
            window.__motion.push(['seal', e.propertyName, performance.now()]);
        }
    });
"""


_READOUT_JS = (
    "() => [...document.querySelectorAll('.pf-readout tr')]"
    ".map((tr) => [...tr.cells].map((c) => c.textContent))"
)
_ROW_NAMES_SIGNED_OUT = ["Identity", "Reach", "Runs", "Sandboxes", "Injection judge", "Tracing"]
# Every readout cell can be seen (scrolled to, not clipped or covered), even on a short window
# where the chips wrap (#163)
_READOUT_VISIBLE_JS = """() => [...document.querySelectorAll('.pf-readout td')].every((c) => {
    c.scrollIntoView({block: 'center'});
    const r = c.getBoundingClientRect();
    const hit = document.elementFromPoint(r.left + Math.min(r.width - 1, 10), r.top + r.height / 2);
    return hit !== null && c.contains(hit);
})"""


def _launch_journey(
    browser: Any, port: int, idp: SecureCodeIdP, shots: Path, model_requests: list[dict[str, Any]]
) -> None:
    """#150: Home -> Launch (text carried over) -> secure-code sign-in -> Chat, turn sent."""
    ctx = browser.new_context(viewport={"width": 1440, "height": 900})
    ctx.add_init_script(_LAUNCH_ERRORS_JS)
    page = ctx.new_page()
    errors: list[tuple[str, str]] = []
    page.on(
        "console",
        lambda m: errors.append((m.text, m.location.get("url", ""))) if m.type == "error" else None,
    )
    page.on("pageerror", lambda e: errors.append((str(e), "")))

    def _no_secrets(where: str) -> None:
        html = page.content()
        for secret in [*idp.issued, *idp.devices.keys(), "SERVER-ONLY"]:
            assert secret not in html, f"secret leaked into the page ({where})"

    page.goto(f"http://127.0.0.1:{port}/", wait_until="networkidle")
    page.locator('.pf-page[data-page="home"]').wait_for()
    # Home's vertex press is driven in tests/test_e2e_home_shell_147.py; this journey starts from
    # the same hand-off it performs: the draft in sessionStorage, then #launch.
    request = "Validate github.com/acme/mcp-server before the MCPM review"
    page.evaluate(
        """(text) => {
            sessionStorage.setItem('pf-launch-draft', JSON.stringify({text, track: 'mcpm'}));
            location.hash = '#launch';
        }""",
        request,
    )
    page.locator('.pf-page[data-page="launch"]').wait_for()
    field = page.get_by_label("What do you want validated?")
    assert field.input_value() == request
    assert page.get_by_role("button", name="MCPM").get_attribute("aria-pressed") == "true"
    step = page.get_by_role("region", name="Sign in")
    page.wait_for_function(
        "() => document.activeElement?.textContent === 'Sign in with secure code'"
    )
    assert step.get_attribute("data-state") == "signed-out"
    # §7.3's six rows, from /api/me, the secure-code status and /api/setup/status (#163). The
    # copy itself is installStatus.test.ts's; here the rows are wired and visible.
    page.wait_for_function(f"() => ({_READOUT_JS})().length === 6")
    rows = page.evaluate(_READOUT_JS)
    assert [r[0] for r in rows] == _ROW_NAMES_SIGNED_OUT
    assert rows[0][1] == "owner-138"
    page.set_viewport_size({"width": 1024, "height": 760})
    assert page.evaluate(_READOUT_VISIBLE_JS)
    page.set_viewport_size({"width": 1440, "height": 900})
    page.evaluate("() => window.scrollTo(0, 0)")
    sandboxes_signed_out = rows[3][1]
    _assert_contained(page, "Launch signed out")

    page.get_by_role("button", name="Sign in with secure code").click()
    user_code = page.get_by_test_id("launch-user-code")
    user_code.wait_for()
    code_text = (user_code.text_content() or "").strip()
    assert page.locator(".pf-stage-detector").get_attribute("data-pulse") == "ring-1"
    box = page.get_by_label("Confirmation code")
    focus_on_box = "() => document.activeElement?.classList.contains('pf-code-input')"
    page.wait_for_function(focus_on_box)
    _no_secrets("Launch code issued")
    _assert_contained(page, "Launch code issued")

    box.fill("WRONG1")
    page.get_by_role("button", name="Finish sign-in").click()
    step.get_by_text("That code didn't match. 2 tries left.").wait_for()
    page.wait_for_function(focus_on_box)  # the input keeps focus after a wrong code
    # Chrome logs every non-2xx fetch: the deliberate wrong code's 400 is the one expected error.
    # From here on the journey must log none.
    assert len(errors) == 1, errors
    assert "status of 400" in errors[0][0], errors
    assert errors[0][1].endswith("/api/auth/secure-code/confirm"), errors
    errors.clear()
    box.fill(idp.confirmation_code_for(code_text))
    page.get_by_role("button", name="Finish sign-in").click()
    page.wait_for_function(
        "() => document.querySelector('.pf-step')?.dataset.state === 'signed-in'"
    )
    assert step.get_attribute("data-done") == "true"
    # §9: the step circle fills with Lava (a 300 ms transition that ran), and rings 1 to 5 flash
    # one beat apart
    page.wait_for_function("() => window.__motion.some((m) => m[0] === 'seal')")
    motion = [m[:2] for m in page.evaluate("window.__motion")]
    assert motion[0] == ["data-flash", "signin"], motion
    assert ["seal", "background-color"] in motion, motion
    # It is over in 650 ms; set it again to read the rules it applies without racing them
    page.wait_for_function("() => !document.querySelector('[data-flash]')")
    flash = page.evaluate(
        """() => {
            const stage = document.querySelector('.pf-stage');
            stage.dataset.flash = 'signin';
            const rings = [...stage.querySelectorAll('.pf-det > g')].slice(0, 5)
                .map((g) => getComputedStyle(g.lastElementChild.previousElementSibling))
                .map((cs) => `${cs.animationName} ${cs.animationDelay} ${cs.animationDuration}`);
            delete stage.dataset.flash;
            return rings;
        }"""
    )
    assert flash == [f"pf-ring-flash {d}s 0.37s" for d in ("0", "0.07", "0.14", "0.21", "0.28")]
    assert "Signed in as you · all-apis · renews until" in (step.text_content() or "")
    # Signed in, the Sandboxes row is read again: the mock workspace answers the list probe
    page.wait_for_function(
        f"(before) => ({_READOUT_JS})()[3]?.[1] !== before", arg=sandboxes_signed_out
    )
    rows = page.evaluate(_READOUT_JS)
    assert [r[0] for r in rows] == ["Identity", "Reach", "Renews until", *_ROW_NAMES_SIGNED_OUT[3:]]
    assert rows[3][1] == "Reachable"
    _no_secrets("Launch signed in")
    _assert_contained(page, "Launch signed in")
    page.screenshot(path=str(shots / "150-cuj-launch-signed-in.png"))

    page.get_by_role("button", name="Launch the agent").click()
    page.locator(".codaf-shell").wait_for()
    # The vertex ring expanded first, and the workstation appeared once it had (420 ms)
    fire = [m for m in page.evaluate("window.__motion") if m[0] == "data-fire"]
    assert len(fire) == 1, fire
    page.wait_for_function(
        "() => (document.querySelector('[data-testid=\"a2ui-surface\"]')?.textContent || '')"
        ".includes('Launch request received by the planner.')"
    )
    assert page.locator(".codaf-topbar-title").inner_text() == "Chat"
    prompts = [json.dumps(r.get("messages", [])) for r in model_requests]
    assert any(json.dumps(f"Track: MCPM\n{request}")[1:-1] in p for p in prompts), prompts
    assert "acme" not in page.url
    _no_secrets("Chat")
    page.screenshot(path=str(shots / "150-cuj-chat-turn-sent.png"))

    assert errors == [], f"console errors on the launch journey: {errors}"
    assert page.evaluate("() => window.__cspViolations") == []
    # The listener is live: a remote image is blocked and recorded
    page.evaluate(
        "() => { const i = document.createElement('img');"
        " i.src = 'https://evil.example/p.gif'; document.body.appendChild(i); }"
    )
    page.wait_for_function("() => window.__cspViolations.length === 1")
    ctx.close()


# --- #189: claiming the install (runtime owner binding) ----------------------------------------

CLAIM_VIEWS = [
    ("desktop", {"width": 1440, "height": 900}),
    ("phone", {"width": 390, "height": 844}),
]
CREATOR = "creator-189@example.com"
CREATOR_PROXY = "5584783103064141@7474645105283837"
OTHER = "someone-else@example.com"
OTHER_PROXY = "6000000000000001@7474645105283837"
_CSP_JS = """
    window.__cspViolations = [];
    document.addEventListener('securitypolicyviolation',
        (e) => window.__cspViolations.push(`${e.violatedDirective} ${e.blockedURI}`));
"""


async def _fake_jwks(token: str) -> dict[str, str] | None:
    """FAKE verifier: ``fake-jwt:<sub>`` verifies as <sub>; nothing else does."""
    return {"sub": token.removeprefix("fake-jwt:")} if token.startswith("fake-jwt:") else None


class _InstallServer:
    """A fresh, unclaimed production-mode install (no CODAF_OWNER_USER) on a loopback port."""

    def __init__(self, pg_dsn: str, tmp_path: Path, lookup: Any) -> None:
        self.port = _free_port()
        self._dsn, self._tmp, self._lookup = pg_dsn, tmp_path, lookup
        self._started = threading.Event()
        self._holder: dict[str, Any] = {}

    def __enter__(self) -> _InstallServer:
        async def _serve() -> None:
            async with await psycopg.AsyncConnection.connect(self._dsn, autocommit=True) as prep:
                await prep.execute("DROP SCHEMA IF EXISTS codaf CASCADE")
            settings = load_settings(
                {
                    "CODAF_DEV_MODE": "false",
                    "CODAF_APP_HOST": f"127.0.0.1:{self.port}",
                    "CODAF_ALLOWED_ORIGINS": f"http://127.0.0.1:{self.port}",
                    "CODAF_PORT": str(self.port),
                    "CODAF_PATH_A_SOCKET": str(self._tmp / f"s{self.port}" / "a.sock"),
                    "CODAF_PEER_POLICY": "off",
                    "CODAF_ENABLE_TERMINAL": "false",
                }
            )
            async with bootstrap_runtime(
                settings,
                dsn=self._dsn,
                workspace_host="http://127.0.0.1:9",
                cred_key="v1:cuj-189-key",
                creator_lookup=self._lookup,
            ) as rt:
                srv = DualListenerServer(
                    settings=settings,
                    broker=rt.broker,
                    jwks_verifier=_fake_jwks,
                    install_owner=rt.install_owner,
                )
                rt.attach_to(srv.main_app, srv.path_a_app)
                srv.main_app.state.frontend_dist_dir = REPO / "frontend" / "dist"
                self._holder.update(loop=asyncio.get_running_loop(), srv=srv)
                task = asyncio.create_task(srv.serve())
                await asyncio.wait_for(srv.ready.wait(), timeout=5.0)
                self._started.set()
                await task

        self._thread = threading.Thread(target=lambda: asyncio.run(_serve()), daemon=True)
        self._thread.start()
        assert self._started.wait(timeout=20.0)
        return self

    def __exit__(self, *exc: object) -> None:
        srv = self._holder.get("srv")
        if srv is not None:
            self._holder["loop"].call_soon_threadsafe(srv.request_shutdown)
        self._thread.join(timeout=15.0)


def test_install_claim_states_in_real_chrome(
    pg_dsn: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#189: Apps API failure -> not the creator -> the creator claims -> not your install."""
    from playwright.sync_api import sync_playwright

    import codaf.runtime as runtime
    from codaf.auth.install_owner import CreatorLookupError

    monkeypatch.setattr(runtime, "COMPONENTS", runtime.build_component_registry())
    monkeypatch.delenv("CODAF_JUDGE_WAREHOUSE_ID", raising=False)
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    shots = Path(os.environ.get("CODAF_CUJ_SCREENSHOT_DIR", str(tmp_path / "shots")))
    shots.mkdir(parents=True, exist_ok=True)

    async def creator_lookup() -> str:
        return CREATOR

    async def broken_lookup() -> str:
        raise CreatorLookupError(
            "The app's service principal is not allowed to read app 'codaf-cuj' (the Apps API "
            "answered 403 PERMISSION_DENIED)."
        )

    errors: list[tuple[str, str]] = []
    refused: set[str] = set()  # document loads answered 403 on purpose
    with sync_playwright() as p:
        browser = p.chromium.launch(
            executable_path=CHROME_PATH, headless=True, args=["--no-sandbox"]
        )

        def _page(view: str, theme: str, proxy: str, sub: str) -> tuple[Any, Any]:
            ctx = browser.new_context(
                viewport=dict(CLAIM_VIEWS)[view],
                device_scale_factor=2,
                extra_http_headers={
                    "X-Forwarded-User": proxy,
                    "X-Forwarded-Access-Token": f"fake-jwt:{sub}",
                },
            )
            ctx.add_init_script(f"window.localStorage.setItem('codaf-theme', '{theme}')")
            ctx.add_init_script(_CSP_JS)
            page = ctx.new_page()
            page.on(
                "console",
                lambda m: errors.append((m.text, m.location.get("url", "")))
                if m.type == "error"
                else None,
            )
            page.on("pageerror", lambda e: errors.append((str(e), "")))
            return ctx, page

        def _at(page: Any, url: str, state: str) -> Any:
            resp = page.goto(url, wait_until="networkidle")
            page.locator(f'#claim[data-state="{state}"]').wait_for()
            if resp.status == 403:
                refused.add(url)
            return resp

        def _shoot(page: Any, name: str, view: str, theme: str) -> None:
            page.wait_for_timeout(150)
            assert page.evaluate("document.documentElement.dataset.theme") == theme
            assert page.evaluate("() => window.__cspViolations") == []
            assert "fake-jwt" not in page.content()
            _assert_contained(page, f"claim {name} {view} {theme}")
            page.screenshot(path=str(shots / f"189-claim-{name}-{view}-{theme}.png"))

        for view, _ in views(CLAIM_VIEWS):
            for theme in THEMES:
                with _InstallServer(pg_dsn, tmp_path, broken_lookup) as srv:
                    base = f"http://127.0.0.1:{srv.port}"
                    ctx, page = _page(view, theme, CREATOR_PROXY, CREATOR)
                    # The SPA entry is refused, and its body is the claim screen
                    assert _at(page, f"{base}/", "unavailable").status == 403
                    admin = page.get_by_role("region", name="For your workspace admin")
                    assert "403 PERMISSION_DENIED" in (admin.text_content() or "")
                    assert "CODAF_OWNER_USER" in (admin.text_content() or "")
                    assert page.get_by_role("button").count() == 0
                    _shoot(page, "apps-api-failure", view, theme)
                    ctx.close()

                with _InstallServer(pg_dsn, tmp_path, creator_lookup) as srv:
                    base = f"http://127.0.0.1:{srv.port}"
                    other_ctx, other = _page(view, theme, OTHER_PROXY, OTHER)
                    _at(other, f"{base}/claim", "not_your_install")
                    assert CREATOR in (other.locator(".claim-who").text_content() or "")
                    assert other.get_by_role("button").count() == 0

                    ctx, page = _page(view, theme, CREATOR_PROXY, CREATOR)
                    _at(page, f"{base}/claim", "claimable")
                    who = page.locator(".claim-who").text_content() or ""
                    assert CREATOR in who
                    _shoot(page, "unclaimed", view, theme)
                    page.get_by_role("button", name="Claim this install").click()
                    page.locator('#claim[data-state="yours"]').wait_for()
                    assert page.get_by_role("heading", level=1).text_content() == "It's yours"
                    _shoot(page, "claimed", view, theme)
                    page.get_by_role("link", name="Open PartyFact").click()
                    page.locator('.pf-page[data-page="home"]').wait_for()
                    ctx.close()

                    # Someone else, after the claim: the SPA entry is refused with the screen
                    assert _at(other, f"{base}/", "not_your_install").status == 403
                    assert CREATOR in (other.locator(".claim-who").text_content() or "")
                    _shoot(other, "not-your-install", view, theme)
                    other_ctx.close()
        browser.close()

    # Chrome logs each refused document load (the 403s above); nothing else may log an error
    assert refused
    assert [e for e in errors if not ("status of 403" in e[0] and e[1] in refused)] == [], errors
