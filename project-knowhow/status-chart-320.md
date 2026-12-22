# The status chart (#320)

A tally at the top of the Floor (under the Next line, above Needs you) and, smaller, in each
repo lane's header. The owner picked it from three mock-ups (draft PR #323, closed): "b, Tally",
with the label "Shipped today".

## Where things are (`frontend/src/`)
- `floor/statusChartModel.ts` (pure): `statusChart({working, needsYou, stats, now, repo?})`,
  `laneScale(stats)`, `chartSummary`, `daysSummary`.
- `floor/StatusChart.tsx` + `floor/statusChart.styles.css`: `StatusChart` (the Floor's) and
  `LaneStatusChart` (a lane header's, in place of the old counts line). Recorded in
  `frontend/DESIGN.md` under Components.
- `state/useFloorStatsView.ts`, `api/views.ts` `getFloorStats`: `GET /api/floor/stats`
  (`FloorStatsView`, contract #312), a slice of the Floor's live sync (15 s poll, every refresh).
- `api/fake/views.fake.ts` `floorStatsView`: counted from the fake's own runs, checked against
  the contract in every scenario. `statusWeek` is `everySection` plus a week of shipped pull
  requests; `#floor?fake=statusWeek` (add `&group=repo` for the lanes).

## Where each number comes from
- **Working and Needs you are the Floor's own lists**, not the stats' `in_work` and
  `needs_you`. The Working row draws one mark per run in its real state and agent colour, so it
  needs the runs; and read from the same render as the sections under it, the chart can never
  disagree with them (the stats are a second read, up to a poll apart). Needs you is the
  section's own count (which includes a card with no run of its own) plus `floorModel.held`:
  the Working bays that wait on the owner with no card (a sign-in, GitHub). Without those a
  held run was in neither row: not working (#302), and not a card. Found by the review; the
  CUJ's expectation had the same gap, so it passed.
- **Shipped today and shipped a day are the stats** (`done_today`, `done_per_day`, and
  `repos[]` for the lanes): the Floor's read holds only a page of Shipped. The mock-ups paged
  the Shipped list instead; that is gone.
- **The days are the browser's.** The hook sends `utc_offset_minutes = -getTimezoneOffset()`
  at every read. In UTC that is `-0`: the client leaves 0 out (it is the route's default).
- **Unknown is not zero.** Until the stats are read, and for a repo they do not name, shipped
  today is a dash and each day a dashed hairline; the note reads "Reading…", or "Couldn't
  read" once the read has failed with nothing to show.
- **A shipped run with no `ended_at` is in no day** (the backend counts on `ended_at`). The
  Floor CUJ's seeded shipped run has none, so the live chart there reads 0 beside a Shipped
  section of 1. Real runs get `ended_at` when the worker opens the PR.

## What was learned
- **The picked mock had two rules that never applied.** Its reset
  `.fp-sc :is(dl, dd, dt, p, ol) { margin: 0; padding: 0 }` (0,1,1) silently beat the tally's
  `padding-bottom` and the head's `margin-bottom` (0,1,0). Porting the sheet without the reset
  made the chart 4 px taller and moved the tally 18 px. The build was compared pixel by pixel
  with the picked mock's screenshots (`.factory/pngdiff.py`, stdlib only) until all eight
  matched; the two dead rules are gone.
- **A readout must not move what it reads.** The day read out in the head ("Sun · 5 shipped")
  was longer than the week's total, so the right-aligned chart slid 21 px under the pointer.
  The note keeps `13ch` and the readout is short ("Sun · 5"); the Floor CUJ points at a day
  and checks the drawing's x is where it was.
- **A stylesheet the Floor imports is in every Floor test** (`vite.config.ts` `css.include`
  takes every `*.styles.css`, and jsdom pays for it). The mock's sheet made `Archive.test.tsx`
  + `Floor.test.tsx` take 27.5 s of test time against 7.9 s and pushed 9 to 13 tests over the
  5 s timeout; the mock was moved behind a lazy import. This build's sheet is always loaded,
  so it was measured the same way: 6.6 to 9.6 s with it, 8.9 to 9.3 s without, no difference.
  Which rule of the mock's sheet cost the time was not found: `:is()`, `:has()` and `:hover`
  rules added back one at a time each cost nothing. Measure a new Floor sheet with and without
  its import before trusting it.
- **Timeouts under load are real too.** On this branch's first commit (no chart code) 3 tests
  (two in `Floor.test.tsx`, one in `SandboxSettings.test.tsx`) failed in a full run with the
  machine's load average at 18, and passed alone a minute later.
- **The stats' poll never rejects** (`useFloorStatsView`). The session awaits every slice's
  poll with `Promise.all` and reads a rejection as "can't reach PartyFact", so a 5xx on the
  stats alone would have dropped the runs' read and put the whole Floor into Reconnecting.
- **A tap is not a hover.** On a touch screen `pointerleave` follows the tap at once, so a
  hover-only readout flashes and is gone. A click pins the day; jsdom has no `PointerEvent`
  (`pointerType` is undefined there), so the rule is pin-on-click, not a pointer-type test.
- **Weekday names are the runner's locale.** The tests build their expected names with the
  same `Intl.DateTimeFormat(undefined, …)`, not "Wed".
- **The fake's "done" is the route's**: in review or done, with a pull request.
- **One image, one name.** The lane chart stands inside the lane's `<h2>`: it is a
  `role="img"` with one `aria-label`, and its marks and blocks are `aria-hidden`.
- **The seven days are one tab stop**, not seven: Left, Right, Home, End and Escape move a
  pinned readout in an `aria-live` note, and a visually hidden list carries the days for a screen
  reader.
- **`schema.ts` was regenerated** (`npm run api:gen`) for #312. The three fakes that then
  failed to compile send the new nullable fields as null (`chat`, `updates`, `active_runs`,
  `capacity`). After a rebase, regenerate it again instead of merging the file by hand.
