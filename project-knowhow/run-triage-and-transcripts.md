---
description: Self-explaining run triage (#101). /api/runs summary/title/last_event_at SQL, the RunsPanel card + inline transcript, SSE `event: end` handling, Inspect Stream scroll/focus, fixed-height transcript, failed-not-in-flight topology, and QA-server teardown.
---

# Run Triage & Inline Transcripts Know-How

Verified while building issue #101 (`backend/codaf/api/runs.py`, `frontend/src/components/RunsPanel.tsx`,
`factoryTopology.ts`) with pytest on real pgserver Postgres 16.2, vitest, and real headless Chrome at
1440x900 and 1024x768 in light and dark.

## `/api/runs` triage columns
- `codaf.runs` already has `summary` and `last_event_at`; the ticket title lives in `codaf.tickets`
  keyed by `(factory_id, issue_number)`. Join on **both** columns: the same issue number in another
  factory must never lend its title (tested).
- `summary` = `COALESCE(NULLIF(r.summary, ''), NULLIF(r.report_json ->> 'summary', ''))`. The worker's
  observed summary wins; the agent's `report.json` summary is an untrusted fallback. `->>` returns NULL
  for array/scalar JSONB, so odd reports never 500 the listing.
- `runs.last_event_at` is NOT bumped by every event (owner answers insert `owner_input_answered`
  without touching it). Return `GREATEST(r.last_event_at, MAX(events.at))` via `LEFT JOIN LATERAL`.
  There is no index on `codaf.events.run_id`, so take the newest 50 runs in a CTE first and only then
  join the lateral aggregate.
- Ruff's `S608` flags f-string SQL even for constant fragments. Keep queries as plain literals.

## SSE transcript stream
- `/api/runs/{id}/stream` replays `events.jsonl` lines first, then `codaf.events` rows. It ends with
  `event: end` + `{"run_id", "state"}` for terminal **and** `awaiting_input` / `in_review` states. Listen
  for `end`, close the `EventSource` yourself, and keep the state: when the server closes, the browser
  fires `error` and auto-reconnects, which replays the whole transcript.
- Non-JSON agent lines arrive server-wrapped as `{"type":"raw","text":…}` and non-object JSON as
  `{"type":"event","value":…}`. The browser-side raw fallback is only for shapes the backend did not
  wrap. Rows read `HH:MM:SS · type · text`. File events usually carry no timestamp, so the time segment
  is omitted for them.
- jsdom has no `EventSource`, so App tests take the buffered `fetch` fallback. `parseSseTranscript`
  turns that body into the same `run_event` payload list plus the end state.

## Inspect Stream landing
- The window scrolls; `.codaf-topbar` is sticky. Give the card `scroll-margin-top` (72px) or
  `scrollIntoView` parks it under the bar.
- Call `scrollIntoView({block: "nearest", behavior})` on the card, then `focus({preventScroll: true})`
  the card heading (`tabIndex=-1`). Without `preventScroll` the focus jump fights the smooth scroll.
  Use `prefersReducedMotion()` from `motion/gsapMotion` (it is true in jsdom, so tests see `"auto"`).
- Drive it with a `{runId, seq}` focus request: bumping `seq` repeats it for the same run, and the
  panel keeps a request pending until the card exists (runs can load after the click).
- **Real Chrome caught this, jsdom could not:** the scroll lands while the "Connecting…" placeholder is
  showing. If the placeholder is shorter than the log, the card grows ~300px when the first events
  arrive and pushes the transcript bottom past the fold. Give the placeholder and the log the same
  fixed `height: clamp(180px, 36vh, 360px)` (`styles.test.ts` guards it). A fixed height also means
  streamed lines never move the page under the reader.
- Tail-follow: follow only while `scrollHeight - scrollTop - clientHeight <= 24`, re-checked on scroll.
  In jsdom you can test it by stubbing `scrollHeight`/`clientHeight` with `Object.defineProperty`.
  `scrollTop` is a real settable property there.

## Topology
- `failed` belongs in `SETTLED_STATES` (a retry is a new run). `needs_human` stays as a blocked node.
  When the strip is expanded it shows nodes (`data-testid="fabric-node-run:<id>"`, `fabric-node-runs-more`)
  and the "N runs in flight" summary only renders when it is collapsed. Assert on both.

## Visual QA harness teardown
- `DualListenerServer` installs its own signal handling. Observed with the `/tmp` serve.py harness:
  SIGINT did not stop it within 10s, and SIGTERM exited Python **without** the pgserver `postgres`
  child stopping, leaving it running with its temp data dir. Stop it with `<venv>/…/pgserver/pginstall/bin/pg_ctl -D <pgdata> stop -m fast`, then remove
  only the temp dirs your harness created (use a unique prefix such as `codaf_qa101_`).
