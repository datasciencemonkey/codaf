# Floorplan backend asks, part A: sign-ins in progress, decided approvals, flag dismissal (#220)

Items 1, 2, 6, 7, 8, 9 and 12 of #220 (connections and approvals). Part B (the conversation
and the live streams: items 3, 4, 10, 11, 13 to 19) is below. Builds on
`floorplan-contract-198.md`, `floorplan-s3-211.md` and `floorplan-s4-212.md`.

## Sign-ins in progress (`ConnectionsView.*.flow`)
- Both services now keep what the owner reads next to the device code, and expose it through
  `pending_flow()`: `SecureCodeSignIn.pending_flow()` (its one flow) and
  `GitHubTokenVault.pending_flow()` (the newest of up to 8, none once a token is held). Each
  returns the opaque `flow_id`, `user_code`, `verification_uri` and `expires_at` (epoch), never
  the device code. An expired flow is `None` (the vault prunes; secure code compares the clock).
- `flow_id` stays in the view: it is required by `DeviceFlowView`, and the page needs it to poll
  (GitHub) or confirm (Databricks). It is an opaque handle, not a credential.
- `step` is fixed per provider: `enter_confirmation` for Databricks (two-code flow, no polling),
  `waiting` for GitHub (the page polls). The frontend fake already used these.
- `github.state` is `pending` while a flow is live and no token is held. The Databricks
  `background.state` keeps the session state (`on` while signing in again, `off`, `expired`),
  never `pending`: a re-sign-in is not a disconnection (S3).
- **`POST /api/github/auth/start` answers 409 "GitHub is already connected."** once the vault
  holds a token, without calling GitHub. Frontend follow-up: S3's hook shows any start failure as
  "Couldn't start connecting" and does not re-read the view, so a tab whose view is stale (GitHub
  connected in another tab) should treat this 409 as connected, as it already does for the
  poll's "already authenticated". `GitHubAlreadyConnectedError` subclasses
  `GitHubAuthError`, so the route must catch it before the generic 400 mapping. The poll still
  refuses a session swap ("already authenticated") for a flow started before the token landed.

## Answered questions stop waiting
- An answer is the run's one `codaf.messages` row with `direction = 'owner_to_run'` (unique
  partial index). The run stays `awaiting_input` until `resume_answered_runs`, which needs no
  sign-in (unlike `resume_decided_runs`), so an answered run's `needs_you` is null, and
  `question:<run_id>` is no longer pending.

## Decided approvals (`/api/approvals` and `/api/approvals/{approval_id}`)
- Each kind's reader runs **one query: pending OR the owner's own decision**, scoped by
  `_Scope(owner, window, only)`. The list passes `window = DECIDED_WINDOW` (24 h; the newest
  `DECIDED_LIMIT` = 50 decisions); the lookup passes `window = None` (any time) and `only` (the
  id after `kind:`). The lookup's ids are regex-checked first, so a non-numeric
  `proposal:`/`command:` key is a 404, never a failed `::bigint` cast (500).
- **Never another user's decision.** The decider column per kind: `intake.launched_by`
  (proposals are raised in the owner's conversation; the intake row has no decider),
  `run_approval_requests.decided_by`, `messages.launched_by`, `mcp_write_approvals.approved_by`,
  `judge_flag_dismissals.launched_by`. Another user's decision is not pending either, so it
  simply disappears.
- **Receipts are app-written verbs only**: Approved (proposal), Allowed (command, tool write),
  Denied, Answered, Dismissed. No time (the browser formats `decided_at` in the owner's zone), no
  agent text, no answer or deny note. A decided view has `actions: []` and
  `requires_hold: false`.
- Status mapping: intake `approved`/`rejected`; requests `approved`/`rejected`; tool writes
  `approved` (claimed, executing) and `executed` both map to `approved`, `rejected` to `denied`.
  Known wrinkle: when `approve_and_execute_write` refuses a claimed write on a recomputed-hash
  mismatch it sets `rejected` and keeps `approved_by` (the owner), so that rare refusal reads
  "Denied" although the owner clicked Allow (the approve call itself answered 409).
- An answered question's `created_at` is `LEAST(runs.last_event_at, answered_at)`. Nothing
  records when a run entered `awaiting_input` except `last_event_at`, which the resume sets to
  NOW(): so `created_at` is the ask time until the resume, then the answer time (it moves once,
  never past the answer).
- Each reader keeps only its own newest `DECIDED_LIMIT` decided rows (`_newest_decided`) before
  the per-row work (the proposals' ticket query, each question's run-folder read), then the list
  caps all kinds together.
- The frontend already filters on `status === "pending"` everywhere (`useApprovals`,
  `floorModel`, `NeedsYou`), so adding decided items to the list needed no frontend change.

## Flagged content: `POST /api/runs/{run_id}/flags/dismiss`
- Bound to what the card showed: `ApprovalFlag.results_event_id` goes back in the body, and it
  must still be the run's newest worker-recorded `run_results` event within `INJECTION_WINDOW`
  (else 409 "The flags changed since you reviewed them"), so a newer (maybe blocked) flag the
  owner never saw is never dismissed. Recorded in `codaf.judge_flag_dismissals` (migration 173,
  primary key `results_event_id`) plus a `judge_flags_dismissed` human event. 404 when there is
  nothing to dismiss, 409 when already dismissed (`ON CONFLICT DO NOTHING RETURNING`). The
  flags stay in the run's results; a newer results event with flags waits again.
- A table rather than only the audit event: `codaf.events` has no index on `type` or `at`, so
  "dismissed in the last 24 h" would scan it; the primary key also makes the once-only 409
  atomic.
- The decided list keeps a dismissed card for `window` after the dismissal, so the reader's
  inner results filter is `INJECTION_WINDOW + window` (the lookup drops it), while pending still
  requires `at > NOW() - INJECTION_WINDOW`. Pending rows sort first and keep the old 50-run cap.
- The legacy `/api/attention` `injection` cards ignore dismissals (the old UI is unchanged).

## `arguments_sha256` (documented in `ApprovalToolWrite`)
- `canonical_tool_hash` = sha256 of Python `json.dumps({"tool", "arguments"}, sort_keys=True,
  separators=(",", ":"))`; `ensure_ascii` is on by default, so every character outside
  U+0020-U+007E is a lowercase `\uXXXX` escape (surrogate pairs above U+FFFF), which
  `JSON.stringify` does not do. The preview is `json.dumps(args, indent=2, sort_keys=True)`
  after the JSONB round trip.
- A browser re-hash is exact only when every number is a safe integer written without `.`/`e`:
  `2.0` stays `2.0` in Python but parses to `2` in JS, and JSONB turns `1e16` into an integer.
  `test_a_tool_writes_hash_is_the_documented_canonical_json_of_its_preview` pins the recipe
  through the real queue path (`GenieOneClient.invoke_tool`).

# Part B: the conversation and the live streams (items 3, 4, 10, 11, 13 to 19)

Builds on `one-conversation-206.md`, `one-input-221.md`, `floorplan-s1-209.md` and
`floorplan-s2-agent-panel-210.md`. Tests: `tests/test_floorplan_asks_220.py` (plus the title
test in `test_agentbricks_main_agent_182.py`). Migration **184** (build-plan issue 8's block).

## Reset conversation memory (item 3): `POST /api/conversation/memory/reset` → 204
- `api/conversation.py` (new module, no body). `ConversationSummaryStore.reset` stores an
  **empty** summary with `through_seq` = the conversation's newest `codaf.turns.seq` and model
  `owner_reset`. Deleting the row instead would set `through_seq` back to 0 and the next refresh
  would fold every old turn (the injected text too) into a new summary.
- Race-safe for free: `save()` only writes when its `through_seq` is newer, so a refresh that
  started before the reset cannot put the old summary back. No turns yet: nothing to store.
- It does not touch the replay: the agent still sees its latest turns verbatim
  (`agentbricks.agent_messages`, library-owned) until newer turns push them out.
- AGENTS.md invariant 7 now names the reset as the one other summary write.

## The conversation read (item 4): index 184 plus a query that can use it
- Measured (throwaway `/tmp/pf220b/explain_conversation.py`, pgserver 16.2, one owner, 3
  envelopes a turn, `EXPLAIN ANALYZE` median of 7):
  | turns × envelope size | old `DISTINCT ON` | old + index | new query | new + index |
  |---|---|---|---|---|
  | 10k × ~0.8 KB (inline) | 228 ms | 78 ms | 20 ms | **12.8 ms** (index-only) |
  | 10k × ~2 KB (toasted) | 65 ms | 41 ms | 9 ms | 9 ms (seq scan) |
  | 50k × ~2 KB (toasted) | 150 ms | 151 ms | 47 ms | 47 ms (seq scan) |
- The win is mostly the query: the old one carried every envelope row (its JSON) through a
  window function and two sorts. The new one aggregates `(MIN(created_at), MAX(envelope_seq))`
  per surface, pages that, then joins the primary key for the page's 26 newest envelopes.
  `idx_codaf_a2ui_surfaces_owner_turns (launched_by, surface_id, envelope_seq) INCLUDE
  (created_at) WHERE conversation_id IS NOT NULL` makes the aggregate an index-only scan when
  the heap is wide; with toasted JSON the heap is small and the planner seq-scans either way.
- Still O(turns) per read (an exact first-envelope page needs a per-turn row). Fine at a
  single owner's scale; revisit past ~100k turns.

## Turn frames on `/api/a2ui/stream/{turn_id}` (items 10, 11, 14)
- The legacy `a2ui` envelopes and `end` stay (the old UI reads only those). Added: a `turn`
  frame (a whole `TurnView`, no `id:` line so `Last-Event-ID` stays the envelope seq) when the
  stream opens, whenever the step changes, and a last one (`done` or `error`) right before `end`.
- Steps are **state, not events**: `A2UISurfaceState.activity`, set by the route from the
  agent's `TOOL_CALL` (`TURN_ACTIVITY`, plain words, one per `MAIN_AGENT_TOOLS` name, no
  ellipsis: the Floor appends " · 0:07") and cleared on `TOOL_RESULT`. A tool that finishes
  before the stream loop looks is never shown. That is fine for a label; a test must hold the
  tool (the test client, httpx `ASGITransport`, buffers the whole streamed body, so a test can
  never wait for a frame: hold on the turn's state, then sleep briefly).
- The legacy progress cards keep `_TOOL_STATUS_LABELS` (the old UI shows them).
- Errors: `A2UIEngine.record_turn_error` sets the live error and `codaf.a2ui_surfaces.turn_error`
  on the newest stored row (the old UI's alert card row), so `GET /api/conversation` reads the
  turn back as `status: "error"`, `error`, `surface: null`. The words are app-written
  (`plain_turn_error`: outcome or exception class), never upstream text. Main-agent outcomes
  other than `ok` (rate limit, auth, iteration cap, interrupted) come back as DONE, not ERROR:
  the route checks `done["outcome"]`.
- The error frame's `surface` is null even though the a2ui frame before it carried the alert
  card: the Floor's `turnUpdate` applies `surface: null`, so the card goes and the words stay.
- The last frame's links are best effort: a failed read logs and sends empty lists, so the
  old UI still gets `end` (review, #220).
- **Links (item 11).** `MainAgentTurn.turn_id` (the surface id) reaches `dispatch_run`, which
  writes `codaf.intake.turn_id` on a **new** proposal (a reused queued one stays under the turn
  that first raised it). `approve_proposal` writes `intake.run_ids`. `memory.conversation.
  turn_links` reads both (owner-scoped) for the stream's last frame and the conversation read.
  Run ids appear only after approval, i.e. on the conversation re-read the Floor already does.
- **Title (item 14).** `_final_envelope` drops a card title equal to the prompt (whitespace and
  case folded); `create_structured_surface(title=None)` builds an untitled `Card` (the catalog's
  `Card.title` is optional). Default titles ("CoDAF Planner") stay for the old UI.

## The contract run stream: `GET /api/floor/runs/{run_id}/stream` (items 16, 17, 19)
- **A new path, not the legacy one.** Both formats name their frame `run_event`, so "alongside"
  on one stream would show the old UI every line twice (its `formatTranscriptLine` renders a
  `RunEventView` as raw JSON). The legacy `/api/runs/{id}/stream` is unchanged (404 before
  streaming, `end` with `missing`); `runs.tail_run_events` is the shared reader.
- FastAPI 0.166's native SSE (`response_class=EventSourceResponse`, an async generator yielding
  `ServerSentEvent`, return annotation `AsyncIterator[RunEventView | RunEndView]`) documents the
  stream as `text/event-stream` with `itemSchema.properties.data.contentSchema` → both views
  land in `components.schemas`. It also adds `Cache-Control: no-cache`, `X-Accel-Buffering: no`
  and its own `: ping` every 15 s. A `ServerSentEvent` item skips validation, so the views are
  built (validated) before yielding.
- **The FastAPI floor is 0.140.8** (`pyproject.toml`; the lock still pins 0.166.0). Measured
  in a throwaway venv, one version at a time: `fastapi.sse` exists from 0.135.0 and the stream
  runs there, but before 0.140.8 the stream's item type never reaches `components.schemas`
  (the export differs and the missing-run test fails). At 0.140.8 the whole suite passes and
  `export_openapi.py --check` is byte-identical. Relocked with `UV_DEFAULT_INDEX=<proxy> uv lock
  --python 3.11` then `scripts/rewrite_lockfiles.py`: the diff is the specifier plus a
  reordered `resolution-markers` line (uv 0.13.5), and no proxy URL.
- Why not `responses={200: {"model": ...}}` on the legacy route: the model lands under the
  route's media type, `application/json`, whose schema was `{}`; adding `$ref` there is a
  breaking change to the compat check.
- Mapping: a row → `seq` = `event_id`, `kind` = its type, `text` = the first of the
  workstation's text keys (`text`, `message`, ..., `$ command`), else its JSON. A `run_results`
  row with guardrails reads "1 command blocked · 1 piece of content flagged, not blocked" and
  carries the worst (`judge_blocked` > `hook_denied` > `judge_flagged`). A line → `seq` = its line
  number; pf-guard `deny` → `hook_denied` (text the command); pf-judge records → blocked or
  flagged through `listed_judge_flags`, so a score in the block band is a block whatever the
  record says, and the text is only the tool (the judge's own text is never shown). `at` is the
  row time, else the line's own timestamp, else empty. `seq` can repeat across the two
  sources; the SSE id (`<event_id>` / `f:<line>`) is the key, as the Floor already uses it.
- A run that never existed (or was deleted) ends at once with `run_end` `state: null`.
- **Every field of a line is hostile** (review, #220): `safe_iter_event_lines` only promises a
  JSON object. `outcome: ["x"]` made `in frozenset` raise, and `"ts": 1e400` written as an exact
  integer made `/ 1000` overflow, which ended the stream at that line on every reconnect (the
  agent could hide the rest of its run). Each field is type-checked before use, `at` is parsed
  (`datetime.fromisoformat`, or epoch below 1e14) or empty, and the route maps any line that
  still fails to a plain empty `line` frame instead of ending the stream.

## Merged and closed PRs (item 18)
- `GitHubClient.pull_request_state` (`GET /repos/{repo}/pulls/{n}`: `merged` → merged, `state`
  closed → closed, else open) behind `GitHubPublisher.pull_request_state`, which returns None
  while the vault holds no token. The token never leaves process memory.
- `FactoryWorker.track_pull_requests` runs from `tick()` every `PR_CHECK_INTERVAL_SECONDS`
  (300): at most `PR_CHECK_BATCH` (20) `in_review`/`done` runs with a PR number and no final
  state, least recently checked first (`runs.pr_checked_at`). Fenced writes of `runs.pr_state`;
  one `github` event (`pull_request_merged` / `pull_request_closed`) on the change. A rate limit,
  a 401 (a revoked token is a plain `GitHubAPIError(401)`, not `GitHubAuthError`), a 10 s
  timeout or a sign-out ends the pass; one repo's 403 or 404 bumps `pr_checked_at` and moves on
  (a `break` there would leave that run first in line and starve the rest). It runs inline in
  `tick()`, so each call is bounded by `PR_CHECK_TIMEOUT_SECONDS`.
- Merged and closed are final here: a reopened PR keeps reading closed. The run's own state is
  unchanged (`closed_unmerged` still has no writer); moving runs on GitHub's word is a decision
  for later. The factory's `config.repo` must be `owner/name` (what the publisher used).

## Not done here
- **Item 13 (`TurnRequest.mode` optional) is breaking under #204**, verified with
  `check_contract_compat.compare`: `required` losing `mode` is "no longer required" and a
  `default` is an added keyword (a nullable `anyOf` is a type change too). It needs a
  `contract-` PR (`mode: Literal[...] = "plan_coding"` in `api/a2ui.py`); no backend work is
  left, the agent already ignores `mode`. The contract landed in #242 (`floorplan-contract-198.md`); the fe- regeneration follows.
- **Retried turns** (`POST /api/a2ui/event` `run_genie_followup`, the old UI's Retry button)
  run without a `turn_id` and outside the live surface, so a proposal they raise has no turn
  link and their errors are not recorded as `turn_error`. The Floor re-sends instead.
- **Item 15** was already true: with no main agent and no orchestrator `agent.ready` is false
  with "The agent isn't set up on this install." (`test_agent_signed_out_lists_builtin_...`).
  Every runtime attaches the orchestrator, so a deployed app always reads ready.
