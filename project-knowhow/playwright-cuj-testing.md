# Playwright Real-Browser CUJ Verification Know-How

Every user-facing CoDAF feature and security boundary (CSP, Untrusted Agent Question rendering, A2UI surfaces, WebSocket terminal I/O, CSRF flows, Postgres persistence) MUST be verified end-to-end in a **real headless Google Chrome browser via Playwright** — not jsdom mocks alone.

## Zero-Download Setup on Arca
- `/usr/bin/google-chrome` (`/opt/google/chrome/google-chrome`) is pre-installed on Databricks Arcas. Do NOT run `playwright install chromium` (blocked by Arca's external egress firewall).
- `playwright==1.65.3` is a dev dependency in `uv.lock`, so the AGENTS.md §4 dev install (`uv export --frozen --dev`) installs it. CUJs are `@pytest.mark.chrome` and run with `CODAF_REQUIRE_CHROME=1 uv run --no-sync pytest -m chrome` (see [`test-split-chrome-xdist.md`](test-split-chrome-xdist.md)).
- Launch Chrome directly with `executable_path="/usr/bin/google-chrome"` and `args=["--no-sandbox"]`:
  ```python
  browser = p.chromium.launch(
      executable_path="/usr/bin/google-chrome",
      headless=True,
      args=["--no-sandbox"],
  )
  ```

## Standard E2E CUJ Verification Cycle (`tests/test_e2e_floor_cuj.py`)

Since S9 (#249) the Floor is the only UI and `tests/test_e2e_floor_cuj.py` is the one UI CUJ file (its first-session CUJ carries the CSP, XSS and persistence proofs below); `tests/test_e2e_playwright_cuj.py` is only a forwarding shim for the CI Agent Bricks step. See [`floorplan-s9-249.md`](floorplan-s9-249.md).

1. **Build fresh SPA assets first:** `cd frontend && npm test -- --run && npm run build`.
2. **Boot real dependencies:**
   - Session-scoped real embedded PostgreSQL 16.2 (`pgserver==0.1.4`) via `pg_dsn` fixture.
   - Real `DualListenerServer` (`uvicorn` TCP serving `frontend/dist/` + all FastAPI routers + pre-bound `0600` Path A Unix socket) on an ephemeral free TCP port.
3. **Assert real browser invariants on every cycle:**
   - **Zero console errors & zero uncaught page errors** (this caught a real `/favicon.ico` 404 in Chrome!).
   - **Real Chrome CSP enforcement:** inject `<img src="https://evil.example/tracking-pixel.gif">` via `page.evaluate` and assert `window.addEventListener("securitypolicyviolation", ...)` fires with `img-src`.
   - **Real XSS / phishing inertness:** give agent-written text adversarial markup (the first session's blocked call carries `<img src=x onerror=window.__xss=1>` in its reason), assert `window.__xss === undefined` and zero `<a>`/`<img>` inside the card. An approvable command itself can't carry markup: the app's `assess()` refuses anything not plain to read.
   - **Real end-to-end persistence:** click real UI buttons (sign in, send a turn, approve a proposal, hold to allow, answer, deny, turn on skills, pause new runs) and query **real PostgreSQL 16.2** afterward to confirm durable DB state.
   - **Capture visual screenshots:** pass `CODAF_CUJ_SCREENSHOT_DIR` pointing into git-ignored `.factory/code-a-f/cuj-screenshots/` and visually inspect PNGs before opening the PR.
4. **Iterate until green:** if Playwright surfaces any layout, 404, CSP, WebSocket, or persistence issue, fix it with a regression test, commit atomically, and re-run the full CUJ cycle.

## A full-page screenshot can take the focus (#598)
- While Chrome takes `page.screenshot(full_page=True)`, the page is laid out at 1x1 for a moment, and the page's own code can run then: on a plain page under CPU load, the `change` event of `matchMedia("(max-width: 640px)")` came with `matches` true in 5 of 30 shots, and code that ran then saw `innerWidth` 1 (Chrome 156).
- In the app the agent panel then counts as on a phone. It covers the Floor with `inert`, and the control that had the focus there loses it. After the shot the Floor is back, but the focus stays on `body`. At one point of the validation journey, 12 of 50 shots under CPU load took the focus off Undo, and 0 of 40 with no load. That is why CI saw it and a laptop did not.
- So after a shot, never send a key to whatever has the focus (`page.keyboard.press`). Check where the page put the focus before the shot, then press the control by name (`locator.press` focuses it first). The `inert` was gone every time the screenshot call returned (50 of 50).
- To see it every time: `page.set_viewport_size({"width": 1, "height": 1})` and back, in place of the shot.
