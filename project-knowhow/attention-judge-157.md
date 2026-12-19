# Attention Queue: pf-judge `injection` Cards (#157, one per run since #175)

Code: `backend/codaf/api/attention.py` (query + cards), `api/runs.py` (`listed_judge_flags`,
`judge_flags_and_totals`), `hooks/useAttentionTitle.ts` (the `(N)` rule), migration 171,
`frontend/src/components/AttentionQueue.tsx`. Tests: `tests/test_attention_injection_157.py`,
`frontend/src/components/AttentionQueue.injection.test.tsx`. Bands and the record shape:
`v1-worker-hardening-140.md`; the `run_results` event: `v1-publisher-results-145.md`.

## Source: the recorded event, never the run folder
- One `injection` **card per run** (#175; it was one item per listed flag) from the **newest**
  `codaf.events` row with `type = 'run_results'` **and** `source = 'run_folder'` per run
  (`DISTINCT ON (run_id) … ORDER BY run_id, event_id DESC`). Only the worker writes that source, after download. The
  endpoint never opens `hook_events.jsonl`. The test plants a blocking record in a run folder
  with no event, sets `app.state.runs_root` to the folder's parent and puts the run in
  `awaiting_input` with an `input_request.json`: the question surfaces (so the `allowed_root`
  guard admits the folder) and still no card appears. `_attention(..., runs_root=)` in
  `test_attention_truthfulness.py` sets it.
- Filter in SQL with `jsonb_typeof(data -> 'judge_flags') = 'array' AND data -> 'judge_flags' <>
  '[]'::jsonb`. Do not use `jsonb_array_length` there: Postgres does not promise `AND`
  short-circuit order, and it raises on a non-array. A scalar `data` gives `NULL` for `->`.
- Every flag is re-validated by `listed_judge_flags` (the same `_listed` rules `/api/runs` uses):
  ≤ 20 per run, `tool` a non-blank string ≤ 300 chars else `null`, `probability` a real number in
  [0, 1] else `null`, `blocked` strictly `true`. Unknown keys (the judge's `detail`) are dropped.
  The worker already forced `injection_blocked` records to `blocked: true` (#156).
- Review hardening (applies to `/api/runs` too, since both share `listed_judge_flags`):
  - A score `>= INJECTION_BLOCK_THRESHOLD` (0.9, `worker_bootstrap/files.py`) is always
    `blocked: true`. The agent can rewrite its own hook log; it cannot move the fixed band, so a
    "0.99 · Flagged, not blocked" card is impossible. Deleting a record still hides it.
  - `tool` must fullmatch `[A-Za-z0-9_.:\-]{1,64}` (Claude, Codex and `mcp__…` names), else
    `null`: markup, a U+202E bidi override or `"Bash · score 0.12"` cannot sit beside the score.
  - Both `/api/runs` `rr` laterals now also require `source = 'run_folder'`, so the run card and
    the queue pick the same newest event.

## The card (#175)
- Shape: `id` `injection:<run_id>`, `blocked_total`, `flagged_total` (flagged, not blocked),
  `top` (at most 3 validated `{tool, probability, blocked}`), `recent`. The totals are the run
  card's, through the shared `judge_flags_and_totals` (bounds tested once in
  `test_runs_results_api_145::test_judge_blocked_total_is_carried_and_bounded`).
- `top` order: blocks first, then the higher score; a null score (a fail-closed judge failure)
  comes after the scored entries of its group. A run whose list validates to nothing and whose
  total is 0 (`[1, "x"]`) gets no card. Such a row still takes one of the 50 SQL slots; left as
  is because only the worker writes `source = 'run_folder'` and `execution/run_results.py`
  always emits dict entries (a `-> 0` object check in SQL would also drop `[1, {valid}]`).
- Why per run: 20 forged "Blocked" records per run used to be 20 items, so three runs filled the
  50 cap and pushed real items out. Now a run takes one slot whatever it forges.

## Lifetime
- There is no dismiss or acknowledge for any Attention item: items leave when their source
  changes or ages out. Cards follow `failed`: **7 days** (event `at`), at most **50 runs**
  (SQL `LIMIT` on runs), newest run first.
- **`(N)` title and nav badge rule:** a card counts only while `recent` (results recorded in the
  last **24 h**, computed in SQL on the database clock, `INJECTION_RECENT_WINDOW`). After that it
  stays listed (Judge filter, All count) but does not count. Why: the judge has already acted, so
  a card is news for a day, not work; "only while the run is active" would never count, because
  `run_results` is recorded after the run finishes. One test: `useAttentionTitle.test.ts`; the
  backend flag is asserted in the 7-day/cap test.
- They do **not** fire OS notifications (`attentionNotificationKey` returns null for them).

## Index (migration 171, #175)
- `EXPLAIN ANALYZE` on 1,000 runs / 201,000 events (pgserver 16.2), throwaway
  `/tmp/cap175/explain_events.py` (pulls each SQL string from the source):
  | query | no index | with 171 |
  |---|---|---|
  | `/api/runs` (50 runs × 2 laterals) | 1171 ms, seq scans | 4.9 ms |
  | `/api/runs/{id}` | 24 ms | 0.17 ms |
  | Attention injection query | 12 ms | 0.8 ms |
  | SSE tail / Path A `follow_run` | 7.7 ms (pkey scan) | 0.04 ms |
- Two indexes: `idx_codaf_events_run_event (run_id, event_id)` serves every per-run read;
  partial `idx_codaf_events_run_results (run_id, event_id DESC) WHERE type = 'run_results' AND
  source = 'run_folder'` serves the newest-results lookups (one row per finished run, tiny).
  `(run_id, type, at)` was tried: no help for the injection query (still a seq scan) and slower
  for the SSE tail than `(run_id, event_id)`.
- Block 171–179 is build-plan issue 7's (§18 gives it `api/attention.py` and the Attention
  Queue). No branch held a 17x version; issue 7's approvals migration takes 172 or later.
  Plain `CREATE INDEX` (not `CONCURRENTLY`, which cannot run in the per-version transaction).

## View
- The card reuses the RunResults judge styles: the article is `codaf-item codaf-rr-judge
  is-blocked|is-flagged` (blocked when `blocked_total > 0`), the pill `codaf-rr-pill`
  ("Blocked" / "Flagged, not blocked"), the counts line `codaf-rr-counts` via the exported
  `judgeCounts` (zero parts left out), each top entry a `codaf-rr-item codaf-rr-judge` `<li>`
  (`data-testid="attention-injection-entry"`), then "+ N more: open the run" (not "on the run
  card": that card lists only 20). The sheet arrives through `import { judgeCounts, judgeScore,
  type JudgeFlag } from "../runs/RunResults"`. `.codaf-rr-judge`'s 3px left bar wins over
  `.codaf-item`'s border because component sheets load after `styles.css` (`main.tsx` order).
  The blocked card and each entry both draw that bar; the Chrome capture read fine that way.
- Pill ink is the `--rr-judge-pill-ink` variable set on each `.codaf-rr-judge`, not a
  `.is-blocked .codaf-rr-pill` descendant rule: a flagged entry inside a blocked card would
  otherwise get the block's Navy ink on the flag's tint (found by a real-Chrome probe).
- Score via the shared `judgeScore` (truncated: 0.8999 reads 0.89, never a blocking 0.90). No
  score text when `probability` is null (a fail-closed judge failure).
- The tool name is agent-written: a React text node in a `<span>` inside each `<li>`, no links on
  the card at all. Not `codaf-mono`: with `.codaf-rr-item-meta`'s weight 600 that synthesises a
  DM Mono bold (`main.tsx` ships 400/500 only; `styles.test.ts` checks single rules, not class
  combinations).
  Each card carries the run card's provenance line ("convenience copy from the run folder, not
  an audit record").
  "Open run" is `onInspectRun(run_id)` (Factories tab, run card focused).
- New "Judge" filter chip; `bucketOf("injection") = "judge"`, so the counts still add up.
- `homeStyles.test.ts` scans every component for `pf-*` tokens, so even copy or a comment
  saying "pf-judge" in a `.tsx` fails "styles every pf-* class". The card says "injection judge".
- Use a `<span>` (not `<p>`) for the note inside the flex-column card: `<p>` margins doubled the
  gap (caught only in the Chrome capture).

## Capture (no new Chrome test)
- #175: `/tmp/cap175/capture_175.py` (one run 3 blocked + 2 flagged, one flags only) also probes
  each entry pill's computed colours, the tab title, and a flagged entry cloned into the blocked
  card (its ink must not change).
- Throwaway `/tmp/cap157/capture_157.py`, run with `PYTHONPATH=tests uv run --no-sync pytest -p
  conftest -o addopts="" -s <file>` (the #161 recipe). It seeds a factory, two `done` runs and
  two `run_results` events, serves `DualListenerServer`, and captures `/#attention` at 1440x900
  and 390x844, light and dark (`localStorage codaf-theme`), plus a probe for links in the cards,
  the computed pill fill and left bar, `_LAYOUT_VIOLATIONS_JS`, and console errors.

## Follow-ups
- #157's three review follow-ups (per-run card, `(N)` for 7 days, no index, `runs_root` unset in
  the run-folder test) were done in #175.
