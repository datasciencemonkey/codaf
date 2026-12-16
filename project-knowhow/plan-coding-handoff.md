---
description: Plan Coding hand-off (#106). The server builds the "Next step" section (prefilled GitHub issues/new links, copyable canonical bodies, one sync_factory_issues button), the openUrl allowlist and 8000-char limits, why the sync action must stay client-side, and QA harness teardown pitfalls.
---

# Plan Coding Hand-Off Know-How

Verified while building issue #106 (`backend/codaf/llm/plan_handoff.py`, `orchestrator.py`,
`github/links.py`, `shared/a2ui-catalog.json`, `App.tsx` `handleA2UIAction`) with
`tests/test_plan_handoff.py` (real pgserver), `frontend/src/App.planHandoff.test.tsx`, and the live
`DualListenerServer` in headless Chrome at 1440x900 and 1280x800, light and dark.

## The server builds the hand-off, not the LLM
- CoDAF never writes drafted tickets to GitHub (`/api/tickets/draft` stays preview-only). The final
  `plan_coding` card ends with one top-level `handoff-section` Column. The server appends it whenever
  the turn's latest `draft_tickets` call validated, whatever the LLM rendered.
- The `draft_tickets` tool clears `drafted["batch"]` at the start of every call and sets it only on
  success. A later failed call (`ValueError` for a denied path or unknown `depends_on`) therefore
  removes the hand-off. No hand-off on `ask_genie`, on an empty draft, or on alert outcomes
  (truncated, iteration cap, refusal).
- `handoff-` ids are reserved for the server. Top-level LLM blocks with that prefix are dropped
  before merging.
- If the LLM never called `render_surface`, the card is `CoDAF Planner` with `answer-md` followed by
  the hand-off, not `create_turn_surface`.
- Closing narration (`final-narration-md`) now follows the card's children, so "Review the tickets
  above" sits above the hand-off. It used to be prepended.
- The hand-off changes only the final envelope. The async path's live sink still persists it, so
  one prompt is still one surface (#100) and a reopened thread shows the same section.

## Prefilled issue links
- `trusted_new_issue_url(repo, title=, body=, host=)` takes its path only from the validated
  `owner/name` (the same `_REPO_SEGMENT` and host rules as `trusted_issue_url`). Title and body are
  query values built with `urlencode(..., quote_via=quote)`. `urlencode` passes `safe=''`, so `/ & # ?`
  are percent-encoded and spaces become `%20`, not `+`. Drafted text cannot change the link target.
- `MAX_PREFILLED_URL_CHARS = 8000`. Above that the button links to the title-only URL and a `Text`
  note says to paste the body below. A real 45-line goal produced a 10,627-char URL.
- The prefilled body is the exact `render_ticket_body` output, so `parse_declared_paths` and
  `parse_depends_on` round-trip it. In the real browser, the synced Attention Queue cards showed the
  declared paths and "Depends on #10" parsed back out of the filed bodies.
- The `openUrl` validator allows only `github.com` and the workspace host. A GHES vault host
  produces a link that would fail validation and take the whole card down with it. The builder
  checks `is_allowed_open_url()` first, omits the button, and keeps the body plus a note. The
  orchestrator takes `github_host` (runtime passes `github_vault.host`).

## A2UI validation traps
- `create_structured_surface` checks required props only on top-level blocks. Nested children get
  the recursive catalog, URL and action checks only.
- Markdown text is rejected on `![...](...)` or raw HTML (`A2UIValidationError`). Ticket titles
  therefore go into Card `title` and `Text` (plain, React-escaped), never Markdown.
  `_final_surface` retries without the hand-off on `A2UIValidationError`, for example at the 256 KB
  payload cap, so the planner card still renders.

## The sync action is client-side only
- `allowedActions` feeds both Python `ALLOWED_ACTIONS` and TS `ALLOWED_CATALOG_ACTIONS`. Adding
  `sync_factory_issues` also lets it through the WebAuthn-exempt `/api/a2ui/event` route, which
  answers a generic no-op `ok` (tested). Privileged work must not happen there.
- `handleA2UIAction` handles `sync_factory_issues` before the event POST. It picks
  `payload.factory_id`, then the selected factory, then the first one. Blocked by GitHub sign-in or
  configuration, it shows the same `syncBlockedReason` as an error banner. Otherwise it calls
  `setTab("attention")` and the existing guarded `handleSyncFactory`. The call site wraps it in
  `runGuarded`, so a cancelled passkey is already handled.
- Jumping straight to the Tickets filter is not wired. `AttentionQueue` keeps the filter in
  internal state, so that needs a new prop.

## Tests and QA harness
- Spy on GitHub with `monkeypatch.setattr(httpx.AsyncClient, "send", ...)`, passing non-GitHub
  hosts through because the ASGI test client also uses it, and stub `GitHubClient.create_issue`.
  The Anthropic SDK uses `httpx2`, so gateway traffic does not hit the spy.
- Mock gateway: the drafting call is the request carrying `output_config.format`. Route the main
  loop on the previous `tool_use` name in `messages[-2]`.
- In Playwright, stub `window.open` with `add_init_script` to capture the URL without leaving the
  app. Delete synced tickets through psycopg between viewport/theme runs, so each run re-proves the
  Tickets count goes up (1 -> 4 here).
- jsdom: the Attention Queue title is split across text nodes, so `getByText(title)` fails. Assert
  on `textContent`.
- `DualListenerServer` ignores SIGINT. SIGTERM stops it but leaves the pgserver postmaster running.
  Stop it by PID using the anchored `pgrep -f '^\S*postgres -D <pgdir>'`.
- `src/motion/gsapMotion.test.ts` (the reveal starts at opacity 0) fails under heavy host load
  (load average 16 on 8 cores), even without the #106 test file, and passes on its own.
