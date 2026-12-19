# Home/Launch Package 2: Event Display, SVG Renderer (#148)

Verified while building the detector that Home (package 3), the WebGL renderer (package 5) and
motion (package 6) build on. Design spec:
`docs/superpowers/specs/2026-12-18-partyfact-home-launch-design.md` §3, §8, §15.

## API (`frontend/src/home/eventDisplay/`)
- `model.ts`: the §8.2 types (`Agent`, `Track`, `EventRun`, `EventStop`, `EventModel`), plus:
  - `ILLUSTRATIVE_EVENT` (Home, `synthetic: true`, track `connected_isv`) and `EMPTY_EVENT`
    (Launch, `track: null`). Launch's pressed chip is `{ ...EMPTY_EVENT, track }`; "Not sure
    yet" is `track: null`.
  - Run ids are `run-1`…`run-5` and stop ids are `stop-a` / `stop-b`.
  - `TRACKS` (id + label, in quadrant order), `AGENT_LABEL`, `LAYER_LABEL`.
  - `summarizeEvent(model)` returns the counts the readout lists: runs per agent, landed,
    drafted and the stops.
  - `describeEvent(model)` returns the accessible name.
- `geometry.ts` is pure numbers with no DOM, so the WebGL scene must use it rather than
  re-derive it.
  - Constants: `VIEW_BOX`, `CORE_RADIUS`, `RING_RADII`, `OUTER_BAND`, `RUN_END_RADIUS` (354),
    `RESULT_RADIUS` (358), `DIVIDER_RADIUS`, `LABEL_RADIUS`.
  - `polar(r, deg)` and `ringRadius(n)`.
  - `runArc(heading, rho, rEnd)` returns `{ points, d, length, end, endAngle }`. `points` are 45
    samples from the centre, for the WebGL line. Use `length` for the draw-on dash offset in
    package 6. A `rho` of 0 gives a straight line.
  - `moduleBand(n)` returns `{ radius, dashArray, rotation, dashOffset, segments }`.
  - `ringNumberAt`, `bandDividers`, `quadrantDividers`, `quadrantSpan(track)`,
    `quadrantPath(track)`, `LABEL_ARCS`, `LABEL_POSITION`.
  - `layoutEvent(model)` returns `{ runs: RunMark[], stops: StopMark[] }`, each mark with its
    placed `arc`. A run's `result` is set only when its state is `landed`. A stop carries its two
    `bars` and `keyAt`.
- `EventDisplaySvg({ model, className? })` renders `svg.pf-det` with `role="img"` and an
  `aria-label` of `describeEvent(model)`. Each run's or stop's marks sit in one
  `g[data-mark=<id>][data-kind=run|stop][data-agent]`. That is the hook for package 3's hover
  isolation: lower the other `[data-mark]` groups to 25 %. A readout row maps to a selector, for
  example Claude Code is `[data-kind=run][data-agent=claude]`. Every colour comes from a `--pf-*` token, so the drawing
  re-themes with no re-render. `usePageTheme()` is only needed by renderers that cannot read CSS
  (WebGL, Rive).
- The `textPath` ids come from `useId()`. Two detectors on one page (the stage and the
  guardrails wedge) therefore never share an id.

## Encodings (§3), as drawn
| Mark | Class |
|---|---|
| Run line, Claude Code / Codex | `pf-det-run pf-det-run-claude` / `…-codex` (2px, round caps) |
| Drafted run | adds `pf-det-run-drafted` (1.5px, `3 6` dashes, 55 % opacity) |
| Landed result | `rect.pf-det-hit`, 28×18 at r 358, turned to the run's end angle |
| Stopped action | the branch line, `text.pf-det-key` at ring + 64, two `rect.pf-det-dep` 44×13 and 27×13 from ring + 2 |
| Pressed track | `path.pf-det-sector-on` (`--pf-ring-strong` at 9 %) and `pf-det-label-on` on its name |

A `running` run is a line with no block. Lava never appears in the detector, because the vertex
button (package 3) is laid over the core.

## Pitfalls
- **Do not draw the module bands with `rotate()`.** The reference turns each dashed band with
  `transform="rotate(11n)"`. In Chrome, `getBoundingClientRect()` of a rotated circle is the
  rotated square's box, up to 41 % wider. At 390px, where the detector is full bleed, the
  containment probe in `tests/test_e2e_home_shell_147.py` then reports ring 5's band (and its
  `<g>`) spilling off the page. A `stroke-dashoffset` of `−(11n/360)·2πr` draws the identical
  picture and keeps the circle's own box. The pixel diff against the shots confirms it is
  identical. The result blocks and bars still use `rotate()`, which is fine for small rects.
- **The 820px box must shrink below about 1240px wide.** Centred at 66 %, a fixed 820px detector
  runs off the right edge at every width up to 1205px. The probe checks 901, 1024, 1080, 1081
  and 1180. `.pf-stage-detector` is therefore `width: min(820px, 66vw); aspect-ratio: 1`. It is
  exactly 820 at 1440.
- Very large `rho` loses float precision in `1 − cos(t/ρ)`: at 1e7 the end point is off by about
  0.0014 units. That is harmless, but a test that expects exact straight lines must use fewer
  decimal places.
- `homeStyles.test.ts` fails on any `pf-*` token in a `.tsx` that `home.css` does not define. It
  catches template-built class names too, so build class strings from full literals (`RUN_CLASS`).
- There is no `@testing-library/jest-dom` here: use `getAttribute` / `classList`, not
  `toHaveAttribute` / `toHaveClass`.
- `.prettierrc` is absent. The TS sources are formatted with
  `npx prettier --print-width 100`, which leaves existing files unchanged. `home.css` is not
  prettier-formatted (its hex tokens are upper case), so do not run prettier on it.

## Mount (superseded by package 3: `Root` renders `<Home />`, see `home-page-149.md`)
- `Root.tsx` renders Home as `PageShell page="home"` › `div.pf-stage` ›
  `div.pf-stage-detector` › `EventDisplaySvg model={ILLUSTRATIVE_EVENT}`. Package 3 replaces that
  branch with `<Home />` and can keep `.pf-stage` / `.pf-stage-detector`. Below 900px the stage is
  a padded column and the detector is full bleed and square.

## Verification
- Pixel diff of the detector region (vertex, field and label masked) against
  `shots/home-{dark,light}-1440.png`: dark 1 px and light 1 px differ by more than 40/255. At more
  than 12/255, dark 178 px (0.03 %, anti-aliasing) and light 1 px. The script used Pillow through
  `UV_INDEX_URL=<proxy> uv run --no-project --with pillow`, which leaves the lockfile alone.
- Screenshots: `CODAF_CUJ_SCREENSHOT_DIR=.factory/code-a-f/cuj-screenshots/148 uv run --no-sync
  pytest tests/test_e2e_home_shell_147.py` writes `147-home-{1440x900,390x844}-{light,dark}.png`
  with the detector in them.
- Bundle delta against cbd0627: main JS +2.60 kB gzip (118.71 → 121.31), CSS +0.35 kB gzip
  (13.07 → 13.42). Together with package 1's +2.05 kB, the §8.4 budget has used about 5.0 of
  its 25 kB.
