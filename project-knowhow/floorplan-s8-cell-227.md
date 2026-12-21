# Floorplan S8: the live Cell (#227)

The focused bay's three.js Cell (Floorplan spec §4.3). Builds on S1's SVG Cell
(`floorplan-s1-209.md`) and evolves Home's scene (`event-display-webgl-151.md`) without editing it.

## Where things are (`frontend/src/cell/`)
- `runToCellModel.ts` (pure): `RunView` → `CellModel` (`agent`, `heading`/`rho` from the bay
  number, `progress` 0–6, `started`, `waiting`, `guards`, `block`, `finished`, `description`).
  Progress: queued 0 (core), sandbox 1, working `2 + 2·min(1, events/40)`, publishing 5,
  shipped 6 (the band). It is not the detector's `EventModel`: one run, no lettered branches.
- `cellGeometry.ts` (pure): S1's 100-unit numbers (`CORE`, `RINGS`, `BAND`, `TICK`),
  `reachRadius`, `lineLength` / `linePoint` / `lineAngle` (exact points on `runArc`'s circle),
  and `layoutCell`. **Both renderers draw from it**: `floor/CellGlyph.tsx` (SVG) and
  `cellScene.ts` (WebGL). A guardrail mark sits exactly where the line crosses its ring
  (analytic `lineAngle`, not S1's first-sample-past-the-radius).
- `cellScene.ts`: the only `cell/` module that imports `three`, reached by `import()`; it
  shares the named `three` chunk with `eventScene`. Handle: `setModel`, `setPalette`,
  `setSize`, `setVisible`, `setPointer`, `pulse()`, `dispose()`.
- `LiveCell.tsx`: mounted once, in `RunDetail` (the one swap). Styles: `floor/cell.styles.css`
  (it must live under `floor/` and match `*.styles.css` for `styles.test.ts`'s fp-* coverage).

## The scene, as built
- **A funnel, not a straight barrel.** Each ring's wall runs from the front plane (z = 0) back
  to a floor `-22·(1 − r/41)`: deepest at the Sandbox, level at the band. The run's line lies on
  that floor (z from its point's radius), so it climbs out through every ring's back rim, and
  guardrail marks sit on their ring's floor where the line crosses. Blocks are 2.5-unit slabs
  on the flat band.
- **The focus dolly is a dolly zoom.** It starts at a 1.5° lens with no tilt (the plan view:
  within a third of a pixel of the SVG, so the SVG → canvas hand-off shows no jump) and moves the
  camera in while widening the lens to 26°, keeping the front plane's size, then settles at
  10° / −6° tilt. Distance is interpolated in log space. Springs: the exact critically damped
  one, ω = 8; the dolly value settles at 1e-4 (a 0.02 threshold in [0, 1] would snap visibly).
- **Everything is `depthTest: false`, ordered by `renderOrder`** (walls, back rims, front rims,
  line, glint, core, guards, head, block): S1's paint order. Only the ping is transparent.
  - A transparent material leaves the opaque list (it is drawn after every opaque object,
    whatever its `renderOrder`), and toggling `transparent` changes the program (`OPAQUE`
    define). A transparent `DoubleSide` mesh is drawn in two passes (double the draws) unless
    `forceSinglePass`. So fades of marks were dropped: guardrail marks and blocks just appear.
- **The glint** is a second `Line2` on the line's own geometry with one dash
  (`gapSize: 1e5`): visible where `mod(d + dashOffset, P) ≤ dashSize`, so a head at world length
  `at` is `dashOffset = dashSize − at`; `dashSize` grows from the core's edge. Dash mode discards
  the end caps, so a wide "glow" dash reads as a pale rectangle: a small disc (the packet) leads
  instead. World lengths come from a cumulative-length table of the samples.
- **`pulse()`** plays a 280 ms core flash in the agent's colour, a 420 ms linear glint, then a
  420 ms ping from the head (`onPulse(true/false)` → `data-pulse="playing"` on the box). It is
  ignored while hidden or before the first frame: nothing queues.
- **No frames at rest needs a value check in `setModel`.** Every poll of the runs view makes a
  new model object; the scene compares a picture key (not the words) and returns without a frame.
- Warm-up compiles four program variants (opaque solid and dashed fat lines, the transparent
  ping line, the basic mesh) and draws them once before the canvas shows.
- A finished run (`in_review`, `done`, `failed`, `cancelled`, `closed_unmerged`) gets no dolly
  and no tilt: one frame (12 draws after the 4 warm-up draws, measured).

## LiveCell rules
- S1's SVG `CellGlyph` (described, 200 px) is always mounted: first paint, every fallback, and
  the `role="img"` picture. In WebGL mode it is `opacity: 0` (not `visibility`, which would drop
  it from the accessibility tree).
- SVG only under reduced motion, at `(max-width: 640px)` (the Floor's phone breakpoint, spec:
  "on a phone the Cell is the SVG picture"), without WebGL2, and after a lost context (rebuilt
  after 1.5 s, at most twice per 30 s, as Home).
- **One context for the app**: a module-level lease. A live Cell that mounts releases the
  holder first (which drops to its SVG); teardown is idempotent.
- `eventCount` = the view's count plus the stream's newer events (the same number the station
  track uses). `usePulse` pulses only above the count it opened with, the first at once, then at
  most one per 500 ms (a burst ends in one trailing pulse).
- Where the Cell stays SVG and motion is allowed (a phone), a fresh event plays a CSS glint
  (one dash slid by `--cell-glint-from/to` in user units, opacity 0 outside the animation, no
  fill mode) and a ping (animating `r`, so the stroke does not scale). A copy of the core sits
  over the glint's start. Reduced motion hides the layer.
- The pointer tilt is mouse-only and only over the 200 px box.
- `--rule` is `rgba(…)`: the palette reader parses hex and rgb()/rgba() and mixes alpha over
  `--canvas` (three's `Color.setStyle` warns on an alpha it ignores).

## Found in review (#227)
- **A fallback must not replay.** The SVG pulse layer keyed by the pulse count remounted (and
  played) whenever the renderer dropped back to SVG. It now plays only a pulse that arrived while
  the SVG was the picture (`svgPulse`), cleared when the scene takes over.
- **Hiding at rest must not mark the scene dirty.** `setVisible(false)` set `dirty` always, so
  every return to the tab or the viewport drew one frame (12 draws). Now only a scene left
  mid-motion redraws; a change made while hidden marks itself through `request()`.
- **A failed chunk is not a lost context.** The `.catch` called `loseContext()` with the loss
  listener still attached, which scheduled two rebuilds (two more contexts, two more failed
  imports). Remove the listener first. `home/eventDisplay/EventDisplay.tsx` has the same pattern
  and was left alone (an old file this slice must not edit).
- The live count can fall; the pulse mark falls with it. Compare a new progress with the tween's
  target. Re-apply the size on a pixel-ratio change (`matchMedia("(resolution: …dppx)")`).
  Forced colors keeps the SVG. Memoise a `useSyncExternalStore` subscribe per query.

## Measured (headless Chrome, SwiftShader, 2026-12-21)
- At rest after the dolly and after a pulse: **0 GL draw calls and 0 `requestAnimationFrame`
  requests** in 1.5 s windows (the CUJ asserts both). The dolly is ~400 draws (12–15 per frame);
  a pointer sweep draws while it springs, then 0 again.
- Closing the bay: the canvas is removed and every WebGL2 context the page made reports
  `isContextLost()` (the CUJ asserts it). A phone makes no context and never fetches `three`.
- Bundle vs main: entry +13 B gzip, `FloorRoot` +3.0 kB gzip, `cellScene` 4.5 kB gzip (lazy),
  the shared `three` chunk unchanged (136 kB gzip, first focus only).

## The CUJ (`_check_cell_227` in `tests/test_e2e_floor_cuj.py`)
- `_CELL_PROBE` counts draws (`WebGL2RenderingContext.prototype.draw*`), counts rAF requests,
  records webgl2 contexts, and can **hold the page's frames** a set time after
  `data-pulse="playing"` (rAF callbacks are queued, not run), so a screenshot catches the scene
  mid-pulse. Playwright's own polling runs in its utility world and is not counted.
- Pitfalls hit: `page.evaluate` (and `evaluate_handle`) **await a returned Promise**, so arming
  a promise that resolves on a later event deadlocks the test with no timeout; wrap it in a
  function that returns nothing. A `wait_for_function` predicate that returns a Promise did not
  wait for it here: settle with a Python loop over draw counts instead.
- A real event is a `codaf.events` row inserted from the test; the stream (0.25 s poll) brings
  it, and it is fresh because it is newer than the view's `last_event_at`.
- Chrome is launched with `--enable-unsafe-swiftshader` for software WebGL2.
- Killed or timed-out CUJ runs leave `pgserver` postgres processes behind (under the worktree's
  `.venv`): kill only your own.
