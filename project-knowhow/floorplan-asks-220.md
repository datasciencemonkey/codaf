# Floorplan backend asks, part A: sign-ins in progress, decided approvals, flag dismissal (#220)

Items 1, 2, 6, 7, 8, 9 and 12 of #220 (connections and approvals). Part B (conversation and
turns: items 3, 4, 10, 11, 13 to 15) follows #221. Builds on `floorplan-contract-198.md`,
`floorplan-s3-211.md` and `floorplan-s4-212.md`.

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
