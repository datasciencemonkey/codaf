# Attention Queue: pf-judge `injection` Items (#157)

Code: `backend/codaf/api/attention.py` (query + items), `api/runs.py` (`listed_judge_flags`),
`frontend/src/components/AttentionQueue.tsx`. Tests: `tests/test_attention_injection_157.py`,
`frontend/src/components/AttentionQueue.injection.test.tsx`. Bands and the record shape:
`v1-worker-hardening-140.md`; the `run_results` event: `v1-publisher-results-145.md`.

## Source: the recorded event, never the run folder
- One `injection` item per **listed** judge flag in the **newest** `codaf.events` row with
  `type = 'run_results'` **and** `source = 'run_folder'` per run (`DISTINCT ON (run_id) …
  ORDER BY run_id, event_id DESC`). Only the worker writes that source, after download. The
  endpoint never opens `hook_events.jsonl`; a test plants a blocking record in a run folder with
  no event and expects no item.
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

## Lifetime (no migration)
- There is no dismiss or acknowledge for any Attention item: items leave when their source
  changes or ages out. Injection items follow `failed`: **7 days** (event `at`), at most **50**
  items, newest run first. No migration was needed, so no block was taken.
- Item `id` is `injection:<run_id>:<index>`: the recorded event is immutable, so the index is
  stable across polls.
- They count in the nav badge and the `(N)` title (not in `NON_URGENT_KINDS`). They do **not**
  fire OS notifications (`attentionNotificationKey` returns null for unknown kinds).

## View
- The card reuses the RunResults judge styles: the article is `codaf-item codaf-rr-judge
  is-blocked|is-flagged`, the pill `codaf-rr-pill` ("Blocked" / "Flagged, not blocked"). The
  sheet arrives through `import { judgeScore } from "../runs/RunResults"`. `.codaf-rr-judge`'s
  3px left bar wins over `.codaf-item`'s border because component sheets load after
  `styles.css` (`main.tsx` order).
- Score via the shared `judgeScore` (truncated: 0.8999 reads 0.89, never a blocking 0.90). No
  score text when `probability` is null (a fail-closed judge failure).
- The tool name is agent-written: a React text node in a `<p>`, no links on the card at all.
  Each card carries the run card's provenance line ("convenience copy from the run folder, not
  an audit record").
  "Open run" is `onInspectRun(run_id)` (Factories tab, run card focused).
- New "Judge" filter chip; `bucketOf("injection") = "judge"`, so the counts still add up.
- `homeStyles.test.ts` scans every component for `pf-*` tokens, so even copy or a comment
  saying "pf-judge" in a `.tsx` fails "styles every pf-* class". The card says "injection judge".
- Use a `<span>` (not `<p>`) for the note inside the flex-column card: `<p>` margins doubled the
  gap (caught only in the Chrome capture).

## Capture (no new Chrome test)
- Throwaway `/tmp/cap157/capture_157.py`, run with `PYTHONPATH=tests uv run --no-sync pytest -p
  conftest -o addopts="" -s <file>` (the #161 recipe). It seeds a factory, two `done` runs and
  two `run_results` events, serves `DualListenerServer`, and captures `/#attention` at 1440x900
  and 390x844, light and dark (`localStorage codaf-theme`), plus a probe for links in the cards,
  the computed pill fill and left bar, `_LAYOUT_VIOLATIONS_JS`, and console errors.

## Follow-ups (from the un-anchored review, not done)
- An agent can forge up to 20 "Blocked" items per run; three runs fill the 50 cap. One card per
  run with a count would bound that. Injection items also count in the `(N)` title for 7 days.
- `codaf.events` still has no index; add `(run_id, event_id DESC) WHERE type = 'run_results'` in
  a migration block when it matters.
- `test_the_run_folder_is_never_read_at_request_time` does not set `runs_root`, so a read
  through the `allowed_root` guard could be rejected and still pass.
