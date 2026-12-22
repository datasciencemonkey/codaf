# One row for every list of runs, and the conveyor (#293)

Builds on S1 (`floorplan-s1-209.md`), S4 (`floorplan-s4-212.md`), S7 (`floorplan-s7-motion-228.md`),
the Archive (`floorplan-archive-266.md`) and `parent_run_id` (`backend-followups-278.md`).

## Where things are (`frontend/src/floor/`)
- `rowModel.ts` (pure): `runRow(run, section)`, `askRow`, `stoppedAskRow`, `receiptRow` all return
  one `RowModel` with the same seven slots: number, glyph, `repo · what`, state or track, links,
  time, actions, plus a density (`open` or `line`).
- `Row.tsx`: `RowFrame` lays the slots on one grid; `RowNumber`, `RowGlyph`, `RowWhat`, `RowTime`
  draw them. `row.styles.css` is the only sheet that sets a row's grid.
- `RunBay.tsx`: `RunRow` is the one run row (`RunBay`, `ShippedRow`, `StoppedRow` are its three
  sections). `ApprovalCard.tsx`'s `CardFrame`, `NeedsYou.tsx`'s receipt and `ArchivePage.tsx`'s
  row are `RowFrame` too.
- `conveyorModel.ts` (pure) and `Conveyor.tsx` + `conveyor.styles.css`: the conveyor.
- `floorModel.ts`: `earlier` (the attempts each drawn run retried) and the fold.
- `api/fake`: the `everySection` scenario (Needs you, Working with a working, publishing, quiet,
  queued and waiting run and a two-try chain, Shipped, Stopped).

## The row
- **One grid, four fixed columns** (28 / 40 / 1fr / auto): the number, glyph, title and time line
  up down the whole Floor. Before, the title started at three different x positions.
- **The second line and the body are auto-placed** (`grid-column: var(--row-under)`), not named
  areas. A named `meta` or `body` row that no element fills still takes its `row-gap`: a card
  with no second line had 24 px too much under its head.
- **A card is the row with a frame.** The frame overhangs the column by its own padding (13 px;
  16 px to the screen's edge on a phone), so what is inside stands in the row's columns. The
  CUJ's `_FLOOR_VIOLATIONS_JS` allows exactly that overhang for the card and its list item, and
  holds what is inside a card to its frame (the hold ring stands 5 px outside its button).
- **The overhang is the list item's margin, not the card's** (found in review). The motion pass
  measures, clips and flies the `[data-flip]` block, the `li.fp-cards-item`. With the margin on
  the `article` inside it, a new card's reveal (`clip-path` on the `li`) cut off its side
  borders and crop marks until the tween ended, and the ghost corners started 13 px inside them.
- **On a phone the crop marks stand at 0, not -1 px**: with no side borders the `::after` at
  `right: -1px` made the page scroll sideways by a pixel (the CUJ caught it).
- **The agent panel reuses the card** (`.fp-turn-approvals`): `margin: 0` there, and in the dock
  the row's phone layout. Those rules are in `agentPanel.styles.css` at (0,4,0), since that sheet
  loads first.
- **`container-type` is not usable on the lists**: layout containment makes the list the
  containing block of a `position: fixed` child, and a phone's focused bay is a fixed sheet
  inside its `li`. The narrow layout stays a media query, restated for the dock.
- **A class that only tests use has no style and fails `styles.test.ts`.** `fp-run-ledger` went:
  tests and the CUJ use `.fp-run:not(.fp-run-bay)`.
- **The card's heading is the ask alone.** The repo sits before it, outside the `h3`, so the
  card's accessible name ("Allow this command?") did not change.
- **A row's Cell glyph is gone.** The 40 px Cell was decoration beside the track. The glyph slot
  now holds the run's state mark, or the conveyor; the Cell is the focused bay's.

## An attempt chain is one row
- `floorModel` folds on `parent_run_id`: a run another run in the view names is superseded and is
  not a row under Working or Stopped (Shipped is left alone: a run with a PR is its own output).
  `earlier` maps each drawn run to the attempts it retried, newest first; the open bay lists them
  ("Earlier tries") and each opens its own run in the focused-orphan slot, drawn from the view
  (no read of its own). Closing it, by its button or Escape, goes back to the bay that carries it.
- **An earlier attempt's state word can be untrue** (found in review). The worker ends an
  answered run as `done` (no PR) and one whose requests were all decided as `cancelled`, then
  continues each as the next attempt; `trackOf` would say "Shipped" and "Cancelled".
  `runsModel.earlierCaption` says "Resumed as the next try" for those, and where it stopped for a
  failed or needs_human one.
- Not folded: a chain whose newest attempt shipped past the first Shipped page (it is not in
  `view.runs`, so its earlier attempts still read as rows under Stopped).
- A parent that is not in the view is not drawn, and a relaunch of the same ticket has no parent
  (`backend-followups-278.md`), so it stays a row of its own.
- The repo counts follow, since they are counted from the same lists.
- The fake's `parent_run_id` is each `FakeRun`'s own field (#297): a seeded chain must set it, or
  the chain does not fold.

## A queued run the Gate holds (`held_reason`, #302)
- `trackOf` shows `run.held_reason.caption` in place of "Queued · Nth in line" (a later attempt
  as "2nd try · <caption>"). The client's own GitHub and sign-in captions for a queued run are
  gone with their `github` parameter: the backend's words cover both, the not-set-up case too.
- **The action follows the check** (`rowModel.holdAction`): `auth_runway` is Sign in,
  `connect_github` is Connect GitHub (none where `github.state` is `not_set_up`), `paused` is
  Resume; every other check has no button. They are the Next line's own handlers (`FloorShell`'s
  `act`, passed down as `onLift`), on the bay and in its open detail, outlined in ink: the Lava
  one stays the Next line's.
- **Counts.** A run with `needs_you` set counts as needs you, not as working, as `RepoSummary`
  does: the lane header and the chips (`floorModel.repos`), and the Working header, which counts
  what works and says the rest in words ("2 need you"). The run is still drawn where it was. A
  run with several cards is counted once; a card with no run of its own (a proposal) is counted
  on its own.
- A Gate hold with no `needs_you` (another run on the same files, a spend cap) stays working.
- **A busy reusable Sandbox (#290) is one more hold** (`reusable_sandbox`, "Waiting for Sandbox
  pf-box-…: another run is using it, or it is still being set up."). #307's own caption from
  `waiting_for_sandbox` went: `held_reason` carries it, and a Gate hold comes first, as the
  backend orders them. The kept Sandbox link (`RunLinks`, `reusable`) is untouched.
  Since #318 the fake sends no such hold (runs no longer wait, #315); a hold the backend sends is
  still shown in its words.
- **A hold's caption is a sentence**, so `.fp-track-caption` wraps, and `.fp-track` wraps it
  under the track when it cannot stand beside it. An ellipsis cut the instruction off.
- The fake: `heldReasonOf` in `views.fake.ts` gives the install's holds from the world (GitHub,
  the sign-in, the pause), else `FakeRun.held_reason`, which `everySection` seeds on run 15.

## The conveyor
- **Drawn only for `running` and `publishing`.** Its work piece stands at the run's station
  (`trackOf(...).reached`); the belt moves unless the run is quiet (no event for 60 s, the track's
  own rule). Every other state keeps its state mark.
- **One switch, `data-live`**: the model says moving, the tab is visible, motion is allowed
  (`useSyncExternalStore` over `visibilitychange` and the reduced-motion query). CSS animates only
  under it, so a still belt has no animation object at all, not a paused one.
- **The belts hold while PartyFact can't be reached** (`unreachable`, the shell's own flag): the
  view on screen is the last good read, and the Floor's clock only moves on a render, so a belt
  could otherwise run for a minute or more on a run nobody can vouch for.
- **Three kinds of animation, all CSS on the SVG** (the owner, on #299: the first version moved
  only the tread and read as static):
  - the tread: `stroke-dashoffset` on the belt path, one link (6 units) per 560 ms, linear.
    `pathLength` is a multiple of the link (84 for the row, 42 for the header's belt), so the
    dashes close on themselves with no seam where the path starts;
  - the five rollers: each `<g>` (a ring and a spoke) turns about its own centre, set as an
    inline `transform-origin` in user units (`"20px 15px"`), once in 1,190 ms: the belt's own
    speed for a radius of 2;
  - the work piece: held at its stop for half its 1,120 ms cycle, then it rides one stop's pitch
    at the tread's speed and fades as a new piece fades in. Its stop is a parent `<g>` with the
    station's `translateX` (a transition, once per station change), so the ride's own `transform`
    never fights it.
- **Each bay rides on its own phase**: a negative `animation-delay` from the bay number
  (`--belt-phase`), or every belt in a list moves in step. To freeze frames for a filmstrip, set
  each animation's `currentTime` to `t + delay + k * duration` (a negative `currentTime` is the
  "before" phase and draws nothing of the animation).
- **Do not use `vector-effect: non-scaling-stroke` with a dashed, `pathLength`-normalised path**:
  the dashes are then measured in screen space. The bay size halves the stroke width instead.
- **Measured (headless Chrome 156, the `everySection` fake):** four moving bays and the header's
  belt are 29 animations (5 treads, 20 rollers, 4 pieces) and 0 page `requestAnimationFrame`
  calls; a Floor with nothing working
  has 0 belts and 0 animations; under reduced motion 6 belts, 0 live, 0 animations.
- **The CUJ's `_at_rest` still holds** where it is used: none of those pages has a working run.
  A page with one has exactly its belts' animations (`_BELTS_JS`).
- The first-session CUJ checks it on the live backend: at "watch" the bay's belt and the header's
  run (8 animations), reduced motion leaves none, and once the run waits on the owner no belt is
  drawn at all.

## Rive was weighed and not used (2026-12-21)
The owner offered the Rive CLI. Evidence, on `@rive-app/canvas-lite` 2.60.0 (the smallest runtime):
- **CSP.** Every Rive web runtime is WebAssembly. Under the app's exact header
  (`script-src 'self'`, `build_csp_header`), Chrome 156 refuses to compile both a minimal module
  and `rive.wasm`: "violates the following Content Security policy directive because
  'unsafe-eval' is not an allowed source of script". It compiles once `'wasm-unsafe-eval'` is
  added. That is a widening of invariant 8's CSP and a `be-` change: an owner decision.
- **Hosting.** The default `rive.wasm` URL is `unpkg.com`, with `cdn.jsdelivr.net` as fallback;
  `connect-src 'self'` blocks both. `RuntimeLoader.setWasmUrl` would self-host it.
- **Size.** `rive.js` 132 kB gzip plus `rive.wasm` 385 kB gzip (the full `@rive-app/canvas` is
  166 kB plus 1,008 kB). This whole change (the conveyor, the one row and the attempt chain) is
  +2.1 kB gzip of JS in the lazy Floor chunk (85.14 to 87.20 kB) and +0.1 kB of CSS, the entry
  chunk unchanged, with no dependency.
- **The file.** The runtime's README: a `.riv` that ships needs a Rive account, and free exports
  play a Rive splash screen.
- It draws to a canvas, so the Floor's tokens and both themes would have to be passed in.
- Not done: the Rive CLI was not installed (its docs were unreachable from this Arca, and the
  CSP result decided it).

## Screenshots without the fixed layers
A full-page shot repeats nothing, but a clipped one of a long page shows the sticky top bar and
the agent pill wherever the viewport was. Read the full-page shot for the layers, the clips for
the rows.
