# Floorplan S1: the runs surface, the station track, the Cell glyph and the focused bay (#209)

The Floor's runs (spec §2.3, §4.2 #3–#7, #12–#14, #22, §4.3 static Cell). Builds on S0
(`floorplan-s0-201.md`) and the contract (`floorplan-contract-198.md`).

## Where things are (`frontend/src/floor/`)
- `runsModel.ts` (pure): `trackOf` (station reached, mark, caption, quiet), `ordinal`,
  `shortDuration`, `clockTime`, `guardrailWords`, `orderRepos`, `repoChips`, `lanesOf`,
  `announcement`. Everything else renders what it returns.
- `StationTrack`, `CellGlyph`, `RunLinks` (+ `safeUrl`, `OutLink`), `RunFeed` + `useRunEvents`
  (+ the pure `runEvents.ts`), `RunBay` (+ the shared bay parts), `ShippedRow`/`StoppedRow`,
  `RunDetail` (the focused bay), `RunLists`, `RepoBar`, `RepoLane`, `Floor`, `useFloorRuns.ts`
  (Cancel/Try again, the Shipped history, an off-list focused run, the live region).
- Styles: `runs.styles.css`, one sheet for the slice. `FloorShell` mounts `<Floor>` once.
- `api/fake/runView.fake.ts`: `fakeRunView` / `fakeRepoSummary` builders for unit tests.

## Decisions worth knowing
- **One definition of the sections.** `Floor` takes `working`/`shipped`/`stopped` from S0's
  `floorModel` (the Next line counts from the same model) and only applies the repo filter.
  A run whose `needs_you` is `stopped` lives in Needs you (S4); its link still opens a bay:
  `useFocusedRun` reads it with `getRun` and `Floor` draws it alone above the lists.
- **Needs you sits above the repo bar**, not under it as in Sketch A: the chips filter only
  what is under them, so the order itself says Needs you is never filtered (D1).
- **The chip "needs you" dot is the ink waiting ring, not Lava** (the One Lava Rule; the spec
  text says "Lava dot"). Selected chips and the checked Group radio are ink fills.
- **Repo order is sorted on the client** (`orderRepos`): the backend sorts, the fake does not,
  and the contract does not promise an order.
- **A live run can need the owner.** Signed out, the backend gives a running run
  `needs_you: {reason: "sign_in"}` and counts it under the repo's `needs_you`; the bay keeps the
  working mark and says "Working · sign in to finish"; the Cell's line is dashed.
- **Honest links.** A link only for `https:` on a host in `ConnectionsView.allowed_link_hosts`
  (empty until Connections loads, so links start as words). `sandbox.url` is null on the live
  backend, so a running Sandbox reads "Sandbox running"; deleted reads "Sandbox deleted 14:02";
  a null `omni_session` is left out of a bay and is "No Omni session" in the focused one.
  The fake fills `sandbox.url` ahead of the backend; it does not fill `omni_session`.
- **Evidence links go through `parseEvidence(run.evidence, run.run_id)`** (runs/RunResults):
  only this run's own `/api/runs/<id>/evidence…` downloads survive. The fake's packs have no
  `zip_url`, so the ledger's "Evidence ↓" shows only in unit tests and on the live backend.
- **Cursors are opaque.** The backend's `shipped_cursor` is a seq, the fake's an offset. A lane
  or a filtered view pages its own history from `listRuns({repo})`, never a computed cursor.

## The run stream
- `RunEventView` is in `shared/events.schema.json` but not `openapi.json`, so `schema.ts` has no
  type for it: it is written out in `api/types.ts`. Since #220 both run views are in
  `openapi.json` components and the contract frames come from `/api/floor/runs/{id}/stream`
  (`floorplan-asks-220.md`); since #236 `useRunEvents` opens that path (`floorplan-followups-236.md`), and the legacy path below is the workstation's.
- `GET /api/runs/{id}/stream` still sends `codaf.events` rows (`{event_id, at, source, type,
  data}`), raw `events.jsonl` lines, and `event: end` with `{run_id, state}` (`state: "missing"`
  for a deleted run). `readRunEvent` passes a contract frame through and reads the rest with the
  workstation's `formatTranscriptLine`; `useRunEvents` also listens for the contract's `run_end`.
- **Dedupe by the SSE id** (`MessageEvent.lastEventId`: `<event_id>` for a row, `f:<n>` for an
  `events.jsonl` line), falling back to the raw payload only where a stream sends no ids (the
  fake). A reopened stream replays from the start (a fresh `EventSource` sends no
  `Last-Event-ID`). Deduping by payload alone, the first version dropped two distinct lines that
  read the same (found in review). Row keys are the id too: index keys remounted all 500 rows on
  every event once the tail started trimming.
- **Retries end.** A 404 or 401 at open looks like any drop to an `EventSource` (no status), so
  the hook reopens after 1, 2, 4 and 8 s and then says "Couldn't connect"; an open or an event
  resets the count.
- **Follow the tail by the newest key, not the count**: at the 500-line cap the count stops
  changing and the layout effect stops scrolling.
- **A replay never ticks the track.** The focused bay counts only events newer than the view's
  `last_event_at` (`run.event_count + fresh`); `StationTrack` ticks only above the count it was
  first drawn with.

## Motion (all CSS, all one-shot, all off under reduced motion)
- Segment draw-in: a solid line over a dashed one, `stroke-dashoffset` from its length to 0 with a
  `--dur-2` transition; it plays only when an existing element changes, never on mount.
- The current mark slides (`transform` transition); the tick is a keyed `<circle>` with a
  `--dur-3` linear animation, so each real rise remounts it once.
- A link that turns real draws its underline in (`data-arrived` from a `useRef` of the first URL).
- Fade-ins for the focused detail, a lane body and the stop edge use one `fp-fade` keyframe.

## Found in review (#209)
- **A run is "on screen" only if a list draws it**, and that includes the older Shipped pages a
  list has loaded (status: the filter's scope; repo: each lane's). Counting only the Floor's read
  drew a run from page 2 twice: once in place, once as the off-list focused bay, with two streams.
- **A failed first page must leave no entry** in the history state, or the scope reads as "no
  more pages" and can never be asked for again.
- **A filter keeps the repo bar** even with one repo left (or none), so a filter naming a repo
  whose runs have aged out can be cleared with All; the Shipped count is that repo's, or 0.
- **`errorDetail` falls back to "Request failed (HTTP n)"** (a 422's `detail` is a list): map it
  to "Couldn't cancel run 09. Try again." The backend's own string still wins when it has one.
- **`role="log"` goes on a wrapper `div`, not the `ol`**, or the `li` rows lose their list parent.

## Pitfalls hit
- **The workstation's global `input { min-width: 190px; padding }` reaches into the Floor.**
  An absolutely placed radio with `inset: 0` was 190 px wide and spilled 134 px. Set `width`,
  `min-width: 0`, `padding` and `border` on any Floor input.
- **`styles.test.ts` reads every `floor/*.css` for the fp-* coverage now**, but only sheets whose
  name matches `/styles\.css/` (or `floor.css`) have real text in vitest: name a slice's sheet
  `floor/<area>.styles.css`. Its regex also reads `fp-…` inside TSX strings, so a CSS custom
  property set from TSX must not start with `fp-` (`--tick-run`, not `--fp-tick-run`), and
  neither may a radio's `name`.
- **Sheet order.** Import `./Floor` after `import "./floor.css"` in `FloorShell`, and write row
  selectors as `.fp-row.fp-run-*` so they out-rank S0's `.fp-row` grid either way. Phone rules
  that undo S0's `.fp-row .fp-mark-word` need three classes.
- **A centred overflow in a shrinking flex button.** The lane toggle (chevron + name) at 390 px
  pushed the chevron 1.5 px out of the column; `flex: none` on the SVG, `flex: 0 1 auto` on the
  name and `overflow: hidden` on the button fixed it. The CUJ probe (`_FLOOR_VIOLATIONS_JS`)
  also flags a negative-margin hover pad, so quiet text buttons get padding, not a margin trick.
- **Testing Library.** `getByText` matches an element's own text nodes, so a line split across
  spans needs `querySelector(...).textContent`; the visually hidden "Run " makes `.fp-bay` read
  "Run 08", and `getByText("12")` also matches bay 12. Two fake runs share an intent
  (`check the User-Agent`), so scope bay queries to their section. `/Agent/` also matches
  "User-Agent".
- **Parallel workers share the box.** Port 5199 was another worker's dev server: pick your own
  (`npm run dev:fake -- --port 5209 --strictPort --host 127.0.0.1`).

## The CUJ (`tests/test_e2e_floor_cuj.py`)
- `_SEED_209` inserts two repos' factories, tickets, runs, Sandbox attempts and two events once
  the server is ready. The harness runs no worker, so the states hold. Bays number by
  `started_at` order (run-ship 01 … run-queue 04).
- `_check_runs_surface_209` walks the matrix (bays, honest Sandbox words, no link in the links
  row, no layout spill, a focused bay whose two events arrive over the real SSE and say "Live",
  Escape), then the chip filter and the repo lanes. Screenshots `209-runs-*` and `209-focused-*`.
- The fake-never-ships check now looks for the fake's own run id (`run_08conn`) instead of
  "no rows", since the live Floor has rows.
