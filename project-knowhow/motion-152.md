# Home/Launch Package 6: Motion and MotionSlot (#152)

Verified while adding the §9 motion and the §10 Rive slots to Home and Launch. Design spec:
`docs/superpowers/specs/2026-12-18-partyfact-home-launch-design.md` §9, §10. Builds on
`event-display-webgl-151.md` (the scene mirror), `home-page-149.md` (isolation) and
`launch-page-150.md`.

## Files
- `frontend/src/home/motion.ts`: `PF_EASE` (CSS's `cubic-bezier(0.16, 1, 0.3, 1)`, bisected, for
  GSAP), `BEAT_MS`, `COLLISION` timings, `collisionTimeline()`, `useCollision()`, `fireVertex()`,
  `launchFromHome()` + `peekArrival()` / `clearArrival()`, `SIGNIN_FLASH_MS`, `watchMiddleRow()`.
- `frontend/src/home/MotionSlot.tsx`: `<MotionSlot name inputs>` clones its one fallback child with
  `data-motion-slot`; no wrapper, no runtime (O-5). `MotionSlotInputs` types the §10 contract.
  Slots: the vertex buttons (Home stage, close, Launch), Launch's step-1 circle, the five
  "How a run goes" numbers.
- Scene hooks (additive; no export renamed): `EventSceneHandle.setMarkDraw()` and
  `setSectorOpacity()`, type `MarkDraw`. Any fake scene in a test must implement both, because
  `EventDisplay` calls them unconditionally (#169's topology adapter tests, if they fake the scene).

## Collision (Home, once per session)
- GSAP timeline over plain `{line, block}` objects; `onUpdate` paints the SVG. Run i starts at
  `250 + 70i` ms, draws 900 ms on `PF_EASE`; its block/bars land at start + 1000 ms in 250 ms,
  linear. Timeline 1.92 s (spec "≈ 2.1 s").
- **Hide before first paint, in a layout effect.** GSAP is a lazy chunk, so starting from it alone
  shows the finished picture for a frame or more, then blanks it. The hook paints frame 0 (and sets
  `data-collision="playing"` on `.pf-stage-detector`) synchronously, then plays when GSAP arrives.
  If GSAP fails to load, has not arrived within 1.5 s (a stalled request), or motion is off,
  `settle()` shows the finished picture. If GSAP took longer than 250 ms, the timeline is seeked
  to 250 ms so the first run starts at once.
- SVG paint: `stroke-dasharray: L 2L` with offset `(L + 1)(1 − f)` (the +1 hides the round start
  cap at f = 0; the 2L gap keeps the next dash off the path). Blocks use **`fill-opacity`**, not
  `opacity`, so Home's `data-dim` isolation (children's `opacity`) still works mid-sequence and the
  scene's `readMarkOpacity` is untouched. A drafted run fades in (`stroke-opacity`) instead, so it
  keeps its `3 6` dashes. Everything is cleared at the end (`clearProps` rule).
- Progress is also written as `data-draw` / `data-land` on each `g[data-mark]`. `EventDisplay`
  reads those with its existing mark mirror (mutation → next frame), and the scene draws a line's
  first `ceil(f · 44)` segments via `LineGeometry.instanceCount` (`visible = false` at 0) and hides
  unlanded blocks with a zero-scale instance matrix (and `frustumCulled = false`, so a stale
  bounding sphere never culls them). One frame per change; zero draws at rest after the end.
- `useState` decides "play" once, so StrictMode's effect replay plays it again instead of seeing
  the session flag (`sessionStorage["pf-collision-played"]`) it just wrote.

## Feedback table
- Chip: `EventDisplaySvg` now draws **all four** quadrants (`path.pf-det-quad[data-track]`, the
  pressed one also `.pf-det-sector-on`); home.css transitions opacity 0 ↔ 0.09 in 200 ms. The scene
  builds four sector meshes once and mixes each to the SVG's computed opacity (`marksAnimating`
  now also counts `.pf-det-quad`, so the mirror reads every frame of the fade).
- Vertex press: `.pf-vertex::after` (opacity 0 at rest) animates `inset` from −9px to
  `calc(50% − var(--pf-fire-r))` and fades, 420 ms. `fireVertex()` sets `--pf-fire-r` to
  `detector width × 392 / 820` and `data-fire` on `.pf-beam`. A pseudo-element, so CSS, not GSAP.
  The button never scales.
- Sign-in success (Launch, only from `code` → `signed_in`, never on load): `data-flash="signin"`
  on `.pf-stage` for 650 ms, **derived during render** (state set while rendering), so it lands in
  the same commit as `.is-done`. A first version set it from a layout effect after a
  `void offsetWidth` restart: that reflow resolved the filled circle before the transition rule
  existed, so the 300 ms fill never ran (review finding; the CUJ now waits for a real
  `transitionrun` on `.pf-step-n`, which timed out with the old code). Rings 1–5 run `pf-ring-flash` (strong for 70 of 370 ms) at delays
  0/70/140/210/280 ms; the step circle's fill transitions 300 ms. **No `backwards` fill**: it would
  light every ring at once during its delay. Kept under reduced motion (a colour change). Ring 5 is
  already `--pf-ring-strong`, so its flash shows no change.
- Guardrail rows: `IntersectionObserver` with `rootMargin: "-50% 0px -50% 0px"` (a zero-height
  line; edge-adjacent rows still report `isIntersecting`) → `data-ring` on `.pf-wedge` → that ring
  in ink at 2px, 200 ms. The wedge already draws the A/B bars at full opacity.
- Hover ring growth and the press expansion animate only under
  `prefers-reduced-motion: no-preference`; under reduce the hover ring jumps.

## Home → Launch
- `launchFromHome(go, fromStage)`: a view transition only from the stage, at `scrollY < 1`, at
  `min-width: 901px` (phone stacks Home and Launch differently, and from the close section the
  named stage elements are off screen, so a transition would fly them in). Otherwise Launch fades
  its copy in (GSAP, 200 ms). Reduced motion: `go()` at once, no arrival.
- The update callback must wait for Root's re-render: setting `location.hash` fires `hashchange`
  as a later task. It resolves on `hashchange` + `setTimeout(0)` (React's sync-lane flush is a
  microtask), with a 300 ms fallback.
- `view-transition-name` on `.pf-stage` `.pf-stage-detector`, `.pf-field`, `.pf-vertex`,
  `.pf-chips`. Verified: no pixel change outside a transition. The pseudo-elements hang off `:root`
  and do not see `.pf-page` tokens, so the timing rule writes the curve out, scoped as
  `:root:has(.pf-page)::view-transition-*`. The chip row widens on Launch (fifth chip): its old/new
  images are `width: auto` so neither stretches.
- Launch reads the arrival with `useState(peekArrival)` and clears it in the layout effect
  (StrictMode-safe), then `fireVertex()` (the ring plays in the live new view during the
  transition).

## #169's marks in the scene (after #170 merged)
- #170 drew a `stopped` run's halt block (`.pf-det-halt`) and judge flags (`.pf-det-flag-run`
  branch, `.pf-det-flag` outline bars) only in the SVG, flat, so under tilt and drag they came
  10–20 px loose from their run. The scene now draws them on the helix: halt blocks join the
  amber instanced mesh at the run's end depth; each flag is a branch `Line2` plus one
  `LineSegments2` of its two outlines at 1.5 CSS px, **not** scaled with the box (the SVG stroke
  is `vector-effect: non-scaling-stroke`). Flag keys are anchored after the stops', matching the
  DOM order. The three classes joined the WebGL-transparent list, and `readMarkOpacity` reads
  `.pf-det-flag-run` as the line and `.pf-det-halt` / `.pf-det-flag` as the block.
- Checked on a throwaway dev-server page (removed): at rest, pointer tilt and a full drag, the
  marks stay on their run ends.

## Launch.test focus race (on main too)
- `mount()` returned once the step's `data-state` left `loading`, but the first-status focus
  (§7.4) is a passive effect that can run after that DOM change. Under load it overtook a row's
  own `.focus()` ("signed out with Sign out", "sign-out that fails" failed at random, seen on main
  b3390c7). `mount()` now also waits until something has focus.

## Flaky `gsapMotion.test.ts` (fixed)
- Cause: GSAP's `_lastRenderedFrame` is `undefined` until its ticker has dispatched one frame, and
  until then `_attemptInitTween` lazy-renders a tween's `startAt` (the from-state) on the next tick.
  Whether a frame had dispatched before the first reveal depended on wall-clock timing (> 4.17 ms
  between the ticker's creation and its wake, or a rAF during the async import), so "the reveal
  starts at opacity 0" failed at random. `loadGsap()` now calls `gsap.ticker.tick()` once. The test
  freezes `Date.now`, which reproduces the failure every time without the fix.

## Real-Chrome findings
- `page.wait_for_function("expr")` with a **string expression** is an `eval` in the page when it
  has to poll, and `script-src 'self'` blocks it. It only passed before because the first check was
  already true. Pass `"() => expr"`.
- A `MutationObserver` init-script probe records an attribute set in a React layout effect only at
  the end of that commit task, so its timestamps can trail the code by 100+ ms on a slow CI runner
  (the collision measured 1.78 s against a 1.92 s timeline). Keep timing bounds loose (the CUJ
  uses ≥ 1.5 s).
- A GSAP timeline starts at the global time of the last tick. After a long task it is stale and
  the next tick jumps the timeline forward, so `useCollision` calls `gsap.ticker.tick()` first.
- Playwright's `page.clock.install(time=…)` alone lets time run; add `page.clock.pause_at(…)` and
  step with `run_for(ms)` to capture GSAP frames deterministically (GSAP uses `Date.now` + rAF).
- End states (settled) at 1440×900 and 390×844, light and dark, Home and Launch: pixel-identical to
  main 149d07b (measured before the rebase onto #170, which does not touch Home or Launch). Reduced dark Home: 15 px of anti-aliasing on the vertex edge (1 over 40/255).
- Captures: `.factory/code-a-f/152/frames.py` (fake-clock frames), `endstate.py` (branch vs main
  diff) and `transition.py` were throwaway scripts; the CUJ is `tests/test_e2e_home_shell_147.py`
  (collision, chip, scroll ring, view transition, reduced motion) and
  `tests/test_e2e_secure_code_cuj_138.py` (sign-in flash, submit ring).

## Bundle (against main b3390c7, after #170)
- Main JS gzip 128.22 → 130.32 kB (+2.10), CSS gzip 15.74 → 16.16 kB (+0.42); `eventScene`
  3.79 → 4.31 kB (lazy). This package: +2.52 kB of the §8.4 25 kB (packages 1–5 used about 18.1;
  #170 then removed 1.80).
