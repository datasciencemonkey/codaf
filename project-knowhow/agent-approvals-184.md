# Main-Agent Approvals: Bound MCP Service and Proposed Runs (#184)

Items 1 and 2 of #184. Code: `genie/client.py` (`invoke_tool`, `approve_and_execute_write`,
`mcp_approval_hmac_fields`), `api/attention.py` (`proposed_run` items,
`approve_and_launch_ticket`, `/api/proposals/{id}/approve|dismiss`), `db/repos.py`
(`MAIN_AGENT_INTAKE_SOURCE`, `IntakeRepo.claim_next`), migration 181,
`components/AttentionQueue.tsx` (`ProposedRunCard`, the MCP service pill), `App.tsx` handlers.
Tests: `tests/test_mcp_service_binding_184.py`, `tests/test_proposed_runs_184.py`,
`AttentionQueue.agent.test.tsx`, `App.agentApprovals.test.tsx`.

## MCP write approvals are bound to their service
- Before #184 the approval row had no service and `/api/mcp-approvals/{id}/approve` took
  `mcp_service` from the request body with a Genie One default, so a write queued for
  `main.tools.jira_mcp` ran against `system.ai.genie_one_mcp` (or any service the body named).
- Migration **181** (build-plan issue 8's block: this is a main-agent follow-up) adds
  `codaf.mcp_write_approvals.mcp_service`. `invoke_tool` stores the validated service.
- The row HMAC domain is now `codaf.mcp_write_approvals.v2` over
  `(approval_id, tool_name, args_sha256, launched_by, mcp_service or "")`. Rows signed under v1 all
  have a NULL service and are refused before the HMAC check.
- **Backfill pitfall (review):** `backfill_row_hmacs` runs at every boot and used to sign every
  row with `row_hmac IS NULL`. A DB writer could rebind `mcp_service` and clear the MAC, and the
  next boot would bless it. It now signs only `mcp_service IS NULL` rows (never approvable): a
  service-bound row is always signed when queued, so an unsigned one stays unsigned and fails.
- `_validate_mcp_service` requires a name character first and at most 128 chars: `.` used to pass,
  and httpx normalised `/ai-gateway/mcp-services/.` to the collection URL.
- `approve_and_execute_write(..., expected_mcp_service=...)` has **no default**. The claim is
  `WHERE status='pending' AND args_sha256=%s AND mcp_service=%s`, the execution uses the service
  read back from the claimed row, and the post-claim check compares it to the expected one.
  A mismatch or a NULL service raises `PermissionError` (HTTP 409) and leaves the row pending:
  the owner can still Reject it. A tampered service fails the row HMAC and rolls back.
- The API body is `{expected_args_sha256, expected_mcp_service}`; an old body (no service) is 422.
  The card shows `Runs on <service>`; a NULL-service card shows a warning and disables Approve.
- The read allowlist is unchanged (#182/#183: Genie One only, no cancel).

## dispatch_run proposals
- **Pitfall found:** the worker's `claim_intake_items` claimed every queued intake row and set it
  `triaged`, so a `dispatch_run` row vanished on the next tick. `claim_next` now skips
  `source = 'main_agent'`; only the owner resolves those (`approved` / `rejected`, `resolved_at`).
  Path A rows are still triaged.
- `POST /api/intake` (which refused `source = 'main_agent'`) was deleted in #200: the only intake
  writers are Path A (`source = 'path_a'`) and `dispatch_run`, so a Proposed run card always
  comes from `dispatch_run`. For a 422, raise `HTTPException` in the route: a pydantic
  `field_validator` raising `ValueError` came out of the app as an unhandled
  `RequestValidationError` in the httpx ASGI test client instead of a 422 (not investigated
  further).
- `dispatch_run` refuses a new proposal (`too_many_pending_proposals`) once 50
  (`MAX_PENDING_PROPOSALS`, = the Attention `PROPOSAL_LIMIT`) are queued, so no proposal is ever
  past the list and unresolvable. It also rejects non-int issues (`"78"` was coerced to [7, 8],
  `True` to [1]).
- `/api/attention` reads at most 50 queued proposals and parses the body in Python
  (`proposal_issues`: `{"action": "launch", "issues": [sorted unique positive ints, 1–50]}`), never
  with a SQL cast that would fail the whole endpoint on one bad row. Malformed rows are skipped.
  Tickets come from one `ANY(...)` query matched in Python. Each ticket carries title (agent text),
  hash, paths, dependencies, estimate, `approved`, and the trusted issue URL;
  `unknown_issues` lists issues whose ticket is gone (Approve is disabled, Dismiss only).
- **Approve** (`POST /api/proposals/{id}/approve`) locks the queued row (`FOR UPDATE`), requires
  the request's ticket list to equal the proposal's issues exactly, and calls
  `approve_and_launch_ticket` (the body of Approve & Launch, extracted unchanged) per ticket in
  one transaction. Any 404/409 rolls back every approval and run. Runs are only `queued`: the
  worker's 6-check Gate still decides. Then the row becomes `approved` and a
  `run_proposal_approved` event is written. An already-approved ticket is re-approved at the
  reviewed hash; `dispatch_run` never launches it on its own (tested with a worker tick).
- **Dismiss** sets `rejected` and writes `run_proposal_dismissed`; tickets and runs are untouched.
- The card is `codaf-untrusted` with the shared `untrusted-agent-banner` ("Untrusted Agent
  Proposal"). Titles are React text nodes in `.codaf-proposal-title`; issue links are rendered
  below the ticket list, outside the untrusted text. Filed under the Tickets filter; counts in
  `(N)`; no OS notification.
- A pending proposal and the plain Ticket Approval card for the same unapproved ticket both show.
  Approving either works; the other path then sees the approval (`already_active` on relaunch).

## Capture (no new Chrome test)
- Throwaway `/tmp/cap184/capture_184.py` (the #161 recipe: `CAP_OUT=... PYTHONPATH=tests uv run
  --no-sync pytest -p conftest -o addopts="" -s <file>`) seeds one approved and one unapproved
  ticket whose title is `<img onerror>` + Markdown, a `dispatch_run` proposal, and one MCP write on
  `main.tools.jira_mcp`; captures 1440x900 and 390x844, light and dark; probes images, links
  inside the untrusted text, the service pill, horizontal overflow, layout violations and console
  errors (all clean).

## Review follow-ups not done here
- The orchestrator's `invoke_mcp_tool` still defaults `mcp_service` to Genie One at queue time, and
  the model may name any service (not checked against the factory's `mcp_services`). The card shows
  the service and the owner must approve it; tightening this belongs with retiring the
  orchestrator (#184 item 3).
- The proposal card (like Ticket Approval) shows a 10-char hash prefix and no ticket body.
- The MCP write card has no Untrusted banner (text-only rendering, pre-existing).
- A dismissed proposal can be filed again (dedupe covers queued rows only); nothing launches.
- Pre-existing: a claimed write whose MCP call raises stays `approved` and leaves the queue.

## Still open on #184
- Items 3–5 (retire `llm/orchestrator.py`, port refusal fallback and truncation alert, minor
  usage-write / disconnect / poll-interval fixes).
