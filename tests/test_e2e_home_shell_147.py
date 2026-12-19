"""Real-Chrome check of the Home/Launch page shell and routing (#147). FAKE data only.

Serves the built SPA from the live ``DualListenerServer`` (real CSP) and drives headless Chrome:

- The bare URL and ``#launch`` render the PartyFact shell (no workstation rail) at 1440x900 and
  390x844, light and dark, with DM Sans / DM Mono loaded from the app's own origin.
- A DOM probe: nothing in the top bar spills out of it or overlaps, no sideways page scroll.
- The global workstation button skin does not leak into the shell's theme toggle on hover.
- Home -> "Open workstation" -> the unchanged workstation (secure-code header included) ->
  product name -> Home, keeping the theme the owner picked.
- Home (#149): the Tab order and the 2px focus outline (§15), isolate-on-hover from the
  keyboard and the pointer, and the request carried to ``#launch``.
- The event display upgrades to its WebGL renderer (#151), stays the same named image, and
  issues no GL draw calls once nothing moves (design spec §8.4).
- Motion (#152, design spec §9): the collision draws the runs on once and is still by about
  2 s; a chip cross-fades the quadrant; a guardrail row at mid-viewport lights its ring; the
  vertex press switches to Launch in a view transition with the detector, field, vertex and
  chips left in place and the vertex ring expanding. Under reduced motion: the finished
  picture at once, the SVG renderer only, and an instant switch.
"""

from __future__ import annotations

import asyncio
import json
import os
import threading
from pathlib import Path
from typing import Any

import psycopg
import pytest

from codaf.config import load_settings
from codaf.runtime import bootstrap_runtime
from codaf.server import DualListenerServer
from cuj_matrix import THEMES, views
from secure_code_idp import SecureCodeIdP, serve_http
from test_e2e_playwright_cuj import CHROME_PATH, _free_port

pytestmark = pytest.mark.chrome

REPO = Path(__file__).resolve().parents[1]
VIEWS = {"1440x900": (1440, 900), "390x844": (390, 844)}
GROUND = {"light": "rgb(249, 247, 244)", "dark": "rgb(11, 32, 38)"}
RING_STRONG = {"light": "rgb(107, 128, 136)", "dark": "rgb(124, 149, 157)"}

# Every descendant of the page root and the top bar stays inside its box, the bar's three groups
# (mark, links, actions) never overlap, and the page never scrolls sideways. [] means contained.
_SHELL_VIOLATIONS_JS = """() => {
    const out = [];
    for (const box of document.querySelectorAll('.pf-page, .pf-bar')) {
        const b = box.getBoundingClientRect();
        for (const el of box.querySelectorAll('*')) {
            const r = el.getBoundingClientRect();
            if (r.width === 0 && r.height === 0) continue;
            // What an overflow-clipping ancestor (the guardrails half-detector) cuts off is not
            // drawn, so only the visible part has to stay inside the box
            let [left, right, top] = [r.left, r.right, r.top];
            for (let a = el.parentElement; a && a !== box; a = a.parentElement) {
                if (getComputedStyle(a).overflowX === 'visible') continue;
                const c = a.getBoundingClientRect();
                [left, right, top] = [Math.max(left, c.left), Math.min(right, c.right),
                    Math.max(top, c.top)];
            }
            if (right <= left) continue;
            if (left < b.left - 1 || right > b.right + 1 || top < b.top - 1) {
                out.push(`${el.className?.baseVal ?? el.className ?? el.tagName} spills out of `
                    + `${box.className}: ${(el.textContent || '').trim().slice(0, 40)}`);
            }
        }
    }
    const groups = [...document.querySelectorAll('.pf-mark, .pf-bar-nav, .pf-bar-actions')]
        .map((el) => [el.className, el.getBoundingClientRect()])
        .filter(([, r]) => r.width > 0);
    for (let i = 0; i < groups.length; i++) {
        for (let j = i + 1; j < groups.length; j++) {
            const [an, a] = groups[i];
            const [bn, b] = groups[j];
            if (a.right > b.left + 0.5 && b.right > a.left + 0.5) out.push(`${an} overlaps ${bn}`);
        }
    }
    const doc = document.documentElement;
    if (doc.scrollWidth > doc.clientWidth) {
        out.push(`page scrolls sideways: ${doc.scrollWidth} > ${doc.clientWidth}`);
    }
    return out;
}"""

# Home's Tab order (§15): top bar, field, vertex, chips, readout rows, then the sections
HOME_TAB_ORDER = [
    "PartyFact",
    "How a run goes",
    "Guardrails",
    "What comes back",
    "Tracks",
    "Before you start",
    "Open workstation",
    "Switch to dark theme",
    "What do you want validated?",
    "Launch the agent",
    "Connected ISV",
    "MCPM",
    "Built-On",
    "Delta Sharing",
    "Claude Code",
    "Codex",
    "A DROP SCHEMA",
    "B README, injection 0.99",
    "Results landed",
]

# The focused element's name, and the outline drawn for it (the request field draws its ring
# around the whole line, not on the input)
_FOCUSED_JS = """() => {
    const el = document.activeElement;
    if (!el || el === document.body) return null;
    const ring = el.closest('.pf-field') || el;
    const cs = getComputedStyle(ring);
    const name = el.getAttribute('aria-label')
        || (el.tagName === 'TR' ? el.querySelector('th').textContent : el.textContent).trim();
    return [name, `${cs.outlineStyle} ${cs.outlineWidth} ${cs.outlineOffset}`, cs.outlineColor];
}"""

# Opacity of the first drawn child of each stage mark group, after the 150 ms fade
_MARK_OPACITY_JS = """() => Object.fromEntries([...document.querySelectorAll(
    '.pf-stage-detector [data-mark]')].map((g) => [g.dataset.mark,
    getComputedStyle(g.firstElementChild).opacity]))"""

# True once no stage mark is mid-fade. A fixed sleep raced the 150 ms fade while the WebGL scene
# (#151) mirrored it frame by frame under software GL on a loaded host.
_MARKS_SETTLED_JS = """() => [...document.querySelectorAll('.pf-stage-detector [data-mark] *')]
    .every((el) => el.getAnimations().length === 0)"""

# A point on a run's line in viewport pixels, to hover the run itself
_RUN_POINT_JS = """(id) => {
    const path = document.querySelector(`.pf-stage-detector [data-mark="${id}"] path`);
    const pt = path.getPointAtLength(path.getTotalLength() * 0.8);
    const m = path.getScreenCTM();
    return [pt.x * m.a + pt.y * m.c + m.e, pt.x * m.b + pt.y * m.d + m.f];
}"""

INK = {"light": "rgb(11, 32, 38)", "dark": "rgb(249, 247, 244)"}

_CSP_PROBE = """
window.__csp = [];
document.addEventListener('securitypolicyviolation', (e) => window.__csp.push(e.violatedDirective));
"""

# Records the motion (§9): data-collision changes (with times), every draw-on fraction written,
# vertex ring expansions (data-fire) and view transitions started.
_MOTION_PROBE = """
window.__motion = {collision: [], draws: [], fire: 0, vt: 0};
new MutationObserver((records) => {
    for (const m of records) {
        const el = m.target;
        if (m.attributeName === 'data-collision') {
            window.__motion.collision.push([el.dataset.collision ?? null, performance.now()]);
        } else if (m.attributeName === 'data-draw' && el.dataset.draw) {
            window.__motion.draws.push(Number(el.dataset.draw));
        } else if (m.attributeName === 'data-fire' && el.hasAttribute('data-fire')) {
            window.__motion.fire += 1;
        }
    }
}).observe(document, {attributes: true, subtree: true,
    attributeFilter: ['data-collision', 'data-draw', 'data-fire']});
const start = Document.prototype.startViewTransition;
if (start) {
    Document.prototype.startViewTransition = function (...args) {
        window.__motion.vt += 1;
        return start.apply(this, args);
    };
}
"""

_COLLISION_SETTLED_JS = "() => !document.querySelector('[data-collision]')"

# Where the four elements Home hands to Launch sit (§9: they do not move)
_STAGE_BOXES_JS = """() => Object.fromEntries(['.pf-stage-detector', '.pf-stage .pf-field',
    '.pf-stage .pf-vertex', '.pf-stage .pf-chips'].map((s) => {
        const r = document.querySelector(s).getBoundingClientRect();
        return [s, [r.left, r.top, r.width, r.height].map((n) => Math.round(n))];
    }))"""

# Counts every WebGL2 draw call the page issues (§8.4: none per second at rest).
_DRAW_PROBE = """
window.__draws = 0;
for (const name of ['drawArrays', 'drawElements', 'drawArraysInstanced',
                    'drawElementsInstanced', 'drawRangeElements']) {
    const draw = WebGL2RenderingContext.prototype[name];
    WebGL2RenderingContext.prototype[name] = function (...args) {
        window.__draws += 1;
        return draw.apply(this, args);
    };
}
"""


def test_home_and_launch_shell_in_real_chrome(
    pg_dsn: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from playwright.sync_api import sync_playwright

    import codaf.runtime as runtime

    monkeypatch.setattr(runtime, "COMPONENTS", runtime.build_component_registry())
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    port = _free_port()
    origin = f"http://127.0.0.1:{port}"
    shots = Path(os.environ.get("CODAF_CUJ_SCREENSHOT_DIR", str(tmp_path / "shots")))
    shots.mkdir(parents=True, exist_ok=True)
    started = threading.Event()
    holder: dict[str, Any] = {}

    # The loopback mock IdP only stands in for the workspace host the runtime needs; the shell
    # itself makes no backend calls.
    with serve_http(SecureCodeIdP()) as ws:

        async def _serve() -> None:
            async with await psycopg.AsyncConnection.connect(pg_dsn, autocommit=True) as prep:
                await prep.execute("DROP SCHEMA IF EXISTS codaf CASCADE")
            settings = load_settings(
                {
                    "CODAF_DEV_MODE": "true",
                    "CODAF_OWNER_USER": "owner-147",
                    "CODAF_APP_HOST": f"127.0.0.1:{port}",
                    "CODAF_ALLOWED_ORIGINS": origin,
                    "CODAF_PORT": str(port),
                    "CODAF_PATH_A_SOCKET": str(tmp_path / "sock" / "a.sock"),
                    "CODAF_ENABLE_TERMINAL": "false",
                }
            )
            async with bootstrap_runtime(
                settings, dsn=pg_dsn, workspace_host=ws, cred_key="v1:cuj-147-key"
            ) as rt:
                srv = DualListenerServer(
                    settings=settings, webauthn_store=rt.webauthn_store, broker=rt.broker
                )
                rt.attach_to(srv.main_app, srv.path_a_app)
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
                # SwiftShader keeps WebGL2 available in headless Chrome (frontend-motion-3d.md)
                browser = p.chromium.launch(
                    executable_path=CHROME_PATH,
                    headless=True,
                    args=["--no-sandbox", "--enable-unsafe-swiftshader"],
                )

                def _open(
                    size: tuple[int, int], theme: str | None, path: str, reduced: bool = False
                ) -> Any:
                    ctx = browser.new_context(
                        viewport={"width": size[0], "height": size[1]},
                        reduced_motion="reduce" if reduced else "no-preference",
                    )
                    if theme:
                        ctx.add_init_script(
                            f"window.localStorage.setItem('codaf-theme', '{theme}')"
                        )
                    ctx.add_init_script(_CSP_PROBE)
                    ctx.add_init_script(_DRAW_PROBE)
                    ctx.add_init_script(_MOTION_PROBE)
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

                def _check_shell(page: Any, name: str, theme: str, phone: bool) -> None:
                    page.locator(".pf-page").wait_for()
                    assert page.evaluate("document.documentElement.dataset.theme") == theme
                    assert page.locator(".codaf-shell, .codaf-rail").count() == 0, name
                    # Both families come from the app's own origin under the strict CSP
                    for face in ('600 18px "DM Sans"', '400 16px "DM Mono"'):
                        loaded = page.evaluate(
                            "async (f) => (await document.fonts.load(f)).length", face
                        )
                        assert loaded > 0, f"{face} did not load ({name})"
                    style = page.evaluate(
                        """() => {
                            const cs = (s) => getComputedStyle(document.querySelector(s));
                            const bar = document.querySelector('.pf-bar').getBoundingClientRect();
                            return {
                                ground: cs('.pf-page').backgroundColor,
                                markFont: cs('.pf-mark').fontFamily,
                                markWeight: cs('.pf-mark').fontWeight,
                                barTop: bar.top, barHeight: bar.height,
                                nav: cs('.pf-bar-nav').display,
                            };
                        }"""
                    )
                    assert style["ground"] == GROUND[theme], name
                    assert style["markFont"].startswith('"DM Sans"'), name
                    assert style["markWeight"] == "700", name
                    assert (style["barTop"], style["barHeight"]) == (0, 68), name
                    assert style["nav"] == ("none" if phone else "flex"), name
                    violations = page.evaluate(_SHELL_VIOLATIONS_JS)
                    assert violations == [], f"Layout overflow in {name}: {violations[:5]}"

                    # The workstation's button:hover skin must not reach the shell's toggle
                    toggle = page.get_by_test_id("theme-toggle")
                    toggle.hover()
                    hovered = page.evaluate(
                        """() => {
                            const cs = getComputedStyle(document.querySelector('.pf-theme-toggle'));
                            return [cs.backgroundColor, cs.borderTopColor, cs.borderRadius];
                        }"""
                    )
                    assert hovered == ["rgba(0, 0, 0, 0)", RING_STRONG[theme], "3px"], name
                    page.mouse.move(1, 400)

                def _check_home(page: Any, theme: str) -> None:
                    # Keyboard (§15): the Tab order, and the 2px ink outline at 3px offset on
                    # every interactive element down to the close's vertex
                    page.locator("body").focus()
                    seen: list[str] = []
                    while True:
                        page.keyboard.press("Tab")
                        focused = page.evaluate(_FOCUSED_JS)
                        if focused is None or (seen and focused[0] == seen[0]):
                            break
                        assert focused[1:] == ["solid 2px 3px", INK[theme]], focused
                        seen.append(focused[0])
                        if len(seen) == len(HOME_TAB_ORDER):
                            assert seen == HOME_TAB_ORDER
                            # Focus on a readout row isolates its marks (Codex: runs 3 and 5)
                            page.locator(".pf-readout-row").nth(1).focus()
                            page.wait_for_function(_MARKS_SETTLED_JS)
                            opacity = page.evaluate(_MARK_OPACITY_JS)
                            assert opacity == {
                                "run-1": "0.25",
                                "run-2": "0.25",
                                "run-3": "1",
                                "run-4": "0.25",
                                "run-5": "1",
                                "stop-a": "0.25",
                                "stop-b": "0.25",
                            }, opacity
                            page.locator(".pf-readout-row").nth(4).focus()
                    # The sections' track links, then the close's field and vertex
                    assert seen[-6:] == [
                        "Connected ISV",
                        "MCPM",
                        "Built-On",
                        "Delta Sharing",
                        "What do you want validated?",
                        "Launch the agent",
                    ], seen
                    page.locator("body").focus()
                    page.evaluate("window.scrollTo(0, 0)")
                    # Leaving restores at once
                    assert set(page.evaluate(_MARK_OPACITY_JS).values()) == {"1"}

                    # Pointer: a hovered row isolates its marks; a hovered run lights its row
                    page.locator(".pf-readout-row").nth(2).hover()
                    page.wait_for_function(_MARKS_SETTLED_JS)
                    opacity = page.evaluate(_MARK_OPACITY_JS)
                    assert [k for k, v in opacity.items() if v == "1"] == ["stop-a"], opacity
                    x, y = page.evaluate(_RUN_POINT_JS, "run-1")
                    page.mouse.move(x, y)
                    on = page.locator(".pf-readout-row.is-on th")
                    on.first.wait_for()
                    assert on.all_inner_texts() == ["Claude Code"]
                    page.mouse.move(1, 880)
                    on.first.wait_for(state="detached")

                    # A guardrail row crossing the middle of the viewport lights its ring (§6.3)
                    page.locator(".pf-layer").nth(1).evaluate(
                        """(el) => window.scrollTo(0, el.getBoundingClientRect().top + scrollY
                            - innerHeight / 2 + el.offsetHeight / 2)"""
                    )
                    page.wait_for_function(
                        "() => document.querySelector('.pf-wedge').dataset.ring === '2'"
                    )
                    ring = ".pf-wedge .pf-det > g:nth-of-type(2) > .pf-det-ring"
                    page.wait_for_function(
                        f"() => document.querySelector('{ring}').getAnimations().length === 0"
                    )
                    lit_ring = page.evaluate(
                        f"""() => {{ const cs = getComputedStyle(document.querySelector('{ring}'));
                            return [cs.stroke, cs.strokeWidth]; }}"""
                    )
                    assert lit_ring == [INK[theme], "2px"], lit_ring
                    page.evaluate("window.scrollTo(0, 0)")
                    page.wait_for_function("() => !document.querySelector('.pf-wedge[data-ring]')")

                    # A chip cross-fades the quadrant highlight in 200 ms (§9)
                    page.get_by_role("button", name="MCPM").click()
                    quads = ".pf-stage .pf-det-quad"
                    page.wait_for_function(
                        f"() => [...document.querySelectorAll('{quads}')]"
                        ".every((q) => q.getAnimations().length === 0)"
                    )
                    lit_quads = page.evaluate(
                        f"""() => Object.fromEntries([...document.querySelectorAll('{quads}')]
                            .map((q) => [q.dataset.track, getComputedStyle(q).opacity,
                                         getComputedStyle(q).transitionDuration])
                            .map(([t, o, d]) => [t, `${{o}} ${{d}}`]))"""
                    )
                    assert lit_quads == {
                        "connected_isv": "0 0.2s",
                        "mcpm": "0.09 0.2s",
                        "built_on": "0 0.2s",
                        "delta_sharing": "0 0.2s",
                    }, lit_quads

                    # Submit carries the typed text and the pressed track to Launch (#150 reads
                    # it), in a view transition that leaves the detector, the field, the vertex
                    # and the chips where they are while the vertex ring expands (§9)
                    field = page.get_by_role("textbox", name="What do you want validated?").first
                    field.fill("Validate my MCP server for acme")
                    boxes = page.evaluate(_STAGE_BOXES_JS)
                    field.press("Enter")
                    page.wait_for_function("() => location.hash === '#launch'")
                    page.locator('.pf-page[data-page="launch"]').wait_for()
                    motion = page.evaluate("window.__motion")
                    assert (motion["vt"], motion["fire"]) == (1, 1), motion
                    after = page.evaluate(_STAGE_BOXES_JS)
                    # Launch's chip row has a fifth chip ("Not sure yet"), so only its width grows
                    after[".pf-stage .pf-chips"][2] = boxes[".pf-stage .pf-chips"][2]
                    assert after == boxes, (boxes, after)
                    draft = page.evaluate("sessionStorage.getItem('pf-launch-draft')")
                    assert json.loads(draft) == {
                        "text": "Validate my MCP server for acme",
                        "track": "mcpm",
                    }

                for page_id, path in (("home", "/"), ("launch", "/#launch")):
                    for view, size in views(VIEWS).items():
                        for theme in THEMES:
                            name = f"{page_id}-{view}-{theme}"
                            ctx, page = _open(size, theme, path)
                            assert page.locator(".pf-page").get_attribute("data-page") == page_id
                            if page_id == "home":
                                # The lazy three.js scene takes over the detector's box (#151)
                                page.locator('.pf-det-box[data-renderer="webgl"]').wait_for()
                                # The collision plays once, then everything is still (§9)
                                page.wait_for_function(_COLLISION_SETTLED_JS)
                            _check_shell(page, name, theme, phone=size[0] <= 900)
                            if page_id == "home" and view == "1440x900" and theme == "light":
                                # Still one named image: the SVG, with the canvas hidden from AT
                                det = page.locator(".pf-det-box")
                                assert det.get_by_role("img").evaluate("e => e.tagName") == "svg"
                                assert "Illustrative run" in det.get_by_role("img").get_attribute(
                                    "aria-label"
                                )
                                assert det.locator("canvas").get_attribute("aria-hidden") == "true"
                                # The collision drew the runs on once and was still by about 2 s.
                                # The timeline is 1.92 s from the layout effect that sets
                                # data-collision; the observer records it only at the end of
                                # that commit task, which a slow runner stretches (1.78 s seen in
                                # CI), and GSAP's chunk and software GL can add time at the end.
                                motion = page.evaluate("window.__motion")
                                states = [state for state, _ in motion["collision"]]
                                assert states == ["playing", None], motion["collision"]
                                took = motion["collision"][1][1] - motion["collision"][0][1]
                                assert 1500 <= took < 8000, took
                                assert any(0 < d < 1 for d in motion["draws"]), "nothing drew on"
                                # Nothing moves at rest, so nothing is drawn
                                drawn = page.evaluate("window.__draws")
                                page.wait_for_timeout(1000)
                                assert drawn > 0
                                assert page.evaluate("window.__draws") == drawn, "draws at rest"
                            page.screenshot(path=str(shots / f"147-{name}.png"))
                            if page_id == "home":
                                page.screenshot(
                                    path=str(shots / f"149-{name}-full.png"), full_page=True
                                )
                            if page_id == "home" and view == "1440x900" and theme == "light":
                                _check_home(page, theme)
                            csp.extend(page.evaluate("window.__csp"))
                            ctx.close()

                # Reduced motion (§9): the finished picture at once on the SVG renderer, no draw-on,
                # and the vertex switches to Launch with no transition and no ring expansion
                ctx, page = _open((1440, 900), "light", "/", reduced=True)
                page.wait_for_timeout(500)
                assert page.locator(".pf-det-box").first.get_attribute("data-renderer") == "svg"
                assert page.locator(".pf-det-box canvas").count() == 0
                assert page.evaluate("window.__draws") == 0
                assert page.locator(".pf-det [data-draw], .pf-det [style*='dash']").count() == 0
                page.screenshot(path=str(shots / "152-home-1440x900-light-reduced.png"))
                field = page.get_by_role("textbox", name="What do you want validated?").first
                field.fill("Validate acme")
                page.get_by_role("button", name="Launch the agent").first.click()
                page.locator('.pf-page[data-page="launch"]').wait_for()
                motion = page.evaluate("window.__motion")
                assert motion == {"collision": [], "draws": [], "fire": 0, "vt": 0}, motion
                csp.extend(page.evaluate("window.__csp"))
                ctx.close()

                # Between the two breakpoints the bar still fits (links hidden or not)
                for path in ("/", "/#launch"):
                    for width in (901, 1024, 1080, 1081, 1180):
                        ctx, page = _open((width, 768), "light", path)
                        violations = page.evaluate(_SHELL_VIOLATIONS_JS)
                        assert violations == [], f"Overflow {path} {width}px: {violations[:5]}"
                        nav = page.evaluate(
                            "getComputedStyle(document.querySelector('.pf-bar-nav')).display"
                        )
                        # Home drops its five links below 1080px; Launch keeps its one link
                        assert nav == ("none" if path == "/" and width <= 1080 else "flex"), width
                        ctx.close()

                # Round trip with nothing stored: the OS preference is followed, then kept
                ctx = browser.new_context(
                    viewport={"width": 1440, "height": 900}, color_scheme="dark"
                )
                ctx.add_init_script(_CSP_PROBE)
                page = ctx.new_page()
                page.on("pageerror", lambda e: page_errors.append(str(e)))
                page.on(
                    "console",
                    lambda m: console_errors.append(m.text) if m.type == "error" else None,
                )
                page.goto(origin + "/", wait_until="networkidle")
                page.locator('.pf-page[data-page="home"]').wait_for()
                assert page.evaluate("document.documentElement.dataset.theme") == "dark"
                page.get_by_role("button", name="Switch to light theme").click()
                assert page.evaluate("localStorage.getItem('codaf-theme')") == "light"

                page.get_by_role("link", name="Open workstation").click()
                page.locator(".codaf-shell").wait_for()
                assert page.evaluate("location.hash") == "#workspace"
                assert page.evaluate("document.documentElement.dataset.theme") == "light"
                assert page.locator(".codaf-topbar-title").inner_text() == "Chat"
                # #144's header control still mounts in the workstation
                page.get_by_role("button", name="Sign in with secure code").wait_for()
                page.screenshot(path=str(shots / "147-workstation-from-home.png"))

                page.locator("a.codaf-brand-home").click()
                page.locator('.pf-page[data-page="home"]').wait_for()
                assert page.locator(".codaf-shell").count() == 0

                page.goto(origin + "/#launch", wait_until="networkidle")
                page.locator('.pf-page[data-page="launch"]').wait_for()
                page.get_by_role("link", name="How it works").click()
                page.locator('.pf-page[data-page="home"]').wait_for()
                assert page.evaluate("location.hash") == "#home"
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
