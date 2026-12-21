---
description: Verified Anthropic Tool Runner multi-iteration telemetry, structured Alert error mapping, retry context injection, verbatim-quote preference distillation & evals
---

# AI Orchestrator, Telemetry, Preferences & Evals Know-How

Verified lessons captured during Cycle 6 (`#69`, `#70`, `#71`, `#72`, `#73`) against real embedded PostgreSQL 16.2 (`pgserver==0.1.4`) and real headless Google Chrome Playwright CUJ.

## Multi-Iteration Usage & Unity Gateway Spend Rollup (`#70`)
- Never read only `final_msg.usage` from `runner.until_done()` — that silently drops earlier Tool Runner iterations' tokens, cache writes, request IDs, and tool counts. Iterate `async for msg in runner:` and persist one `codaf.llm_calls` row per iteration, rolling up `usd_cost` into `codaf.runs.usd_spent` when `run_id` is set.
- Include non-run orchestrator calls (`codaf.llm_calls WHERE run_id IS NULL AND at >= date_trunc('day', NOW())`) alongside `codaf.runs.usd_spent` in Gate #5's daily spend check without double-counting run-linked calls.
- Share one underlying `DefaultAsyncHttpxClient` pool per `AnthropicOrchestrator` instance via `self._base_client.with_options(api_key=token)` and call `await orchestrator.aclose()` during `bootstrap_runtime` teardown.

## Structured Stop-Reason & Gateway Error Mapping (`#69`)
- Map every non-normal `stop_reason` (`max_tokens` → `truncated`, `pause_turn`/`tool_use` at iteration cap → `iteration_cap`, `refusal` → `refused` with optional `refusal_fallback_model`) and every Anthropic SDK exception (`RateLimitError`, `AuthenticationError`, `APIStatusError`, `APITimeoutError`) into validated custom-catalog A2UI `Alert` envelopes rather than letting 500s escape.

## Retry Failure Context & `report.json` Ordering (`#71`)
- Write bounded (`<= 16 KiB`) untrusted `report.json` **before** `result.json` (which MUST always remain written LAST via atomic rename as the primary completion signal), and read it strictly through `O_NOFOLLOW` + size caps (`safe_read_run_report`).
- When serializing `previous_attempt_context` for `instructions.md`, do NOT use `sort_keys=True` before length truncation — alphabetically `"report"` precedes `"summary"`, causing large report payloads to truncate away the concise failure `summary`. Always place `parent_run_id`, `state`, `exit_code`, and `summary` first.

## Anti-Injection Preference Sanitization & Prompt Caching (`#72`, `#73`)
- Normalize `value_text` via `unicodedata.normalize("NFKC", ...)` while rejecting newlines, control chars (`Cc`/`Cf`), bidi overrides (`U+202A`–`U+202E`, `U+2066`–`U+2069`), zero-width chars, and Markdown headings (`#`). Enforce `status == 'quarantined'` on `activate()`.
- (Deleted in #278: no caller after #273.) `PreferenceDistiller` read ONLY stored `codaf.turns` where `role = 'user'` and `launched_by = owner_user`, requiring every extracted suggestion's `quote` to be an exact verbatim substring of the stored owner turn (`source_ref="turn:<id>"`).
- Split `system` into two blocks: Block 1 = static cacheable operational manual (`cache_control: {"type": "ephemeral"}`), Block 2 = dynamic delimited owner preferences (`<<<BEGIN_OWNER_STYLE_PREFERENCES ...>>>`) so changing preferences never busts the static prompt cache.
