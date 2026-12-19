# Home/Launch Package 5: Event Display, WebGL Renderer (#151)

Verified while building the three.js upgrade of the detector. Design spec:
`docs/superpowers/specs/2026-12-18-partyfact-home-launch-design.md` §8.3, §8.4, §9. Builds on
`event-display-148.md` (geometry and the SVG renderer) and follows `frontend-motion-3d.md`.

## API (`frontend/src/home/eventDisplay/`)
- `EventDisplay({ model, className? })` is a drop-in for `EventDisplaySvg`: swap the import and
  the tag. It renders `div.pf-det-box[data-renderer=svg|webgl]`, which fills its parent exactly as
  the SVG does, with the full `EventDisplaySvg` inside it and, while WebGL is live,
  `canvas.pf-det-gl[aria-hidden]` under the SVG.
  - One difference: `className` goes on the box, not on the `svg`. A selector such as `.x.pf-det`
    would no longer match; descendant selectors (`.x .pf-det-run`) still work.
- The SVG is always mounted. It is the first paint and the fallback, and it stays the `role="img"`
  picture with the `describeEvent()` name in both modes. Once the scene has painted,
  `[data-renderer="webgl"]` rules in `home.css` paint the SVG's drawn marks `transparent` (stroke
  and fill). The quadrant names, ring numbers and stop keys stay visible.
  - **Transparent paint, not `opacity: 0`.** A transparent paint still hit-tests, so Home's
    hover on a run works unchanged. `opacity` stays free for Home's `data-dim` isolation, which
    the scene reads back and #166's CUJ asserts. A `stroke` animation (Launch's ring-1 pulse)
    still shows over the canvas.
  - The first version used `opacity: 0`. Once #166 landed, isolation dims a group's *children*
    (`[data-dim] > *`), and `opacity: 0` overrode them, so nothing could read the isolation back.
- Home's stage and Launch mount `EventDisplay`. The guardrails wedge in `HomeSections` stays on
  `EventDisplaySvg`: it is `aria-hidden` and does not need a second WebGL context.
- `eventScene.ts` is the only Home/Launch module that imports `three`. Its surface is
  `createEventScene({ canvas, context, palette, model, size, onFirstFrame, onLabels })` and the
  handle `setModel` / `setPalette` / `setSize` / `setVisible` / `setPointer` / `setDrag` /
  `setMarkOpacity` / `dispose`.

## Lifecycle rules, as built
- **Nothing WebGL before first paint.** The effect waits two `requestAnimationFrame`s, then
  creates the canvas and the WebGL2 context by hand and calls `import("./eventScene")`. In the
  first version the chunk request started at 72 ms, before the first contentful paint at 80 ms.
  LCP was not delayed, but software GL context creation is main-thread work.
- The renderer flips to `webgl` from the scene's `onFirstFrame` inside `flushSync`. The canvas's
  first frame and the SVG giving way are then committed in the same task and land in one paint.
  A plain `setState` from a rAF callback is scheduled by React's scheduler and can lose that
  race, showing both drawings for a frame.
- The component stays on the SVG for a null context, `prefers-reduced-motion` (§9: SVG renderer
  only; also live, through `useSyncExternalStore` on the media query), and a failed chunk.
- On context loss it drops to the SVG at once (`flushSync` here too), removes the dead canvas and
  rebuilds on a new one after 1.5 s. After more than two losses inside any 30 s (timestamps, not a
  window that slides from the last loss) it stays on the SVG until remount. This is the
  `FactoryCanvas3D` pattern, verified in Chrome with `WEBGL_lose_context`.
- **Theme:** a `MutationObserver` on `<html data-theme>` re-reads the `--pf-*` tokens from the box
  (custom properties inherit from `.pf-page`) and recolours the materials. Nothing is rebuilt, so
  no shader is relinked.
- **Hover isolation, mirrored:** Home (#166) sets `data-dim="all"` or `data-dim="line"` on the
  `g[data-mark]` groups. home.css then fades the children to 25 % over 150 ms, and `line` keeps a
  run's result block lit. For each mark the component reads `getComputedStyle().opacity` of the
  run line and of the block or bars, each multiplied by the group's own opacity, and passes
  `{ line, block }` to `setMarkOpacity`. A drafted run's read-back line already includes its 55 %.
  - A read is scheduled on the next frame after any attribute or child-list change inside the
    SVG, any `transitionrun`, or any `pointerover` / `pointerout` / `focusin` / `focusout` on
    the document. The document events cover an isolation class set on an ancestor and a 0 ms
    fade-out, which fires neither a transition nor a mutation inside the SVG.
  - Reads repeat every frame while an animation runs on or inside a `[data-mark]` group. An
    infinite pulse elsewhere in the SVG, such as Launch's ring-1 `pf-ring-pulse`, does not keep
    that loop alive. An earlier version counted transition events, and that count stuck above zero
    when a mark was removed mid-fade.
  - The scene dims a run's line and its blocks by mixing them toward `--pf-ground`, which equals
    CSS opacity over the ground. Limit: over another surface (for example a detector on
    `--pf-fill`), a dimmed or drafted run shows a ground-tinted stripe where it crosses a fill.
- Picking stays with the DOM. The transparent SVG run paths are the hover targets. At the 7° / −5°
  rest tilt a run's end drifts at most a few px from its path.
  A three.js ray test was not built, because isolation is owned by package 3.
- `.pf-det-gl` has `pointer-events: none` and the SVG is stacked above it in both modes. During
  the chunk download the canvas would otherwise have covered the SVG's hit targets.
- **For package 6:** in WebGL mode the SVG's drawn marks are painted transparent.
  - An animation of `stroke` or `fill` still shows over the canvas, as Launch's ring-1 pulse
    does, because animations outrank the transparent rule.
  - A draw-on that animates `stroke-dashoffset` would not show, because the stroke underneath it
    is still transparent. That motion needs a scene hook, or must play before the renderer flips
    (at least two frames after first paint, plus the chunk load).

## Scene, as built
- World units are viewBox units, x right, y up (the SVG's y negated), with the front rim in the
  z = 0 plane. The camera orbits the origin at distance `410 / tan(6°)` (12° vertical FOV, "meet"
  fit for non-square boxes), so with no tilt the front plane lands exactly on the SVG.
- Rings 1–5 are cylinders `0.18 r` deep: open walls, plus back rims in a fainter mix. Following
  §8.3, the run folder (352 / 392) stays flat. With walls and back rims on it too, the bottom of
  the picture went heavy against the shots.
- Module bands are curved slabs, one merged geometry for the front faces and one for the sides,
  rather than instanced quads. Every ring's segments have their own curvature, and a straight quad
  facets the inner rings by about 1.5 px.
- **Runs, blocks and bars draw with `depthTest: false`**, in order after everything else. With a
  depth test, each helix (which drifts back `0.12 × arc length`) is cut wherever it passes behind a
  band slab, which reads as a dashed run.
- The y flip reverses triangle winding, so every mesh is `DoubleSide`. The first render had no
  core, no band fronts and no quadrant highlight, because they were back-face culled.
- The quadrant highlight is pre-mixed (`--pf-ring-strong` at 9 % over `--pf-ground`), opaque and
  drawn first, rather than transparent. Drawn transparent and last, it tinted the runs behind it.
- Fat-line widths are CSS px, so they are scaled by `min(w, h) / 820` to match the SVG's strokes
  at the 390 px phone size.
- **Use an exact critically damped spring, not an integrated one.** With `dt` clamped to 50 ms and
  software GL at about 10 fps, semi-implicit Euler ran at half speed and took over 2 s to settle,
  which showed up as 153 draws/s "at rest". The closed form `(c1 + c2·t)·e^(−ωt)` (ω = 14.5,
  done at 0.02° and 0.5°/s) settles in about 0.6 s of wall-clock time at any frame rate.

- **An empty model must not call `scene.add()`.** Spreading Launch's empty mark list into
  `scene.add(...[])` makes three log "Object3D.add: object not an instance of THREE.Object3D" to
  the console. The secure-code CUJ and the Home shell CUJ (zero console errors) caught it once
  Launch mounted `EventDisplay`.

## Bundles
- A second lazy module importing `three` makes Rollup split it into a shared chunk, named after
  whichever export it saw first (`Line2-*.js`). `vite.config.ts` now names it `three` through
  `manualChunks`. It is still fetched only by the two dynamic imports.

## Verification (2026-12-19, headless Chrome + SwiftShader, no GPU on the Arca)
- Draw calls: 18 per frame (budget 60). The first mount issues 23 (5 shader warm-up draws and one
  frame). At rest: 0 per second, after load, after a pointer sweep, after a drag release and after
  a theme flip. The CUJ asserts the at-rest zero.
- Frame rate under SwiftShader (CPU rasteriser), 1440×900, DPR 2, 1640² drawing buffer, MSAA:
  median frame 133 ms while tilting. This says nothing about an integrated GPU: the scene is
  about 8.4k triangles and 2.9k fat-line segments in 18 draws, but the 60 fps budget was **not**
  measured on a GPU here.
- With Home (#166) mounting `EventDisplay`: LCP 84 ms is the headline (`.pf-display`), and the
  scene chunks are requested at 89 ms, after first paint. LCP does not wait for three.js.
- Bundle against `b9bab7f` (main with #149, #150 and #168): main JS gzip 127.51 → 129.88 kB
  (+2.37), CSS gzip 15.77 → 15.88 kB (+0.11). The lazy cost on the first Home or Launch visit is
  `eventScene` 3.79 kB plus the shared `three` 138.39 kB. `factoryScene` itself is now 3.09 kB,
  down from 141.07 kB when it carried three.
- Screenshots: `CODAF_CUJ_SCREENSHOT_DIR=.factory/code-a-f/cuj-screenshots/151 uv run --no-sync
  pytest -m chrome tests/test_e2e_home_shell_147.py -n 0` writes the Home shots with the WebGL
  renderer.
- jsdom does not inherit custom properties to descendants. A theme test must put the
  token-declaring class on the box itself, and must not pick a value that equals the fallback.
- Vitest 3's `vi.useFakeTimers()` fakes `requestAnimationFrame` too. The context-loss tests fake
  only `setTimeout`, `clearTimeout` and `Date`, so the two-frame deferred mount still runs.
