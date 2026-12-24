# The floating agent composer (#265) and the open panel (#291)

The agent panel's pill (its closed size, S2 `floorplan-s2-agent-panel-210.md`) rests in the
window's bottom-right corner, and the owner may move it. Dock, Wide and Full are unchanged.

## The bug: the pill took the dock's gutter offset
- `.fp-agent` sets `right: var(--fp-agent-right)`, where `--fp-agent-right` is
  `max(24px, (100% - 1168px) / 2)`: the right edge of the dock's gutter beside the centred
  720 + 48 + 400 stage. The pill rule (`[data-size="pill"]`) overrode `top` and `width` but not
  `right`, so the pill sat at the gutter's corner. Owner's screenshot: 3346 device px at DPR 2 is
  1673 CSS px, so `(1673 - 1168) / 2` is about 252 CSS px, or about 505 device px, in from the edge.
- Fix: the pill has its own `--fp-pill-inset` (24 px; 16 px below 1180 px, as the dock's
  margins) for `right` and `bottom`. `useComposerSpot`'s `margin` (`roomy ? 24 : 16`) must
  match it.
- **Also found:** on a phone the pill was 360 px wide, not spanning the bottom: the desktop
  `.fp-agent[data-size="pill"] { width: 360px }` (0,2,0) beat the phone `.fp-agent
  { width: auto }` (0,1,0). The phone pill rule now sets `width: auto` itself.

## Where things are
- `frontend/src/floor/composerSpot.ts` (pure, `composerSpot.test.ts`): `Offsets` are the CSS
  `right` / `bottom` (the pill grows upward). A moved pill is kept as a `Spot`, its distance
  from the **nearer** side and the nearer top or bottom, so a resize keeps it near the same
  edges. `spotOf` returns null in the corner (a drop in the corner is the reset). `clampOffsets`
  keeps the margin from every edge and stays under the 56 px bar; a window too small for the
  pill gets the corner. `parseSpot` takes only `{x: left|right, dx, y: top|bottom, dy}` with
  finite numbers from 0 to 100 000 (anything else in `localStorage["pf-agent-pill-spot"]`
  is ignored).
- `frontend/src/floor/useComposerSpot.ts`: the hook (viewport, box, drag, keys, glide,
  storage). Enabled only for the pill, and never on a phone, where the sheet places it and no
  inline style is set.
- `AgentPanel.tsx`: `data-floats` / `data-moving` on the aside, the frame handlers on the aside,
  the pill head (grip, preview, "Reset position"), and the pill-to-dock flight.

## Mechanics worth knowing
- **The frame** is the aside less `textarea, input, a, .fp-composer, button:not(.fp-agent-grip)`
  (the grip is the frame). Pointer capture goes on the aside. A move under 4 px is a click.
  `dblclick` is checked against the same selector, because a double-click in the field selects
  a word.
- **Viewport:** `documentElement.clientWidth/clientHeight` (a fixed element's box, without the
  scrollbar). jsdom gives 0, so it falls back to `innerWidth/innerHeight` (1024 x 768). The
  box is `offsetWidth/offsetHeight` (transforms don't change it). Both are read in a layout
  effect when the pill starts floating, then on `resize` and from a `ResizeObserver` on the pill
  and on `<html>` (a scrollbar coming or going changes `clientWidth` with no resize event;
  guarded, jsdom has none).
- **Not while held (found in review).** The first-run gate holds the panel (`held`, it renders
  nothing) while the runs load and through the walkthrough. A hook enabled while held measured
  no element, and nothing re-ran it when the pill appeared, so a stored spot was clamped with a
  0 x 0 pill (off-screen by its own width). `floats` includes `!held`. The unit test stubs
  `HTMLElement.prototype.offsetWidth/offsetHeight` for `.fp-agent` only.
- **A resize re-renders a render later.** The resize listener's `setState` is a default-lane
  update, so `page.evaluate` right after `set_viewport_size` can read the old place. (The
  `matchMedia` flip at 1180 px is synchronous, through `useSyncExternalStore`.) The CUJ waits
  for the clamped place with `wait_for_function("() => …")`.
- **Glide (reset over `--dur-3`, an arrow step over `--dur-1`) is a FLIP through the panel's
  one `MotionScope`.** Measure `from` before the state change; that includes any in-flight
  transform, so a held arrow key stays continuous. Measure `to` inside `scope.play`, after it
  has reverted the previous tween. `scope.play` returns false under reduced motion, so there is
  no glide and nothing to branch on. The stretch, the hand-off and the glide share the scope,
  so a new one reverts the last.
- **The pill-to-dock flight** reuses the first-run hand-off's `handoffFrom` (the foot's rect).
  It is captured only when the open or close will really change the size (`flyFrom`). A rect
  left behind by a no-op would fly a later, unrelated transition from a stale place.
- **Phone:** the focused bay is a `position: fixed` sheet, so the stage's `padding-bottom: 160px`
  never reached it, and its end sat under the pill. `agentPanel.styles.css` pads it from
  `.fp-shell:has(> .fp-agent[data-size="pill"]) .fp-row.fp-run[data-focused]`, which leaves
  `runs.styles.css` alone.

## A CUJ flake seen under load (not this change's code path)
- At load average 35 to 50 on 8 cores, `_check_cell_227`'s `_quiet(page) == (0, 0)` failed
  some runs ("frames at rest" or "after the pulse": about 91 frame requests in 1.5 s, draws 0).
  The panel was docked, so none of the pill code ran. Instrumented, every frame request came
  from GSAP's own ticker re-requesting itself. GSAP sleeps its ticker only on a GC frame, every
  `autoSleep` (120) frames, once nothing is active. On a slow machine that can be more than
  `_settle`'s 400 ms draw-quiet window after the last tween. At load average 25 the test passed
  3 of 3. If it recurs, wait for the ticker to sleep before `_quiet`; don't widen `_quiet`.

## Verifying
- `npm run dev:fake -- --port <free>`, `#floor?fake=runsInFlight` with
  `localStorage["pf-agent-panel"] = "pill"`; `#floor/run/run_08conn?fake=runsInFlight` at
  390 x 844 for the phone sheet.
- CUJ: `_check_floating_composer_265`, run from the end of
  `test_floor_first_session_in_real_chrome` (that install has a shipped run to focus). It drags
  from the grip's centre with `page.mouse`, double-clicks the frame at `position={"x": 4, "y": 60}`
  (the foot's padding, beside the field), and switches to reduced motion mid-page with
  `page.emulate_media(reduced_motion="reduce")`. Wait for `.fp-agent-preview` before measuring:
  the pill grows when the conversation's last reply arrives, which moves a top-anchored spot's
  `bottom`.

## The open panel (#291)
- **The same bug, open.** Dock and Wide kept `--fp-agent-right`, the stage gutter's offset
  (about 320 px in at the owner's 1718 CSS px). It is now `var(--space-5)` (16 px below 1180 px).
  From 1180 px up a 400 px dock at the right edge never reaches the 720 px Floor column
  (they would meet only below 1120 px), so its "no shadow beside the Floor" still holds.
- **One hook, two instances.** `useComposerSpot` takes `storageKey`, `isFrame` and `lockY`. The
  open panel's frame is `headFrame` (inside `.fp-agent-head`, not a button except the grip) and
  its key `pf-agent-panel-spot`. `lockY` pins `bottom` to the margin in `clampOffsets`, and the
  hook then sets only `right` inline, so CSS keeps the panel's `top` and `bottom` (its height).
  Setting `bottom` inline without `top: auto` would have resized it instead of moving it. Both
  instances' handlers sit on the aside; each checks its own `enabled` (pill, or Dock / Wide;
  never Full, a phone, or while held).
- **Pointer capture retargets the double-click.** The press calls `setPointerCapture` on the
  aside, so Chrome fires the following `click` and `dblclick` at the aside, not the header. The
  pill's frame includes the aside, so #265 never noticed. `onDoubleClick` hit-tests
  `document.elementFromPoint(clientX, clientY)` instead (jsdom has none; there the target is
  the real one).
- **Always from the right edge (found in review).** The pill keeps the nearer side, but an
  open panel kept from the left grew rightwards on every width change (the edge drag jittered,
  Wide revealed from the wrong side). With `lockY`, `spotOf` always stores `x: "right"`.
- **A segmented control clips the focus ring.** `.fp-agent-sizes { overflow: hidden }` cut off
  `--focus-ring`'s 2 px-out outline (and on the pressed ink it was ink on ink). The ring is drawn
  inside (`outline-offset: -3px`), in Canvas on the pressed size.
- **Out of the Floor's way.** `uncover` (a run chip, the rail, a card's run link) closes a moved
  dock that overlaps `.fp-floor` to the pill, as on a narrow screen; at the edge it stays docked.
- **Focus that loses its button.** ⌘. to Full unmounts the header grip and Reset position, and
  Chrome drops focus to `<body>` without a blur. A layout effect on `movable` moves it to the
  pressed size when focus was last on one of them.
- **Merge the inline style.** The edge drag's `--agent-drag-w` and the spot's `right` share
  the aside's `style`; replacing one with the other made a moved panel jump back to the edge
  mid-resize.
- **Header width.** At 400 px the moved header holds the grip, "Agent", "Reset position", the
  three sizes and two icon buttons only with a 4 px gap (the CUJ asserts
  `scrollWidth <= clientWidth`).


## The flaky header double-click in the #291 CUJ (#309)
- **Symptom.** About 1 CI run in 10 failed `_check_open_panel_291` at the header's double-click:
  `home` was still `right: 324`, inline `324px`, with the spot still stored (the double-click
  did nothing), and a re-run passed. Locally it passed 20 of 20 at load average 35 to 40 on 8
  cores: under load the steps are slower than the animation, so the race never happens there.
  On CI the test is alone on the runner by step 8, and fast.
- **Cause: a reveal left running.** Dock to Full starts the widening reveal, `clip-path:
  inset(0 0 0 952px)` to `0` over `--dur-3` (420 ms, `EASE_OUT`, so the last 40 px take about
  230 ms). Full back to Dock returned early ("narrowing is instant") and never ended it, so for up
  to about 300 ms the 400 px dock's left side was clipped. Clipped is un-hittable:
  `elementFromPoint` there returns an element of the Floor (`.fp-stage`). The CUJ clicks Dock and double-clicks the title
  inside that window. Playwright retries until the title's centre is hittable (a fractional
  point, 753.72), but `onDoubleClick` hit-tests again at the `dblclick`'s integer `clientX`
  (753). With the clip edge in that sub-pixel band the press reached the header and the
  double-click hit the Floor, so it was ignored. A real owner who clicks Dock right after Full
  saw the dock's left side missing, and a click there went to the Floor.
- **Fix.** Narrowing or closing calls `scope.dispose()`, which reverts everything the panel's one
  scope was still animating (the reveal, a glide, a flight), so the smaller size really is
  instant. Closing's own flight still plays: its effect comes after and calls `scope.play`. On a
  phone the effect returns first (no reveal plays there). `scope.play` reverts what the scope was
  animating; an early return doesn't. A tween the next state doesn't replace must be ended.
- **Reproducing it.** Slow GSAP's clock (it reads `Date.now`) with an init script, `Date.now =
  () => t0 + (real() - t0) / 100`, click Full then Dock, wait until the clip edge sits between
  `floor(cx)` and `cx` of the title, then double-click: the CI failure every time. A CUJ that
  passes under load and fails on fast CI points at a transition longer than the steps.
- **Still sub-pixel (not fixed here).** `onDoubleClick` hit-tests at the `dblclick`'s whole-pixel
  `clientX`, so a double-click within 1 px of another edge beside the title could still be
  ignored. Keeping the press's own `e.target` from `onPointerDown` would remove that.
- **GSAP in jsdom.** Stub `matchMedia` (not reduced motion) and `await loadGsap()`. A `fromTo`
  writes its start state at once, so a unit test can read `style.clipPath` right after the click
  (`AgentPanel.test.tsx`, "ends a widening's reveal when the panel narrows before it lands").
