# Home on an interactive grid (#271)

Builds on S9 (`floorplan-s9-249.md`). Files: `frontend/src/floor/Home.tsx`, `InteractiveGrid.tsx`,
`homeGrid.ts`, `homeModel.ts`, `home.styles.css`; small edits to `floorRoute.ts`,
`useFloorRoute.ts`, `TopBar.tsx`, `FloorShell.tsx`, `agentHandoff.ts` and one line in `AgentPanel.tsx`.

## Route
- `#home` opens Home; `#home/<overlay>` opens Connections, Agent or Guardrails over it. `FloorRoute`
  gains an optional `home: true` (absent on the Floor), so every existing route literal and
  `toEqual` stays valid. `home` left `LEGACY_FLOOR_REDIRECTS`; the bare URL, Home's old section
  anchors and `#launch` still opened the Floor here (S9's default). #301 flipped that (below).
- A run is only ever focused on the Floor: `#home/run/<id>` canonicalises to `#floor/run/<id>`,
  and `navigate()` drops `home` for any patch with `focusedRunId`, `repoFilter` or `group` (so
  ⌘K "Show runs for …" from Home lands on the Floor). Going Home clears the run and overlays.
- The brand link and Open the Floor are real `<a href>`s built with `floorHash`, so a dev
  `?fake=` survives the trip and middle-click works.

## The bare URL opens Home (#301)
- **Which legacy hashes moved.** The owner asked "why isn't home on /index?". S9's §2.1 table had
  one row for the default (bare URL, the old Home's anchors, `#launch`) and a fallback (any
  unknown hash). Those now open `#home`: they were the old Home's own URLs or "wherever the app
  starts", and Home is both again. The rows that named a Floor thing keep their destination
  (`#workspace` docks the agent on the Floor, `#attention`/`#factories`/`#terminal` the Floor,
  `#settings` Connections, `#skills` the Agent sheet).
- **Bare vs under `#floor`.** `parseFloorHash` now tells `floor` apart from a bare path
  (`/^floor(?=$|[/?])/`, as `home` already was). The table's `home: true` (and an unknown name)
  sends a bare hash Home only; under `#floor` it stays the Floor, so `#floor/launch` and
  `#floor/<unknown>` are unchanged. `#?fake=x` (bare with a query) becomes `#home?fake=x`.
  Bare Floor paths (`#connections`, `#run/<id>`, `#archive`) still open over the Floor.
- **Tests that render without a hash land on Home now.** `guardrailsHashFor` builds on the
  current page, so a card rendered with no hash linked `#home/guardrails/<id>`. In the app the
  hash is always canonical before anything renders. Put such a test on its page
  (`replaceState(null, "", "#floor")`) rather than changing the link.
- **First run.** `useFirstRun` runs in FloorShell on both pages, so Home already gets the
  walkthrough's line (Connect … with its quiet sign-in) and `stage`. While `stage` is true, Home's
  one Lava reads "Start the walkthrough" and still links `#floor`, where the stage is. It keys on
  `stage`, not `holdsPanel`. `holdsPanel` is also true while the runs are unread, which would
  claim a walkthrough that an install with runs never shows. The label settles with Home's Next
  line and counts instead. It shares the stage's own settling: until the conversation is read, a
  first-run owner who already sent a message reads as not asked yet, so the link says Start the
  walkthrough for that read (the Floor would show the stage for that moment too).
- **Review findings worth keeping.** A notification's card branch navigated with
  `{ overlay: null, focusedRunId: null }`, which keeps `home`. From Home that was a no-op, and
  `reviewNeedsYou` found no Needs you. Any jump to something on the Floor must clear `home`
  (`home: undefined`). Likewise `floorHash` refuses Home while `archive` is set, so the brand's
  href must clear `archive`. `LEGACY_FLOOR_REDIRECTS[path]` on a plain object matched
  `#constructor`; look it up with `Object.hasOwn`. A bare `#?repo=…`/`#?group=…` stays on the
  Floor (#271's "a filter is about the runs").
- **CUJs.** The first session starts at the bare URL on Home (step 0 shoots `301-bare-url-*`, then
  clicks Start the walkthrough into the stage). The shell matrix opens `/#floor`, the claim page's
  "Open PartyFact" (`href="/"`) lands on `#home`, and `_check_legacy_redirects_249` waits on
  `_HOME_SETTLED_JS` for a Home landing.

## Home reads nothing itself
- FloorShell mounts `<Home>` instead of the stage (one ternary; the Floor's block is left
  unindented so parallel slices' edits inside it still merge) and hands it the Floor's own `line`,
  `homeCounts(...)` and `connectionsSummary`. One poll, one truth: Home and the Floor can't disagree.
- `homeCounts`: `checking` until the session and both views have read, `unknown` whenever the
  Floor's own "can't reach" is true. A `ViewState` keeps its last good read after an error, so the
  last numbers would be stale: Home shows an em dash instead, never a stale or zero count.
- **One stage element for both pages (review finding).** AgentPanel sets `inert` and
  `data-agent-cover` on `:scope > .fp-stage` in an effect keyed on whether it covers, not on the
  page. A Home that brought its own `.fp-stage` left the new page live and undimmed after a switch
  under Wide/Full. FloorShell keeps one `<div className={home ? "fp-stage fp-home" : "fp-stage"}>`
  and swaps only its children; Home renders its `<main>` and the grid into it.
- Notices live in FloorShell's Floor branch; Home shows the same toast under its Next row, or an
  action taken there (Resume, ⌘K Pause) says nothing.
- The brand stays an `<h1>` on both pages (Home's display is an h2). Swapping `<h1>` for a `<div>`
  remounted the `<a>` and dropped a keyboard user's focus to `<body>`.
- The Connections button's `aria-label` repeats its visible words ("Connections: Databricks
  Signed in, GitHub Connected") so voice control can name it (WCAG 2.5.3, label in name).
- Closing Guardrails opened on Home stays on Home (the Floor reopens the run it came from).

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
- A focused run's detail takes focus as it opens: wait for it before testing where focus goes.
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
