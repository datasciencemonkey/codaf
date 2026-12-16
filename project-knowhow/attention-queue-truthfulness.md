---
description: Truthful Attention Queue (#102). Worker-offline summary and ordering, latest-unsuperseded failed runs, the zero-factory getting_started card on plain hash links, open kind union with a generic fallback card, one-bucket filter counts, and the real-Chrome harness that found the 1024px summary overflow.
---

# Attention Queue Truthfulness Know-How

Verified while building issue #102 (`backend/codaf/api/attention.py`,
`frontend/src/components/AttentionQueue.tsx`) with pytest on real pgserver Postgres 16.2, vitest, and
headless Chrome at 1440x900 and 1024x768 in light and dark. `App.tsx` was not changed.

## Backend: `/api/attention`
- **`stale_heartbeat`** fires when the newest `codaf.heartbeat` row is older than 180s. It carries an
  integer `age_seconds` and a plain-English `summary`, for example `Factory worker heartbeat is 10 min
  old — queued runs will not start`. `_humanize_age` reports minutes under 2 h, hours under 2 days, then
  days. `formatAge` in the component uses the same rules for its fallback text. The item is
  **inserted at index 0**: at 1440x900 it sat below the fold, under the runs it was stalling.
- **`failed`** shows the latest attempt of each `(factory_id, issue_number)` only. A failed run is
  hidden once a newer attempt exists in any state (`NOT EXISTS ... newer.attempt > r.attempt`). That
  is safe because both launch paths assign `MAX(attempt)+1` (`enqueue_approved_ticket_run`) or
  `attempt+1` (`retry_run`). The query covers 7 days (`last_event_at`), returns at most 50 rows, newest
  first, and is parameterised (`%s::interval`, `LIMIT %s`) so ruff's S608 never fires. A retried
  `needs_human` run still shows once, under its own kind.
- **`getting_started`** is emitted exactly once, and only while `codaf.factories` is empty
  (`SELECT EXISTS`). `github_signed_in` comes from `github_vault.status()["authenticated"]` and is
  `False` when there is no vault. The token never leaves memory; a test asserts it is absent from
  the item.
- Known side effect: `App.tsx` passes `attention.length` to the nav count and `useAttentionTitle`, so
  a brand-new workstation shows `(1) CoDAF`. That count points at the Get started card. Excluding
  it would need an `App.tsx` change, which this issue was not allowed to make.

## Frontend: `AttentionQueue.tsx`
- `kind` is `KnownAttentionKind | (string & {})`, an open union that keeps autocomplete for known
  kinds. Kinds outside `KNOWN_KINDS` render a generic card: a pill with the humanised kind, plus
  `summary || title || id`. An unknown kind never renders an empty `<article>`.
- Each item lands in exactly one filter bucket (`bucketOf`), so the counts always add up to All.
  Worker, failed, first-run and unknown kinds go to **Runs & Auth**.
- `failed` reuses the `needs_human` card: error pill, `factory #issue (run)`, an attempt pill, Inspect
  Stream, and Retry Run plus the Touch ID suffix. The summary is a React text node, and when it is
  empty the card explains why instead of staying blank.
- The Get started card uses plain `<a href="#workspace|#factories|#settings">` links. App's existing
  `hashchange` listener (`readHashRoute`) switches the tab, so no `App.tsx` change was needed.
  `App.gettingStarted.test.tsx` checks all three in jsdom: clicking an anchor really fires
  `hashchange` there.
- Step tiles use `repeat(auto-fit, minmax(190px, 1fr))`. At 220px the third tile wrapped onto its own
  row at 1024px with the rail expanded.

## CSS pitfall found only in real Chrome
- `.codaf-item-summary` had no `overflow-wrap`. A failed-run summary containing a 100-character pytest
  node id pushed the 1024px page 46px sideways. The card-containment probe missed it because the
  `<p>` box stayed inside the card while its text overflowed. Only the page `scrollWidth` check caught
  it. The fix is `overflow-wrap: anywhere; min-width: 0`, and `styles.test.ts` now checks for it.

## QA harness notes (`/tmp`, never committed)
- Adapt `serve.py` to seed: a superseded failure (attempt 1 failed, attempt 2 running), a twice-failed
  ticket whose latest summary is adversarial HTML, a failure older than 7 days, and a 9-minute-old
  heartbeat. Run it without a worker so the stale heartbeat stays stale. Use `CODAF_QA_SEED=empty
  CODAF_QA_GITHUB=0` for the zero-factory, signed-out case.
- The topology strip lists every run id, so to prove a superseded run is hidden, scope text checks
  to `section[aria-label='Attention Queue']`.
- Stop harness servers with **SIGINT**. SIGTERM kills Python before the `finally` runs, which orphans
  the pgserver `postgres` process; stop that with `pg_ctl -D <dir> stop -m fast`.
- Retry Run in the seeded harness changes the queue (attempt 2 supersedes the failure). Run that
  capture last, or restart the server before the next pass.
