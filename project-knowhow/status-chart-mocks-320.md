# Status chart mock-ups (#320)

Design-first half of #320: three drawings of one status chart for the owner to pick from. The
branch is a draft and is never merged; the picked variant is built properly in its own PR.

## How to see them
- `npm run dev:fake -- --port <free> --strictPort --host 127.0.0.1`, then
  `#floor?fake=statusWeek&chart=a|b|c` (add `&group=repo` for the lane headers).
- `chart=` is only honoured in a development build on a fake scenario (`FloorShell`); without
  it the Floor is unchanged.
- `statusWeek` (`api/fake/scenarios.fake.ts`) is `everySection` plus a week of shipped pull
  requests over three repos (`WEEK_PLAN`), today's placed before `now`.

## Where things are (`frontend/src/floor/`)
- `statusChartModel.ts` (pure): `chartDays` buckets shipped runs into the last seven **local**
  days; `statusChart` adds working, needs you and shipped today.
- `StatusChart.tsx`: `StatusChartMock` (the chart above Needs you, and a context the lanes
  read), `useLaneChart` (the small one, in place of a lane's counts line), and the variants:
  `a` title block (figures in ruled cells + columns), `b` tally (one state mark per run + one
  block per pull request), `c` day line (one sentence + a stepped profile).
- `statusChart.styles.css`: ink only. Today is Ink, earlier days Ink Muted, an unread day a
  dashed hairline. No Lava, no boxes, no tinted tiles.

## What was learned
- **The numbers come from the contract as it is.** Working and needs you are the counts the
  sections already show (`floorModel`). Shipped a day is counted from the shipped runs: the
  Floor's read holds only the newest page of Shipped (10), so the mock pages back through
  `shipped_cursor` until it is past seven days (at most 12 pages). A day it has not read back
  to yet is unknown (dashed), never zero.
- **`RunsView` is `additionalProperties: false`**, and `api/fake/views.test.ts` checks every
  scenario against `shared/openapi.json`: a fake cannot carry an extra field for a mock. Read
  what the contract has, or ask the contract lane.
- **A run has no "shipped at".** The mock uses `ended_at`, then `last_event_at`.
- **Days are the owner's local days**, so the client buckets timestamps; a server-side
  per-day count would need the browser's time zone.
- **The style guard** (`styles.test.ts`) fails on any `fp-*` class a component renders with no
  rule of its own, even one used only as a hook.
- **A drawing that stretches to the column** (variant c): an SVG with
  `preserveAspectRatio="none"` and `vector-effect: non-scaling-stroke` for the line, and HTML
  laid over it for anything with a shape of its own (the end dot, the value labels, the days).
- **The dataviz palette validator is for categorical palettes.** One series drawn as emphasis
  (Ink today, Ink Muted before) fails its lightness-band and chroma checks by design; the
  checks that apply pass (separation ΔE 27 light / 22 dark, 3:1 against the ground).
- **Vitest timeouts under load.** With other workers' suites running (load average near 20 on
  8 cores) 9 to 13 Floor tests hit the 5 s timeout, a different set each run; all 405 pass
  with `--testTimeout 60000`.

## Backend asks, for the build
- A cheap read of "shipped a day": every run shipped in the last seven days as
  `{repo, shipped_at}` (or the day counts for a `tz` the client sends), so the Floor does not
  page Shipped to draw a trend.
- `shipped_at` on `RunView` (when the pull request was opened), or a written promise that
  `ended_at` is that moment.
