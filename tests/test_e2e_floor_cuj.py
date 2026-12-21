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
- Needs you (S4, #212): on seeded approvals, approve a run, hold to allow a command, answer a
  question and deny a command; each card collapses to its receipt and the database holds the
  decision, bound to what the card showed. It boots its own server through ``_live_floor``.
  The motion pass (S7, #228) rides the same flow: the approve's card frame collapses into its
  receipt, the run it launched (the reply's run id on the receipt) arrives as a bay, and then
  nothing is left running (no ghost frame, inline style, document animation or
  requestAnimationFrame call); under reduced motion the answer and the deny reach their
  receipts with no animation at all.
- The runs surface (#209, S1) on runs seeded into the live Postgres across two repos: numbered
  bays with station tracks, the Sandbox said in plain words while its URL is null, the repo
  chips filtering the runs, repo lanes, and a focused bay whose activity arrives over the real
  ``/api/runs/<id>/stream`` SSE; Escape closes it.

- The agent panel (S2, #210), on ``_live_floor`` with the orchestrator's model call mocked: a
  message sent from the docked panel streams back a five-column table through the real turn
  route and SSE stream, the panel stretches to Wide over the dimmed, inert Floor without taking
  focus, the next (narrow) reply brings it back to the dock, and on a phone the pill opens into
  a bottom sheet.
- The Agent sheet (S5, #223), signed in on an in-memory Unity Catalog (``FakeUc``): choose where
  skills are stored, turn on the built-in skills (the 57 publish), add a SKILL.md upload, read
  it as plain text and approve it (bound to ``bundle_sha256``), then pause new runs.
- The first-run tutorial (S6, #224), on an empty install: the Floor is five stations, both
  sign-ins inline and the request beam running into an empty detector (its send button on the
  core); connecting both fills Connect, an example fills the composer, the Lava send hands the
  first message to the agent panel through the real turn route and the Floor takes its normal
  shape under the track; "What the rings are" opens the Guardrails sheet, and "Skip the
  walkthrough" ends it for good.
- The live Cell (S8, #227) in the focused bay: the three.js chunk loads only on focus, the
  scene takes over from S1's SVG Cell (still the named picture), issues no GL draw call and
  requests no frame at rest, moves only when a real run event arrives over the SSE stream, and
  its WebGL context is lost on purpose once the bay closes. On a phone the Cell stays SVG and
  makes no context.

Later slices (S1 to S6) extend this file; S9 folds it into the rewritten CUJs.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import httpx
import httpx2
import psycopg
import pytest

from codaf.config import load_settings
from codaf.github.vault import GitHubTokenVault
from codaf.llm.orchestrator import DEFAULT_ORCHESTRATOR_MODEL
from codaf.protocols import FakeCredentialBroker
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

# Two repos (so the repo bar shows), one run at each kind of station, plus one shipped. No
# worker runs in this harness, so the seeded states hold. Bay numbers follow start order:
# run-ship 01, run-work 02, run-pub 03, run-queue 04. Whether the running run waits on the
# secure-code sign-in is the backend's call (its provider); the bay must say what the view says.
_SEED_209 = """
INSERT INTO codaf.factories (factory_id, team_id, launched_by, owner, name, config) VALUES
  ('f-conn', 't1', 'owner-201', 'owner-201', 'conn',
   '{"intent": "validate partner/conn", "repo": "partner/conn", "harness": "claude",
     "track": "connected_isv"}'),
  ('f-mcp', 't1', 'owner-201', 'owner-201', 'mcp',
   '{"intent": "validate partner/mcp", "repo": "partner/mcp", "harness": "codex",
     "track": "mcpm"}');
INSERT INTO codaf.tickets (factory_id, issue_number, team_id, launched_by, title, body_hash) VALUES
  ('f-mcp', 3, 't1', 'owner-201', 'OAuth instead of PATs', 'h'),
  ('f-conn', 7, 't1', 'owner-201', 'check the User-Agent', 'h'),
  ('f-conn', 8, 't1', 'owner-201', 'pagination on list endpoints', 'h'),
  ('f-conn', 9, 't1', 'owner-201', 'retry on 429', 'h');
INSERT INTO codaf.runs
  (run_id, team_id, launched_by, factory_id, issue_number, attempt, target, harness, state,
   pr_url, pr_number, started_at, last_event_at) VALUES
  ('run-ship', 't1', 'owner-201', 'f-mcp', 3, 1, 'sandbox', 'codex', 'in_review',
   'https://github.com/partner/mcp/pull/12', 12, NOW() - interval '3 hours',
   NOW() - interval '2 hours'),
  ('run-work', 't1', 'owner-201', 'f-conn', 7, 1, 'sandbox', 'claude', 'running', NULL, NULL,
   NOW() - interval '6 minutes', NOW() - interval '20 seconds'),
  ('run-pub', 't1', 'owner-201', 'f-conn', 9, 1, 'sandbox', 'claude', 'publishing', NULL, NULL,
   NOW() - interval '4 minutes', NOW() - interval '10 seconds'),
  ('run-queue', 't1', 'owner-201', 'f-conn', 8, 1, 'sandbox', 'claude', 'queued', NULL, NULL,
   NOW(), NOW());
INSERT INTO codaf.sandbox_attempts
  (sandbox_id, sandbox_name, run_id, attempt_id, team_id, launched_by, factory_id, state,
   launched_at, result_at, deleted_at) VALUES
  ('sb-ship', 'pf-run-ship', 'run-ship', 'a1', 't1', 'owner-201', 'f-mcp', 'launched',
   NOW() - interval '3 hours', NOW() - interval '2 hours', NOW() - interval '2 hours'),
  ('sb-work', 'pf-run-work', 'run-work', 'a1', 't1', 'owner-201', 'f-conn', 'launched',
   NOW() - interval '6 minutes', NULL, NULL),
  ('sb-pub', 'pf-run-pub', 'run-pub', 'a1', 't1', 'owner-201', 'f-conn', 'launched',
   NOW() - interval '4 minutes', NOW() - interval '10 seconds', NULL);
INSERT INTO codaf.events (team_id, launched_by, factory_id, run_id, source, type, data) VALUES
  ('t1', 'owner-201', 'f-conn', 'run-work', 'sandbox', 'tool_call', '{"command": "pytest -q"}'),
  ('t1', 'owner-201', 'f-conn', 'run-work', 'sandbox', 'tool_output',
   '{"text": "12 passed in 3.1s"}');
"""


def _check_runs_surface_209(open_page: Any, origin: str, shots: Path) -> list[str]:
    """The #209 runs surface on the live API; returns the CSP violations it saw."""
    csp: list[str] = []
    for theme in THEMES:
        for name, size in views(VIEWS).items():
            ctx, page = open_page(size, theme, "/#floor")
            page.wait_for_function(_NEXT_SETTLED_JS)
            assert page.locator(".fp-run-bay").count() == 3, name
            assert page.locator(".fp-run-ledger").count() == 1, name
            work = page.locator("[data-run-id=run-work]")
            view = page.evaluate("fetch('/api/floor').then((r) => r.json())")
            needs = next(r for r in view["runs"] if r["run_id"] == "run-work")["needs_you"]
            waits = needs is not None and needs["reason"] == "sign_in"
            caption = "Working · sign in to finish" if waits else "Working · 2 events"
            assert caption in work.inner_text(), name
            assert "Publishing" in page.locator("[data-run-id=run-pub]").inner_text()
            # No Sandbox URL from the backend yet: plain words, never a dead link
            assert "Sandbox running" in work.inner_text()
            assert work.locator(".fp-run-links a").count() == 0
            assert page.evaluate(_FLOOR_VIOLATIONS_JS) == [], name
            page.screenshot(path=str(shots / f"209-runs-{name}-{theme}.png"), full_page=True)

            # Focus a bay: it expands in place and its activity streams over the real SSE
            work.get_by_role("button", name="partner/conn · check the User-Agent").click()
            assert page.evaluate("location.hash") == "#floor/run/run-work"
            detail = page.get_by_role("region", name="Run 02")
            detail.get_by_role("log", name="Activity").wait_for()
            page.wait_for_function("() => document.querySelectorAll('.fp-feed-row').length === 2")
            assert "$ pytest -q" in detail.inner_text()
            assert detail.get_by_role("status").inner_text().strip().lower() == "live"
            page.screenshot(path=str(shots / f"209-focused-{name}-{theme}.png"))
            page.keyboard.press("Escape")
            detail.wait_for(state="detached")
            assert page.evaluate("location.hash") == "#floor"
            csp.extend(page.evaluate("window.__csp"))
            ctx.close()

    ctx, page = open_page(VIEWS["1440x900"], "light", "/#floor")
    page.wait_for_function(_NEXT_SETTLED_JS)
    chips = page.get_by_role("group", name="Show runs for")
    chips.get_by_role("button", name="partner/mcp: 0 unfinished").click()
    assert page.evaluate("location.hash") == "#floor?repo=partner%2Fmcp"
    page.get_by_text("Nothing is running.").wait_for()
    assert page.locator(".fp-run-ledger").count() == 1
    page.get_by_role("radio", name="Repo").check()
    page.locator("[data-lane]").first.wait_for()
    assert page.locator("[data-lane]").evaluate_all("ls => ls.map(l => l.dataset.lane)") == [
        "partner/mcp"
    ]
    chips.get_by_role("button", name="All repos: 3 unfinished").click()
    assert page.locator("[data-lane]").evaluate_all("ls => ls.map(l => l.dataset.lane)") == [
        "partner/conn",
        "partner/mcp",
    ]
    csp.extend(page.evaluate("window.__csp"))
    ctx.close()
    return csp


# Counts every WebGL2 draw call and every requestAnimationFrame the page asks for, records each
# WebGL2 context made, and can hold the page's frames a set time after a pulse starts (so a
# screenshot catches the scene mid-pulse). Playwright's own polling runs in its utility world.
_CELL_PROBE = """
window.__draws = 0; window.__frames = 0; window.__gl = [];
window.__hold = false; window.__holdAt = 0; window.__held = [];
for (const name of ['drawArrays', 'drawElements', 'drawArraysInstanced',
                    'drawElementsInstanced', 'drawRangeElements']) {
    const draw = WebGL2RenderingContext.prototype[name];
    WebGL2RenderingContext.prototype[name] = function (...args) {
        window.__draws += 1;
        return draw.apply(this, args);
    };
}
const getContext = HTMLCanvasElement.prototype.getContext;
HTMLCanvasElement.prototype.getContext = function (type, ...rest) {
    const ctx = getContext.call(this, type, ...rest);
    if (type === 'webgl2' && ctx) window.__gl.push(ctx);
    return ctx;
};
const raf = window.requestAnimationFrame.bind(window);
window.requestAnimationFrame = (cb) => {
    window.__frames += 1;
    return raf((t) => {
        if (window.__hold) { window.__held.push(cb); return; }
        cb(t);
        if (window.__holdAt && t >= window.__holdAt) window.__hold = true;
    });
};
window.__release = () => {
    window.__hold = false; window.__holdAt = 0;
    const held = window.__held; window.__held = [];
    held.forEach((cb) => raf(cb));
};
window.__holdAfterPulse = (ms) => new Promise((resolve) => {
    const watch = new MutationObserver(() => {
        if (document.querySelector('.fp-cell-live')?.dataset.pulse === 'playing') {
            watch.disconnect();
            window.__holdAt = performance.now() + ms;
            resolve(true);
        }
    });
    watch.observe(document.body,
                  {attributes: true, subtree: true, attributeFilter: ['data-pulse']});
});
"""

_THREE_LOADED_JS = (
    "performance.getEntriesByType('resource').some((e) => /\\/three-[^/]*\\.js$/.test(e.name))"
)


def _quiet(page: Any, ms: int = 1500) -> tuple[int, int]:
    """GL draw calls and frame requests over ``ms`` of wall time."""
    before = page.evaluate("[window.__draws, window.__frames]")
    page.wait_for_timeout(ms)
    after = page.evaluate("[window.__draws, window.__frames]")
    return after[0] - before[0], after[1] - before[1]


def _settle(page: Any) -> None:
    """Waits until the page has drawn nothing for 400 ms (a dolly or a pulse has played out)."""
    for _ in range(40):
        if _quiet(page, 400)[0] == 0:
            return
    raise AssertionError("the Cell never came to rest")


def _cell_event(pg_dsn: str, text: str) -> None:
    """One real event for the focused run, as the worker records it; the SSE stream sends it."""
    with psycopg.connect(pg_dsn, autocommit=True) as db:
        db.execute(
            "INSERT INTO codaf.events (team_id, launched_by, factory_id, run_id, source, type,"
            " data) VALUES ('t1', 'owner-201', 'f-conn', 'run-work', 'sandbox', 'tool_output',"
            " %s)",
            (json.dumps({"text": text}),),
        )


def _check_cell_227(open_page: Any, origin: str, shots: Path, pg_dsn: str) -> list[str]:
    """The live Cell (#227) in the focused bay of run-work; returns the CSP violations it saw."""
    csp: list[str] = []
    n = 0
    for theme in THEMES:
        for name, size in views(VIEWS).items():
            phone = size[0] <= 640
            ctx, page = open_page(size, theme, "/#floor")
            ctx.add_init_script(_CELL_PROBE)
            page.reload(wait_until="networkidle")
            page.wait_for_function(_NEXT_SETTLED_JS)
            # The three.js chunk is not in the entry: nothing loads it until a bay is focused
            assert page.evaluate(_THREE_LOADED_JS) is False, name
            page.locator("[data-run-id=run-work]").get_by_role(
                "button", name="partner/conn · check the User-Agent"
            ).click()
            cell = page.locator(".fp-cell-live")
            cell.wait_for()
            # S1's SVG Cell stays the one named picture, in both renderers
            img = cell.get_by_role("img")
            assert img.evaluate("e => e.tagName") == "svg", name
            assert img.get_attribute("aria-label").startswith("Claude Code run at Working"), name
            if phone:
                # A phone keeps the SVG: no canvas, no context, no three.js
                page.wait_for_timeout(500)
                assert cell.get_attribute("data-renderer") == "svg", name
                made = "[window.__gl.length, document.querySelectorAll('canvas').length]"
                assert page.evaluate(made) == [0, 0], name
                assert page.evaluate(_THREE_LOADED_JS) is False, name
            else:
                cell.locator("canvas[aria-hidden=true]").wait_for(state="attached")
                page.locator('.fp-cell-live[data-renderer="webgl"]').wait_for()
                assert page.evaluate(_THREE_LOADED_JS) is True, name
                assert page.evaluate("window.__gl.length") == 1, name
                # The focus dolly plays once, then the scene is still: no draws, no frames
                _settle(page)
                assert _quiet(page) == (0, 0), f"frames at rest in {name}"
            page.screenshot(path=str(shots / f"227-cell-rest-{name}-{theme}.png"))

            # A real run event: the stream brings it, the Cell pulses once, then rests again
            n += 1
            if phone:
                _cell_event(pg_dsn, f"phone event {n}")
                cell.locator(".fp-cell-pulse").wait_for()
                page.wait_for_timeout(230)
                page.evaluate("document.getAnimations().forEach((a) => a.pause())")
                page.screenshot(path=str(shots / f"227-cell-pulse-{name}-{theme}.png"))
                page.evaluate("document.getAnimations().forEach((a) => a.play())")
            else:
                drawn = page.evaluate("window.__draws")
                # Armed, not awaited: it resolves only once the pulse this event starts is playing
                page.evaluate("() => { window.__holdAfterPulse(200); }")
                _cell_event(pg_dsn, f"desktop event {n}")
                page.wait_for_function("() => window.__hold === true", polling=20)
                page.screenshot(path=str(shots / f"227-cell-pulse-{name}-{theme}.png"))
                page.evaluate("window.__release()")
                page.wait_for_function(
                    "() => !document.querySelector('.fp-cell-live').dataset.pulse"
                )
                assert page.evaluate("window.__draws") > drawn, "the event drew nothing"
                _settle(page)
                assert _quiet(page) == (0, 0), f"frames after the pulse in {name}"
            page.get_by_role("region", name="Run 02").get_by_text(f"event {n}").wait_for()

            # Closing the bay releases the GPU: the canvas goes and every context is lost
            page.keyboard.press("Escape")
            cell.wait_for(state="detached")
            assert page.evaluate(
                "[document.querySelectorAll('canvas').length,"
                " window.__gl.every((gl) => gl.isContextLost())]"
            ) == [0, True], name
            csp.extend(page.evaluate("window.__csp"))
            ctx.close()
    return csp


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
                async with await psycopg.AsyncConnection.connect(pg_dsn, autocommit=True) as db:
                    await db.execute(_SEED_209)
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
                    executable_path=CHROME_PATH,
                    headless=True,
                    # Software WebGL2 for the live Cell (#227) on Chrome builds without a fallback
                    args=["--no-sandbox", "--enable-unsafe-swiftshader"],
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
                assert page.locator("[data-run-id=run_08conn]").count() == 0
                assert "acme/connector" not in page.inner_text("body")

                # The old workstation is untouched beside the preview (D7)
                page.goto(origin + "/#workspace", wait_until="networkidle")
                page.locator(".codaf-shell").wait_for()
                assert page.locator(".codaf-topbar-title").inner_text() == "Chat"
                assert page.locator(".fp-shell").count() == 0
                csp.extend(page.evaluate("window.__csp"))
                ctx.close()

                csp.extend(_check_runs_surface_209(_open, origin, shots))
                csp.extend(_check_cell_227(_open, origin, shots, pg_dsn))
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


# --- The shared live server and page helpers (the S4 CUJ uses them; S9 folds the rest in) ----


@contextmanager
def _live_floor(
    pg_dsn: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    app_state: dict[str, Any] | None = None,
    *,
    idp: SecureCodeIdP | None = None,
    **boot: Any,
) -> Iterator[str]:
    """The built SPA on a live ``DualListenerServer`` (real CSP, real Postgres): its origin.

    ``app_state`` is set on the main app's state after the runtime attaches (test seams);
    ``boot`` goes to ``bootstrap_runtime`` (the S2 CUJ mocks the orchestrator's model call);
    ``idp`` lets a test sign in for real (S6: the secure-code IdP's confirmation codes).
    """
    import codaf.runtime as runtime

    monkeypatch.setattr(runtime, "COMPONENTS", runtime.build_component_registry())
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    port = _free_port()
    origin = f"http://127.0.0.1:{port}"
    started = threading.Event()
    holder: dict[str, Any] = {}

    with serve_http(idp or SecureCodeIdP()) as ws:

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
                    # #257: this CUJ mocks the orchestrator's model call; agentbricks is the
                    # default now, and the orchestrator's retirement moves the CUJ to it.
                    "CODAF_MAIN_AGENT": "orchestrator",
                }
            )
            async with bootstrap_runtime(
                settings, dsn=pg_dsn, workspace_host=ws, cred_key="v1:cuj-201-key", **boot
            ) as rt:
                srv = DualListenerServer(settings=settings, broker=rt.broker)
                rt.attach_to(srv.main_app, srv.path_a_app)
                srv.main_app.state.frontend_dist_dir = REPO / "frontend" / "dist"
                for name, value in (app_state or {}).items():
                    setattr(srv.main_app.state, name, value)
                holder.update(loop=asyncio.get_running_loop(), srv=srv)
                task = asyncio.create_task(srv.serve())
                await asyncio.wait_for(srv.ready.wait(), timeout=5.0)
                started.set()
                await task

        thread = threading.Thread(target=lambda: asyncio.run(_serve()), daemon=True)
        thread.start()
        assert started.wait(timeout=20.0)
        try:
            yield origin
        finally:
            srv = holder.get("srv")
            if srv is not None:
                holder["loop"].call_soon_threadsafe(srv.request_shutdown)
            thread.join(timeout=15.0)


def _shots(tmp_path: Path) -> Path:
    shots = Path(os.environ.get("CODAF_CUJ_SCREENSHOT_DIR", str(tmp_path / "shots")))
    shots.mkdir(parents=True, exist_ok=True)
    return shots


class _Seen:
    """What every page logged: console and page errors, CSP violations, foreign requests."""

    def __init__(self) -> None:
        self.console: list[str] = []
        self.page: list[str] = []
        self.csp: list[str] = []
        self.foreign: list[str] = []

    def assert_clean(self) -> None:
        assert self.page == []
        assert self.console == []
        assert self.csp == []
        assert self.foreign == []


# An install past its first-run walkthrough (S6): its Floor opens on the runs, not the tutorial
_PAST_FIRST_RUN = "window.localStorage.setItem('pf-first-run-done', '1')"


def _open_page(
    browser: Any,
    origin: str,
    seen: _Seen,
    size: tuple[int, int],
    theme: str,
    path: str,
    init: str | None = None,
) -> tuple[Any, Any]:
    ctx = browser.new_context(viewport={"width": size[0], "height": size[1]})
    ctx.add_init_script(f"window.localStorage.setItem('codaf-theme', '{theme}')")
    ctx.add_init_script(_CSP_PROBE)
    if init:
        ctx.add_init_script(init)
    page = ctx.new_page()
    page.on("console", lambda m: seen.console.append(m.text) if m.type == "error" else None)
    page.on("pageerror", lambda e: seen.page.append(str(e)))
    page.on(
        "request",
        lambda r: (
            None
            if r.url.startswith(origin) or r.url.startswith("data:")
            else seen.foreign.append(r.url)
        ),
    )
    page.goto(origin + path, wait_until="networkidle")
    return ctx, page


# --- Needs you (S4, #212) ---------------------------------------------------------------------

OWNER = "owner-201"
ALLOWABLE = "rm -rf /tmp/pf-cuj-212-scratch"
NEVER = "databricks apps delete pf-cuj-212"


def _seed_needs_you(pg_dsn: str) -> None:
    """One of each decision a route accepts today: a proposal, two blocked calls, a question,
    and a run's flagged content to dismiss (#236)."""
    with psycopg.connect(pg_dsn, autocommit=True) as db:
        cfg = {"intent": "validate partner/widget", "repo": "partner/widget", "harness": "claude"}
        db.execute(
            "INSERT INTO codaf.factories (factory_id, team_id, launched_by, owner, name, config)"
            " VALUES ('f212', 't1', %s, %s, 'widget', %s::jsonb)",
            (OWNER, OWNER, json.dumps(cfg)),
        )
        db.execute(
            "INSERT INTO codaf.tickets (factory_id, issue_number, team_id, launched_by, title,"
            " body_hash, paths) VALUES ('f212', 3, 't1', %s, 'check the OAuth scopes', 'h3',"
            " '{src/}')",
            (OWNER,),
        )
        db.execute(
            "INSERT INTO codaf.intake (team_id, launched_by, factory_id, source, body, created_at)"
            " VALUES ('t1', %s, 'f212', 'main_agent', '{\"action\": \"launch\", \"issues\": [3]}',"
            " NOW() - interval '3 minutes')",
            (OWNER,),
        )
        for run_id, issue, summary, state in (
            ("run-212-cmd", 1, None, "awaiting_input"),
            ("run-212-ask", 2, "Which OAuth scope should the test use?", "awaiting_input"),
            ("run-212-flag", 4, None, "in_review"),
        ):
            db.execute(
                "INSERT INTO codaf.runs (run_id, team_id, launched_by, factory_id, issue_number,"
                " attempt, target, harness, state, summary, started_at, last_event_at)"
                " VALUES (%s, 't1', %s, 'f212', %s, 1, 'sandbox', 'claude', %s, %s,"
                " NOW() - interval '2 minutes', NOW() - interval '1 minute')",
                (run_id, OWNER, issue, state, summary),
            )
        # The judge flagged (did not block) one tool output: the worker-recorded results event
        results = {
            "judge_flags": [{"tool": "WebFetch", "probability": 0.84, "blocked": False}],
            "judge_flags_total": 1,
            "judge_blocked_total": 0,
        }
        db.execute(
            "INSERT INTO codaf.events (team_id, launched_by, factory_id, run_id, source, type,"
            " data) VALUES ('t1', %s, 'f212', 'run-212-flag', 'run_folder', 'run_results',"
            " %s::jsonb)",
            (OWNER, json.dumps(results)),
        )
        for command, approvable, reason in (
            (ALLOWABLE, True, None),
            (NEVER, False, "Never approvable: PartyFact self-protection (Databricks apps CLI)."),
        ):
            db.execute(
                "INSERT INTO codaf.run_approval_requests (run_id, team_id, launched_by, factory_id,"
                " tool, command, command_sha256, reason, approvable, not_approvable_reason)"
                " VALUES ('run-212-cmd', 't1', %s, 'f212', 'Bash', %s, %s, 'clean up the scratch"
                " dir', %s, %s)",
                (OWNER, command, hashlib.sha256(command.encode()).hexdigest(), approvable, reason),
            )


def _decided(pg_dsn: str) -> dict[str, Any]:
    with psycopg.connect(pg_dsn, autocommit=True) as db:
        intake = db.execute("SELECT state FROM codaf.intake").fetchone()
        ticket_run = db.execute(
            "SELECT state FROM codaf.runs WHERE factory_id = 'f212' AND issue_number = 3"
        ).fetchone()
        calls = dict(
            db.execute(
                "SELECT command, status || ':' || COALESCE(decision_note, '')"
                " FROM codaf.run_approval_requests"
            ).fetchall()
        )
        answers = [r[0] for r in db.execute("SELECT body FROM codaf.messages").fetchall()]
        dismissed = [
            r[0] for r in db.execute("SELECT run_id FROM codaf.judge_flag_dismissals").fetchall()
        ]
    return {
        "intake": intake[0] if intake else None,
        "ticket_run": ticket_run[0] if ticket_run else None,
        "calls": calls,
        "answers": answers,
        "dismissed": dismissed,
    }


# The motion pass (S7, #228): count ghost frames and requestAnimationFrame calls from page load
_MOTION_PROBE = """
(() => {
  const raf = window.requestAnimationFrame.bind(window);
  window.__raf = 0;
  window.requestAnimationFrame = (cb) => { window.__raf++; return raf(cb); };
  window.__ghosts = 0;
  new MutationObserver((ms) => { for (const m of ms) for (const n of m.addedNodes)
    if (n.classList && n.classList.contains('fp-flip-ghost')) window.__ghosts++; })
    .observe(document, { childList: true, subtree: true });
})();
"""

_MOTION_NOW_JS = """() => ({
  ghosts: document.querySelectorAll('.fp-flip-ghost').length,
  styled: [...document.querySelectorAll('[data-flip], [data-tick], .fp-ship-sweep, .fp-mark-ping')]
    .filter((e) => (e.getAttribute('style') || '') !== '').length,
  animations: document.getAnimations().length,
})"""

_STILL = {"ghosts": 0, "styled": 0, "animations": 0}


def _at_rest(page: Any) -> None:
    """Nothing runs at rest: no ghost, inline style or animation, and no frame is asked for."""
    page.wait_for_timeout(2500)  # past GSAP's ticker auto-sleep (120 idle frames)
    assert page.evaluate(_MOTION_NOW_JS) == _STILL
    before = page.evaluate("window.__raf")
    page.wait_for_timeout(1000)
    assert page.evaluate("window.__raf") == before


def test_floor_needs_you_decisions_in_real_chrome(
    pg_dsn: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from playwright.sync_api import sync_playwright

    shots = _shots(tmp_path)
    with _live_floor(pg_dsn, tmp_path, monkeypatch) as origin:
        _seed_needs_you(pg_dsn)
        seen = _Seen()
        with sync_playwright() as p:
            browser = p.chromium.launch(
                executable_path=CHROME_PATH, headless=True, args=["--no-sandbox"]
            )
            for theme in THEMES:
                for name, size in views(VIEWS).items():
                    ctx, page = _open_page(browser, origin, seen, size, theme, "/#floor")
                    needs = page.locator("section[data-section=needs]")
                    needs.wait_for()
                    assert needs.locator("article.fp-card").count() == 5, name
                    assert page.locator(".fp-next-action").count() <= 1, name
                    violations = page.evaluate(_FLOOR_VIOLATIONS_JS)
                    assert violations == [], f"Layout overflow in {name}: {violations[:5]}"
                    shot = shots / f"212-needs-{name}-{theme}.png"
                    page.screenshot(path=str(shot), full_page=True)
                    seen.csp.extend(page.evaluate("window.__csp"))
                    ctx.close()

            ctx, page = _open_page(
                browser, origin, seen, VIEWS["1440x900"], "light", "/#floor", init=_MOTION_PROBE
            )
            needs = page.locator("section[data-section=needs]")
            needs.wait_for()

            def receipt(verb: str) -> str:
                row = needs.locator("li.fp-receipt", has_text=verb)
                row.wait_for()
                return row.inner_text()

            # Approve a run: every ticket at the hash, paths and dependencies on the card
            needs.get_by_role("article", name="Approve this run?").get_by_role(
                "button", name="Approve run"
            ).click()
            assert "check the OAuth scopes" in receipt("Approved")
            # The card's frame closed on its receipt; the run it launched arrives as a bay
            bay = page.locator("li.fp-run-bay", has_text="check the OAuth scopes")
            bay.wait_for()
            launched = needs.locator("li.fp-receipt", has_text="Approved").get_attribute(
                "data-launched"
            )
            assert launched == bay.get_attribute("data-run-id")
            assert page.evaluate("window.__ghosts") >= 1
            _at_rest(page)

            # Hold to allow: the ring closes over 600 ms under a held pointer
            hold = needs.get_by_role("button", name="Hold to allow")
            hold.scroll_into_view_if_needed()
            box = hold.bounding_box()
            assert box is not None
            page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
            page.mouse.down()
            page.wait_for_timeout(300)
            assert hold.get_attribute("data-holding") == "true"
            page.wait_for_timeout(500)
            page.mouse.up()
            assert ALLOWABLE in receipt("Allowed")
            _at_rest(page)

            # Under reduced motion every decision still reaches its receipt, with nothing moving
            page.emulate_media(reduced_motion="reduce")
            ghosts = page.evaluate("window.__ghosts")

            # Answer the question, in plain text
            ask = needs.get_by_role("article", name="The agent asks:")
            ask.get_by_role("textbox", name="Your answer").fill("read:catalog only")
            ask.get_by_role("button", name="Send").click()
            assert "read:catalog only" in receipt("Answered")
            assert page.evaluate(_MOTION_NOW_JS) == _STILL

            # Deny the command that can never be allowed, with a note for the agent
            never = needs.get_by_role("article", name="Allow this command?")
            assert "it would change PartyFact itself" in never.inner_text()
            assert never.get_by_role("button", name="Hold to allow").count() == 0
            never.get_by_role("textbox", name="Note for the agent (optional)").fill("not this one")
            never.get_by_role("button", name="Deny").click()
            assert NEVER in receipt("Denied")

            # Dismiss the flagged content, bound to the results it showed (#220, #236)
            flag = needs.get_by_role("article", name="Review flagged content")
            assert "flagged but let through (score 0.84)" in flag.inner_text()
            flag.get_by_role("button", name="Dismiss").click()
            assert "WebFetch" in receipt("Dismissed")
            assert page.evaluate(_MOTION_NOW_JS) == _STILL
            assert page.evaluate("window.__ghosts") == ghosts
            shot = shots / "212-needs-decided-1440x900-light.png"
            page.screenshot(path=str(shot), full_page=True)
            assert needs.locator("article.fp-card").count() == 0

            # A reload keeps every receipt: the view lists the owner's decisions (#220)
            page.reload(wait_until="networkidle")
            needs = page.locator("section[data-section=needs]")
            needs.wait_for()
            for verb in ("Approved", "Allowed", "Answered", "Denied", "Dismissed"):
                receipt(verb)
            assert needs.locator("article.fp-card").count() == 0
            seen.csp.extend(page.evaluate("window.__csp"))
            ctx.close()
            browser.close()

        decided = _decided(pg_dsn)
    assert decided["intake"] == "approved"
    assert decided["ticket_run"] == "queued"
    assert decided["calls"] == {ALLOWABLE: "approved:", NEVER: "rejected:not this one"}
    assert decided["answers"] == ["read:catalog only"]
    assert decided["dismissed"] == ["run-212-flag"]
    seen.assert_clean()


# --- The agent panel (S2, #210) ---------------------------------------------------------------
# Every wait_for_function takes a function: an expression string is eval'd on the page's polls,
# which the strict CSP (no 'unsafe-eval') rejects (project-knowhow/motion-152.md).

_WIDE_REPLY = (
    "Here is where every run stands.\n\n"
    "| Run | Repo | What it checks | Agent | Evidence |\n"
    "| --- | --- | --- | --- | --- |\n"
    "| 08 | acme/connector | check the User-Agent | Claude Code | PASS |\n"
    "| 07 | acme/connector | OAuth token refresh | Claude Code | PASS |\n"
    "| 06 | acme/mcp-server | MCP tool schema | Codex | WARN |"
)


def _model_reply(request: httpx2.Request) -> httpx2.Response:
    """The orchestrator's one model call per turn: a wide table first, then a short answer."""
    body = json.loads(request.content.decode("utf-8"))
    asked = json.dumps(body["messages"][-1])
    text = _WIDE_REPLY if "compare" in asked else "Glad that helps. Tell me the next repo to check."
    return httpx2.Response(
        200,
        json={
            "id": "msg_cuj_210",
            "type": "message",
            "role": "assistant",
            "model": DEFAULT_ORCHESTRATOR_MODEL,
            "content": [{"type": "text", "text": text}],
            "stop_reason": "end_turn",
            "stop_sequence": None,
            "usage": {"input_tokens": 50, "output_tokens": 40},
        },
    )


_PANEL_JS = """() => {
    const p = document.querySelector('.fp-agent').getBoundingClientRect();
    const stage = document.querySelector('.fp-stage');
    return {size: document.querySelector('.fp-agent').dataset.size, left: p.left, top: p.top,
            width: Math.round(p.width), right: Math.round(window.innerWidth - p.right),
            inert: stage.hasAttribute('inert'),
            focus: document.activeElement?.getAttribute('aria-label') ?? null};
}"""

_SIZE_IS = "() => document.querySelector('.fp-agent').dataset.size === '{}'"


def test_floor_agent_panel_in_real_chrome(
    pg_dsn: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from playwright.sync_api import sync_playwright

    shots = _shots(tmp_path)
    seen = _Seen()
    boot = {
        "broker_override": FakeCredentialBroker(state="RUNNING", remaining_ttl_seconds=22000),
        "orchestrator_transport": httpx2.MockTransport(_model_reply),
    }

    with (
        _live_floor(pg_dsn, tmp_path, monkeypatch, **boot) as origin,
        sync_playwright() as p,
    ):
        browser = p.chromium.launch(
            executable_path=CHROME_PATH, headless=True, args=["--no-sandbox"]
        )

        def _say(page: Any, text: str) -> None:
            box = page.get_by_role("textbox", name="Message to the agent")
            box.fill(text)
            box.press("Enter")

        for theme in THEMES:
            ctx, page = _open_page(
                browser, origin, seen, VIEWS["1440x900"], theme, "/#floor", _PAST_FIRST_RUN
            )
            page.wait_for_function(_NEXT_SETTLED_JS)
            panel = page.get_by_role("complementary", name="Agent")
            # Loaded: the empty conversation, or the one an earlier theme pass left behind
            page.wait_for_function("() => !!document.querySelector('.fp-agent-empty, .fp-turns')")
            # Docked in the gutter: beside the 720 px Floor column, never over it
            docked = page.evaluate(_PANEL_JS)
            floor_right = page.evaluate(
                "document.querySelector('.fp-floor').getBoundingClientRect().right"
            )
            assert (docked["size"], docked["width"], docked["inert"]) == ("dock", 400, False)
            assert docked["left"] >= floor_right + 40, (docked, floor_right)

            _say(page, "compare the runs on the floor")
            page.wait_for_function(_SIZE_IS.format("wide"))
            page.wait_for_function("() => !document.querySelector('.fp-caret')")
            wide = page.evaluate(_PANEL_JS)
            assert (wide["width"], wide["inert"], wide["focus"]) == (
                760,
                True,
                "Message to the agent",
            ), wide
            assert wide["right"] == docked["right"], (wide, docked)
            assert panel.locator(".codaf-table").last.locator("th").count() == 5
            page.wait_for_timeout(500)  # the stretch's clip-path reveal has landed
            page.screenshot(path=str(shots / f"210-agent-wide-1440x900-{theme}.png"))

            # A later narrow reply brings it back to the dock
            _say(page, "thanks")
            page.wait_for_function(_SIZE_IS.format("dock"))
            last = panel.locator(".fp-turn[data-kind=agent]").last.inner_text()
            assert "Glad that helps." in last, last
            assert page.evaluate(_PANEL_JS)["inert"] is False
            page.screenshot(path=str(shots / f"210-agent-dock-1440x900-{theme}.png"))
            seen.csp.extend(page.evaluate("window.__csp"))
            ctx.close()

            # Phone: the pill rests along the bottom, typing opens the bottom sheet
            ctx, page = _open_page(
                browser, origin, seen, VIEWS["390x844"], theme, "/#floor", _PAST_FIRST_RUN
            )
            page.wait_for_function(_NEXT_SETTLED_JS)
            panel = page.get_by_role("complementary", name="Agent")
            pill = page.evaluate(_PANEL_JS)
            assert pill["size"] == "pill" and pill["top"] > 844 - 200, pill
            page.get_by_role("textbox", name="Message to the agent").click()
            page.keyboard.type("c")
            page.wait_for_function(_SIZE_IS.format("dock"))
            sheet = page.evaluate(_PANEL_JS)
            assert (sheet["left"], sheet["width"], sheet["top"]) == (0, 390, 64), sheet
            assert sheet["inert"] is True and sheet["focus"] == "Message to the agent", sheet
            panel.locator(".codaf-table").last.wait_for()
            assert page.evaluate("document.documentElement.scrollWidth <= 390")
            page.screenshot(path=str(shots / f"210-agent-sheet-390x844-{theme}.png"))
            seen.csp.extend(page.evaluate("window.__csp"))
            ctx.close()
        browser.close()


# --- The Agent sheet (S5, #223) ---------------------------------------------------------------

_LINT_MD = b"---\nname: cuj-lint\ndescription: Lint rules for partner repos\n---\n\n<b>Run ruff</b> [first](https://evil.example)\n"

# Nothing in the sheet spills past its panel, and the panel never scrolls sideways
_SHEET_VIOLATIONS_JS = """() => {
    const panel = document.querySelector('.fp-overlay-panel');
    const b = panel.getBoundingClientRect();
    const out = [];
    for (const el of panel.querySelectorAll('*')) {
        const r = el.getBoundingClientRect();
        if (r.width === 0 && r.height === 0) continue;
        if (r.left < b.left - 1 || r.right > b.right + 1) {
            out.push(`${el.className?.baseVal ?? el.className ?? el.tagName}: `
                + `${(el.textContent || '').trim().slice(0, 40)}`);
        }
    }
    if (panel.scrollWidth > panel.clientWidth) out.push('the sheet scrolls sideways');
    return out;
}"""


def _skills_state(pg_dsn: str) -> dict[str, Any]:
    with psycopg.connect(pg_dsn, autocommit=True) as db:
        settings = db.execute(
            "SELECT catalog, schema_name, vendored_status FROM codaf.skills_settings"
        ).fetchone()
        additions = db.execute(
            "SELECT skill_name, status, published_name, bundle_sha256 FROM codaf.skill_additions"
        ).fetchall()
    return {"settings": settings, "additions": additions}


def test_floor_agent_sheet_in_real_chrome(
    pg_dsn: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from playwright.sync_api import expect, sync_playwright

    from codaf.skills.bundle import bundle_from_files
    from codaf.skills.service import SkillsAccess
    from skills_support import FakeUc
    from test_skills_api_187 import _Provider

    uc = FakeUc()
    access = SkillsAccess(
        provider=_Provider(True), workspace_host="https://ws.example", transport=uc.transport()
    )
    shots = _shots(tmp_path)
    with _live_floor(pg_dsn, tmp_path, monkeypatch, {"skills_access": access}) as origin:
        seen = _Seen()
        with sync_playwright() as p:
            browser = p.chromium.launch(
                executable_path=CHROME_PATH, headless=True, args=["--no-sandbox"]
            )
            for theme in THEMES:
                for name, size in views(VIEWS).items():
                    ctx, page = _open_page(browser, origin, seen, size, theme, "/#floor/agent")
                    sheet = page.get_by_role("dialog", name="Agent")
                    sheet.get_by_role("group", name="Added by you").wait_for()
                    violations = page.evaluate(_SHEET_VIOLATIONS_JS)
                    assert violations == [], f"Sheet overflow in {name}: {violations[:5]}"
                    assert page.locator(".fp-next-action").count() <= 1, name
                    page.screenshot(path=str(shots / f"223-agent-{name}-{theme}.png"))
                    seen.csp.extend(page.evaluate("window.__csp"))
                    ctx.close()

            ctx, page = _open_page(
                browser, origin, seen, VIEWS["1440x900"], "light", "/#floor/agent"
            )
            sheet = page.get_by_role("dialog", name="Agent")
            said = sheet.locator(".fp-sheet-said").first

            # Where skills are stored: open by default while unchosen; the schema is the owner's
            turn_on = sheet.get_by_role("button", name="Turn on built-in skills")
            expect(turn_on).to_be_disabled()
            sheet.get_by_role("textbox", name="Catalog").fill("main")
            sheet.get_by_role("button", name="Save", exact=True).click()
            expect(said).to_have_text("Saved.")
            expect(sheet.locator(".fp-where-value")).to_have_text("main.partyfact_owner_201")

            # One click publishes the 57 built-in skills; the sheet reads again until they're on
            turn_on.click()
            expect(said).to_have_text(
                "Built-in skills are on. The agent in chat can read them now.", timeout=30_000
            )
            expect(sheet.locator(".fp-rack-slot[data-status=off]")).to_have_count(0)

            # Add a skill: an upload, checked, then read as plain text and approved
            sheet.get_by_role("button", name="Add a skill").click()
            sheet.get_by_label("A .zip that contains SKILL.md, or a SKILL.md file").set_input_files(
                {"name": "SKILL.md", "mimeType": "text/markdown", "buffer": _LINT_MD}
            )
            sheet.get_by_role("button", name="Check skill").click()
            review = sheet.get_by_role("article", name="cuj-lint")
            expect(review.get_by_role("heading", name="cuj-lint")).to_be_focused()
            expect(review.locator("pre")).to_contain_text("<b>Run ruff</b> [first](https://evil.example)")
            assert review.locator("a, b, img").count() == 0
            expect(review.locator(".fp-review-state").last).to_have_text(
                "What you see here is exactly what you would approve."
            )
            page.screenshot(path=str(shots / "223-agent-review-1440x900-light.png"))
            review.get_by_role("button", name="Approve", exact=True).click()
            expect(said).to_have_text("Added cuj-lint. It applies from the next run.")
            added = sheet.get_by_role("group", name="Added by you")
            expect(added.locator("li", has_text="cuj-lint")).to_contain_text("In use")

            # Pause new runs: the switch holds across a reload, because the server holds it
            sheet.get_by_role("switch", name="Pause new runs").click()
            expect(sheet.get_by_role("switch", name="Pause new runs")).to_have_attribute(
                "aria-checked", "true"
            )
            page.reload(wait_until="networkidle")
            reloaded = page.get_by_role("dialog", name="Agent")
            expect(reloaded.get_by_role("switch", name="Pause new runs")).to_have_attribute(
                "aria-checked", "true"
            )
            page.screenshot(path=str(shots / "223-agent-done-1440x900-light.png"))

            # Reset conversation memory (#236): asked first, saying only the summary goes
            memory = reloaded.get_by_role("region", name="Memory")
            memory.get_by_role("button", name="Reset conversation memory…").click()
            ask = memory.get_by_role("group", name="Reset the agent's memory of your conversation?")
            expect(ask).to_contain_text("This clears only the agent's summary of older messages.")
            expect(ask.get_by_role("button", name="Cancel")).to_be_focused()
            page.screenshot(path=str(shots / "236-memory-ask-1440x900-light.png"))
            ask.get_by_role("button", name="Reset memory").click()
            expect(memory.locator(".fp-sheet-said")).to_have_text(
                "Memory reset. Your runs and the conversation are unchanged."
            )
            seen.csp.extend(page.evaluate("window.__csp"))
            ctx.close()
            browser.close()

        state = _skills_state(pg_dsn)
    reviewed = bundle_from_files([("SKILL.md", _LINT_MD)]).sha256
    assert state["settings"] == ("main", "partyfact_owner_201", "published")
    assert state["additions"] == [
        ("cuj-lint", "published", "main.partyfact_owner_201.cuj-lint", reviewed)
    ]
    finalized = {name for name, row in uc.skills.items() if row.get("finalize_time")}
    assert "main.partyfact_owner_201.cuj-lint" in finalized
    assert len(finalized) == 58
    seen.assert_clean()


# --- First run (S6, #224) ---------------------------------------------------------------------

# The send button sits on the detector's core (Launch's composition): centre to centre, in px
_VERTEX_ON_CORE_JS = """() => {
    const v = document.querySelector('.fp-beam .fp-vertex').getBoundingClientRect();
    const d = document.querySelector('.fp-first-ghost .pf-det').getBoundingClientRect();
    return Math.max(Math.abs(v.left + v.width / 2 - (d.left + d.width / 2)),
                    Math.abs(v.top + v.height / 2 - (d.top + d.height / 2)));
}"""


def _station_is(station: str, state: str) -> str:
    return (
        f"() => document.querySelector('.fp-first-station[data-station={station}]')"
        f"?.dataset.state === '{state}'"
    )


def test_floor_first_run_in_real_chrome(
    pg_dsn: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from playwright.sync_api import sync_playwright

    import codaf.api.floorplan as floorplan

    # The install's required tools are this test's to set, not the host's: CI runners have no
    # `databricks` CLI, so the real probe would say "This install is missing databricks"
    # (FirstRun.test.tsx covers that line). Every required tool is present here.
    monkeypatch.setattr(
        floorplan,
        "inspect_installed_tools",
        lambda: {"databricks": {"binary": "databricks", "required": True, "installed": True}},
    )
    shots = _shots(tmp_path)
    seen = _Seen()
    _GITHUB.update(approved=False, polls=0)
    idp = SecureCodeIdP()
    vault = GitHubTokenVault(client_id="Iv1.cuj-224", transport=httpx.MockTransport(_github))
    boot = {"orchestrator_transport": httpx2.MockTransport(_model_reply)}

    with (
        _live_floor(
            pg_dsn, tmp_path, monkeypatch, {"github_vault": vault}, idp=idp, **boot
        ) as origin,
        sync_playwright() as p,
    ):
        browser = p.chromium.launch(
            executable_path=CHROME_PATH, headless=True, args=["--no-sandbox"]
        )
        for theme in THEMES:
            for name, size in views(VIEWS).items():
                ctx, page = _open_page(browser, origin, seen, size, theme, "/#floor")
                page.locator("section.fp-first[data-mode=stage]").wait_for()
                page.wait_for_function(_station_is("connect", "current"))
                # The cards act: no Lava at rest, and one composer (the agent panel waits)
                assert page.locator(".fp-next-action").count() == 0, name
                assert page.locator(".fp-agent").count() == 0, name
                assert page.get_by_role("textbox", name="Message to the agent").count() == 1
                violations = page.evaluate(_FLOOR_VIOLATIONS_JS)
                assert violations == [], f"Layout overflow in {name}: {violations[:5]}"
                if size[0] >= 1180:
                    assert page.evaluate(_VERTEX_ON_CORE_JS) <= 1.5, name
                page.screenshot(path=str(shots / f"224-first-stage-{name}-{theme}.png"))
                seen.csp.extend(page.evaluate("window.__csp"))
                ctx.close()

        ctx, page = _open_page(browser, origin, seen, VIEWS["1440x900"], "light", "/#floor")
        page.context.grant_permissions(["clipboard-read", "clipboard-write"], origin=origin)
        first = page.locator("section.fp-first")
        first.wait_for()

        # The rings are the guardrails: Home's five layers and what they do not catch
        first.get_by_role("button", name="What the rings are").click()
        sheet = page.get_by_role("dialog", name="Guardrails")
        layers = "Five layers between an agent and your workspace"
        sheet.get_by_role("heading", name=layers).wait_for()
        assert sheet.get_by_role("region", name="What these layers do not catch").is_visible()
        assert page.evaluate("location.hash") == "#floor/guardrails"
        page.wait_for_timeout(500)  # the sheet's entry motion has landed
        page.screenshot(path=str(shots / "224-guardrails-1440x900-light.png"))
        page.keyboard.press("Escape")
        sheet.wait_for(state="detached")

        # Connect: both sign-ins inline, side by side, through the real flows
        gh = first.locator('.fp-dcc[data-provider="github"]')
        db = first.locator('.fp-dcc[data-provider="databricks"]')
        gh.get_by_role("button", name="Connect GitHub").click()
        gh.get_by_text("WDJB-MJHT").wait_for()
        db.get_by_role("button", name="Sign in with a code").click()
        code = db.locator(".fp-dcc-code")
        code.wait_for()
        cards = page.evaluate(_CARDS_JS)
        assert abs(cards["dTop"] - cards["gTop"]) <= 1 and cards["gLeft"] > cards["dRight"], cards
        page.screenshot(path=str(shots / "224-first-codes-1440x900-light.png"))
        for _ in range(50):
            if _GITHUB["polls"] >= 1:
                break
            page.wait_for_timeout(100)
        _GITHUB["approved"] = True
        db.get_by_label("Enter the confirmation code").fill(
            idp.confirmation_code_for(code.inner_text())
        )
        db.get_by_role("button", name="Confirm").click()
        page.wait_for_function(_station_is("connect", "done"), timeout=15_000)
        first.get_by_text("Databricks and GitHub are connected. Runs can start.").wait_for()
        assert "Ask the agent to validate a repo." in page.get_by_test_id("next-line").inner_text()
        # Focus moved on to the composer, the next thing to do
        assert page.evaluate("document.activeElement.classList.contains('fp-beam-input')")

        # An example fills the composer with its repo selected; the owner types over it
        first.get_by_role("button", name="validate org/repo: check the User-Agent").click()
        page.keyboard.type("acme/connector")
        box = page.get_by_role("textbox", name="Message to the agent")
        assert box.input_value() == "validate acme/connector: check the User-Agent"
        # The send is now the single next action: the one Lava element on the screen
        assert page.locator(".fp-beam[data-primary]").count() == 1
        assert page.locator(".fp-next-action").count() == 0
        page.wait_for_timeout(300)
        page.screenshot(path=str(shots / "224-first-ask-1440x900-light.png"))

        # Send: the agent panel takes it through the real turn route; the Floor takes shape
        box.press("Enter")
        panel = page.get_by_role("complementary", name="Agent")
        panel.get_by_text("validate acme/connector: check the User-Agent").wait_for()
        panel.get_by_text("Glad that helps.", exact=False).wait_for(timeout=15_000)
        page.locator("section.fp-first[data-mode=strip]").wait_for()
        page.wait_for_function(_station_is("ask", "done"), timeout=15_000)
        assert page.get_by_role("textbox", name="Message to the agent").count() == 1
        assert page.locator("section[data-section=working]").count() == 1
        violations = page.evaluate(_FLOOR_VIOLATIONS_JS)
        assert violations == [], f"Layout overflow after the send: {violations[:5]}"
        page.wait_for_timeout(500)
        page.screenshot(path=str(shots / "224-first-handed-off-1440x900-light.png"))

        # Skip the walkthrough: it ends for good, a reload included
        page.get_by_role("button", name="Skip the walkthrough").click()
        page.locator("section.fp-first").wait_for(state="detached")
        page.reload(wait_until="networkidle")
        page.wait_for_function(_NEXT_SETTLED_JS)
        assert page.locator("section.fp-first").count() == 0
        assert "gho_cuj211_fake" not in page.content()
        seen.csp.extend(page.evaluate("window.__csp"))
        ctx.close()
        browser.close()

    seen.assert_clean()
