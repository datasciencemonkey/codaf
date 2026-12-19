# Frontend Motion (GSAP) & Factory Topology (Three.js) Know-How

Verified while building the motion system (`frontend/src/motion/`) and the Factory Topology strip
(`frontend/src/components/FactoryCanvas3D.tsx` + `factoryScene.ts` + `factoryTopology.ts`).

> **#169:** the Factory Topology strip and its three files are deleted. The workstation now mounts
> the live event display (`live-topology-169.md`), and `home/eventDisplay/eventScene.ts` is the
> only module that imports `three`. The WebGL lessons below still hold; they now apply to
> `EventDisplay` (`event-display-webgl-151.md`).

## Bundles: both libraries stay out of the main entry
- **Only `motion/gsapRuntime.ts` imports `gsap`; only `components/factoryScene.ts` imports `three`.** Everything else reaches them through a dynamic `import()` (`loadGsap()` / `import("./factoryScene")`) or `import type`. Verified chunk sizes: `index` 308 kB (was 293 kB), `gsapRuntime` 71 kB, `factoryScene` 556 kB, `xterm` 333 kB.
- **Named imports inside the lazy module let Rollup tree-shake Three.js** (a 556 kB chunk from a package whose `build/` is over 2 MB unminified). A static `import ... from "three"` anywhere else silently pulls it into `index`.
- `vite.config.ts` sets `build.chunkSizeWarningLimit: 600` for that one deliberate lazy chunk. If `index` ever approaches it, something was imported statically.

## Lockfile after `npm install gsap three @types/three`
- System `python3` on the Arca is **3.6** and cannot parse `scripts/rewrite_lockfiles.py` (`from __future__ import annotations`). Use `uv run --no-sync python scripts/rewrite_lockfiles.py` (or `.venv/bin/python`). A failed run leaves `npm-proxy.cloud.databricks.com` URLs in `package-lock.json`, which `audit_marketplace_build.py` rejects.
- `gsap` ships under GreenSock's "Standard no-charge license", not MIT — relevant for the Marketplace listing review.

## jsdom: never touch a canvas or a motion runtime
- jsdom has no `WebGL2RenderingContext` and no `matchMedia`. `canRenderWebGL()` gates on both **before** `canvas.getContext()` is called (calling it prints "Not implemented" to stderr). `hasMotionRuntime()` gates `loadGsap()` the same way, so unit tests run with zero motion and zero stderr.
- To test real GSAP behaviour in Vitest, stub `matchMedia` with `vi.stubGlobal`, `await loadGsap()`, then land tweens deterministically with `gsap.getTweensOf(el).forEach((t) => t.progress(1))` inside `act()` (see `motion/useMotion.test.tsx`). GSAP mutates the vars objects it receives, so snapshot them at call time when asserting on tween properties.

## Three.js under CoDAF's CSP and in headless Chrome
- `script-src 'self'` is enough: Three.js r187 and GSAP 3.15 use no `eval`, workers, or remote assets. The scene uses no textures, so `img-src 'self' data:` is never exercised.
- **Create the WebGL2 context yourself and pass it in** (`new WebGLRenderer({ canvas, context })`). If `getContext("webgl2")` returns `null`, skip the renderer entirely; letting Three.js create the context logs `console.error` on failure, which fails the CUJ's zero-console-error assertion.
- Headless `/usr/bin/google-chrome --no-sandbox` **does** provide WebGL2 (ANGLE → SwiftShader), so the CUJ exercises the real scene; assert `data-renderer="webgl"` on `[data-testid="factory-topology"]`.
- **A very wide strip needs a long lens.** At ~8:1 a 28° vertical FOV gives a ~125° horizontal FOV and solids near the edges smear to twice their width. `FOV_DEG = 3` with `CAMERA_DISTANCE = 110` keeps the horizontal half-angle near 11°; scale depth with the distance to keep parallax.
- **Fat lines (`Line2` / `LineMaterial`):** `linewidth` is CSS px and resolution is set automatically. `alphaToCoverage: true` stipples overlapping joins on tight corners — leave it off and rely on the context's MSAA. Dashes are measured in *world* distance, so a line that travels in depth gets far too many; supply `instanceDistanceStart/End` in CSS px instead of calling `computeLineDistances()`.
- **Disposing the last material that uses a shader frees its GL program.** A dispose-then-rebuild of the graph therefore recompiled every shader on each topology change (a ~100 ms main-thread stall under SwiftShader). `factoryScene.ts` compiles **and draws once** one keeper material per shader variant at start-up and holds them until `dispose()`; a probe that wraps `WebGL2RenderingContext.prototype.linkProgram` confirmed 4 links at init and 0 afterwards across pause, theme, resize and relink.
- Render on demand. The RAF loop runs only while something moves; it stops when the worker is paused, under `prefers-reduced-motion`, when the strip is off screen (`IntersectionObserver`), and while a modal scrim is open (`suspended`) — an animating canvas under `backdrop-filter` forces a re-blur every frame.
- Build packets and spin from `node.active` (would carry work if the worker were live), not `node.flowing`. Rebuilding without them on pause makes them vanish instead of easing to rest. If no node is `active` the scene does not loop at all (measured: 0 GL draw calls/s vs ~1,300–1,800/s live).
- **A fold point needs hysteresis.** The strip folds to its summary bar below 560px, and the map is 86px taller than the bar. With classic scrollbars a page that only overflows with the taller map folds, loses its scrollbar, unfolds, and repeats — creating and destroying a WebGL context each time. It unfolds only at 584px (`FABRIC_UNFOLD_MARGIN`).
- **Context loss:** drop to the SVG immediately, remove the dead canvas, and rebuild on a fresh canvas after 1.5s (a lost context cannot be reused). More than two losses inside 30s leaves the SVG in place until the strip remounts. Verified in Chrome with `WEBGL_lose_context.loseContext()`.
- **Unit-testing the WebGL lifecycle in jsdom:** `vi.mock("./factoryScene")` with a recording fake, stub `WebGL2RenderingContext`, `HTMLCanvasElement.prototype.getContext`, `matchMedia` and `ResizeObserver`, and settle the lazy import with `await act(() => vi.dynamicImportSettled())` (`FactoryCanvas3D.webgl.test.tsx`). Each assertion there was checked by mutating the component and watching the test fail.

## GSAP patterns that held up
- One `gsap.context()` per choreographed region, replaced on every `play()` (`createMotionScope`). A long-lived context keeps every finished tween it ever created, which is unbounded in a workstation left open for days.
- Every tween ends with `clearProps`, so "no choreographed element has an inline `opacity` or `transform`, and the nav pill sits on the active item" is an exact settled signal. `tests/test_e2e_playwright_cuj.py::_capture` waits on it instead of sleeping.
- **A `ResizeObserver` fires once on `observe()`.** Re-creating it in the same effect that starts a slide cancels the slide immediately; `useNavIndicator` ignores reports that leave the active item's box unchanged.
- Measure the nav pill with `getBoundingClientRect()`, not `offsetTop/offsetWidth`: those round to whole px, nav rows are 34.25px tall, and the pill ended up half a pixel off its item.
- State a component resets when it opens (the palette's query) must be reset while rendering, not in an effect: the reveal's layout effect runs first and would stagger the previous list's rows.
- Palette commands are matched by substring on label and group, and Enter runs the first match. No built-in command may contain "factory", or typing it stops jumping to the first Factory entry (`App.test.tsx` guards this).
- Never apply `transform: scale()` to a pressed button: the hit box shrinks under a pointer near its edge, `mouseup` lands outside, and the click is lost.
- Overlays that play an exit stay mounted for ~130 ms: set `inert` and `pointer-events: none` for that window so the UI underneath is usable and Playwright's next click is not intercepted.

## Playwright details the CUJ now depends on
- Clicking an element that is still moving makes Playwright retry with alternate scroll alignments, which can leave the document scrolled. A `full_page` screenshot of a scrolled page draws the sticky rail and top bar mid-document, so `_capture` resets `window.scrollTo(0, 0)` first.
- The CUJ launches Chrome with `--enable-unsafe-swiftshader` so WebGL2 stays available on Chrome builds that no longer fall back to software GL by themselves; without WebGL2 the `data-renderer="webgl"` wait would time out even though the app degrades correctly.
- "The canvas exists" is already true before a viewport resize. To wait for the strip to re-lay itself out, wait for `canvas.width === Math.floor(strip.clientWidth * min(devicePixelRatio, 2))`.
- Impeccable's `motion-capture` verb scrubs CSS/WAAPI animations only; JS-timer animation (GSAP) is not stepped. For real evidence, sample the CDP screencast (`Page.startScreencast`) in wall-clock time.

## Theme tokens changed here
- Dark `--accent` is now a **fill** (`#cf3320`, white text 5.06:1) and `--accent-ink` (`#f67360`) is the **text/icon** colour; the old single `#e54d38` failed AA both ways (white-on-fill 3.85:1, ink on tint 3.53:1). Use `--accent-ink` for any accent-coloured text, `--accent` only behind `--on-accent`. *(Superseded by #161: `--accent` is Lava `#ff3621` with Navy `--on-accent` in both themes; see `workstation-reskin-161.md`.)*
- Buttons take their background from `--control` instead of a `:root[data-theme="dark"] button:not(...)` override. That override outranked every component rule, which hid the selected state of the segmented mode switch, filter chips and terminal tabs in dark mode.
