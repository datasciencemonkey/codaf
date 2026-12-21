# Home on an interactive grid (#271)

Builds on S9 (`floorplan-s9-249.md`). Files: `frontend/src/floor/Home.tsx`, `InteractiveGrid.tsx`,
`homeGrid.ts`, `homeModel.ts`, `home.styles.css`; small edits to `floorRoute.ts`,
`useFloorRoute.ts`, `TopBar.tsx`, `FloorShell.tsx`, `agentHandoff.ts` and one line in `AgentPanel.tsx`.

## Route
- `#home` opens Home; `#home/<overlay>` opens Connections, Agent or Guardrails over it. `FloorRoute`
  gains an optional `home: true` (absent on the Floor), so every existing route literal and
  `toEqual` stays valid. `home` left `LEGACY_FLOOR_REDIRECTS`; the bare URL, Home's old section
  anchors and `#launch` still open the Floor (S9's default, unchanged).
- A run is only ever focused on the Floor: `#home/run/<id>` canonicalises to `#floor/run/<id>`,
  and `navigate()` drops `home` for any patch with `focusedRunId`, `repoFilter` or `group` (so
  ⌘K "Show runs for …" from Home lands on the Floor). Going Home clears the run and overlays.
- The brand link and Open the Floor are real `<a href>`s built with `floorHash`, so a dev
  `?fake=` survives the trip and middle-click works.

## Home reads nothing itself
- FloorShell mounts `<Home>` instead of the stage (one ternary; the Floor's block is left
  unindented so parallel slices' edits inside it still merge) and hands it the Floor's own `line`,
  `homeCounts(...)` and `connectionsSummary`. One poll, one truth: Home and the Floor can't disagree.
- `homeCounts`: `checking` until the session and both views have read, `unknown` whenever the
  Floor's own "can't reach" is true. A `ViewState` keeps its last good read after an error, so the
  last numbers would be stale: Home shows an em dash instead, never a stale or zero count.
- Home's root carries `fp-stage` too: AgentPanel finds `:scope > .fp-stage` to dim and inert under
  Wide/Full, and the phone's pill padding rule targets it.

## The grid (Magic UI port)
- One `<pattern>` for the lines plus at most `MAX_LIT` (8) lit `<rect>`s; the pointer is read on
  the host (`svg.parentElement`), not per square, so the SVG keeps `pointer-events: none`.
  `pointerType === "touch"` is ignored; a matchMedia subscription turns lighting off under reduced
  motion. A lit cell fills at once; leaving starts a CSS *animation* (`fp-grid-fade`, `--dur-4`
  linear) and the cell is dropped on its `animationend`.
- **Transition pitfall (seen in real Chrome).** With a transition (and an `@starting-style`
  fade-in) a cell lit and left within a frame or two never transitioned (a transition from a value
  that never painted, or from 0 to 0, does not start), so no `transitionend` came and the cell
  stayed. An animation always starts when its selector matches and always ends.
- **Ref timing pitfall.** A component's layout effect runs before its parent's ref and its later
  siblings' refs are attached. With the grid first in Home's tree, `hostRef`/`alignRef`/`stopRef`
  were all null and the pattern sat at 0,0. Render the grid *after* the content it aligns to and
  take the host from `svgRef.current.parentElement`.
- Lines run through the column's left edge (`gridPhase(titleLeft - homeLeft)`) and end on a line at
  the strip's top; a `ResizeObserver` on the page and the strip re-measures (no frame loop).
- An ease-out fade-out leaves no visible trail (it is 80 % done in a third of its time), so the
  fade is linear (the runs surface already uses linear for its event dot).
- `styles.test.ts` scans every `fp-…` token in `.tsx`, template prefixes included: a pattern id
  `` `fp-grid-${id}` `` read as an unstyled class `fp-grid-`. The id prefix is `home-grid-`.

- **Registered at rest (finish review).** Without a pointer the page read as a plain hero, so the
  grid also draws two static crop corners around the hero block (`frameRef`), on the lines one
  cell clear of it and on the column's edges; the pointer's corners skip cells that cross that
  block so the display line is never struck through. The top corner is clamped to the first line
  under the bar; on phones the bottom one sits 12 px under the block when the strip's top line is
  too close.

## Opening the composer from Home
- `agentHandoff.ts` gained `useAgentOpener(open | null)` / `openAgentComposer()`. AgentPanel
  registers its ⌘J `openPanel` (dock + focus) unless it is `held`; while the first-run stage holds
  the panel, Home's second action goes to the Floor and focuses the stage's beam input.

## Tests
- jsdom has no `PointerEvent`, `matchMedia` or `ResizeObserver`: dispatch a `MouseEvent` named
  `pointermove` with `pointerType` set by `Object.defineProperty`, stub `matchMedia` with
  `vi.stubGlobal`, and stub `getBoundingClientRect` for the strip's top.
- The top bar swaps `<h1>` for `<div>` on Home, so the brand `<a>` remounts: re-query it.
- The first-session CUJ's step 7 covers Home in real Chrome: same Next text as the Floor, counts
  0/0/1 after the loop, one Lava, grid lines aligned (`_GRID_ALIGNED_JS`), a 13-cell sweep leaves
  ≤ 8 cells, the composer opens docked and focused, ⌘K both ways, reduced motion lights nothing,
  and `_at_rest` (no animation, no rAF) with a lit cell under the pointer; the matrix shoots
  `271-home-*` and `271-home-hover-*`.
- Under a load average of 40+ (parallel factory workers) several FloorShell-level vitest files
  time out at 5 s on main too; rerun before blaming a change.

## Brand research (2026-12-21)
- brand.databricks.com is public (Brandfolder on Next.js: the text is in `__NEXT_DATA__`, not
  the HTML). It links an AI-readable summary (`cdn.bfldr.com/9AYANS2F/at/5mkx4kkjcfqbphmkgsxmfqwh/databricks-brand-values.txt`)
  and the extended guide (`brandguides.brandfolder.com/databricks-extended-brand-guidelines`:
  design-approach, logo, co-branding, colors, typography).
- What it says: principles Distilled, Bold, Fresh; Lava 600 `#FF3621`, Navy 900 `#0B2026`
  (extended guide: Navy 800 `#1B3139` primary), Oat Medium `#EEEDE9`, Oat Light `#F9F7F4`, White;
  Navy/Oat/White carry large backgrounds, Lava is the pop; DM Sans (DM Mono for code); sizes
  divisible by 8 (by 4 or 2 under 20 px); 150 % body and 120 % headline leading; no right-aligned
  text. Motion, icons and graphic devices are not covered.
