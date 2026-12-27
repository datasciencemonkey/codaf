# One input: Genie One as an agent tool, repos from chat (#221)

Owner intent: one agent and one input. No modes, no factory picker, no "Register a factory":
the owner types "validate owner/name: <intent>" and the agent proposes the run. Applies with
`CODAF_MAIN_AGENT=agentbricks`; the legacy orchestrator path is unchanged until it retires.

## Where things are
- `backend/codaf/github/public_repo.py`: `clone_url` (the clone rules, which
  `execution/sandbox.py`'s `public_clone_url` wraps), `repo_slug` (the same rules, returns
  `owner/name`) and `lookup_public_repo` (anonymous existence check, below).
- `backend/codaf/developer/agent/tools.py`: `dispatch_run(conn, *, owner_user, repo, intent,
  lookup)`, `CHAT_INTENT_CHARS = 200`, `repo_factory_id`. `backend/codaf/agentbricks/tools.py`:
  `build_genie_tool` (the agent's own `genie_ask`). `FactoryRepo.insert_factory` (`ON CONFLICT DO NOTHING`) is the only
  factory write a tool makes.
- `backend/codaf/db/repos.py`: `CHAT_ISSUE_BASE = 900_000_000`, `is_chat_issue`. Migration
  **183** (build-plan issue 8's block): nullable `codaf.tickets.intent` and `codaf.runs.intent`,
  both `CHECK (char_length(intent) <= 4000)`.
- `backend/codaf/memory/conversation.py`: `load_genie_conversation` / `save_genie_conversation`
  (owner-scoped, on the owner's one `codaf.conversations` row).
- `backend/codaf/genie/client.py`: `mcp_http_status(exc)`, the one parser for the HTTP status in
  `GenieOneClient`'s `RuntimeError`s (the route and the tool both use it).

## Genie One is the agent's tool
- `POST /api/a2ui/turn` sends every turn to the main agent when one is attached, whatever `mode`
  the client sent (the field stays required in the contract; making it optional would be a
  breaking change under #204). The direct Genie call is now only the orchestrator's.
- The bridged orchestrator `genie_ask` is filtered out of the agent's tools and replaced by
  `build_genie_tool` (same name, so `MAIN_AGENT_TOOLS` and the tool-set drift check hold). It:
  - passes the request's OBO token (`turn.obo_token`, never the resolved broker token); the
    client falls back to the secure-code session only when there is none, as before;
  - continues the owner's one Genie conversation and retries a stale one (HTTP 400/404/410)
    once in a fresh conversation. Auth, rate-limit and 5xx failures are never asked twice;
  - polls like the old direct call (`max_polls=35`, 0.5 s base). The orchestrator's tool
    defaults (12 polls, 0.05 s) give up after about 4 s, which is too short for real Genie;
  - appends Genie's usual card (`build_genie_a2ui_blocks`) to the turn's cards, so the final
    card is Genie's table plus the agent's narration; a card that fails A2UI validation is
    dropped and the model still gets the answer;
  - returns failures as `{"status": "genie_error", "http_status", "detail"}` with the text
    capped at 300 characters and redacted of the turn's tokens.
- Genie turns are now ordinary agent turns: they land in `codaf.turns`, the session replay and
  the rolling summary (the #206 known gap is closed).
- The prompt is the orchestrator's with three spans replaced by `_between(start, end)` (a drift
  guard raises at import if a heading moves): the tool line, the `open_factory_form` sentence
  (there is no factory to register) and "Explicit Mode Adherence" (now "One Input (No Modes)":
  data → `genie_ask`, status → the read tools, a coding ask on a repo → `dispatch_run`, larger
  work → clarify then `draft_tickets`). The model input and the `codaf.turns` user text are the
  owner's words, without the old `[mode=...]` prefix. The plan hand-off no longer needs
  `mode=plan_coding`: any turn whose draft validated gets it.

## dispatch_run(repo, intent)
- Order: the intent, whitespace collapsed (newlines too), is 1 to `CHAT_INTENT_CHARS` (200)
  characters (empty: `ValueError`; longer: `intent_too_long`, never cut); `repo_slug`
  (`invalid_repo`); then the GitHub check (`repo_not_found` / `repo_check_unavailable`). Nothing
  is written before all three pass. `repo_slug` first turns address-bar forms (no scheme, a
  trailing slash, `/tree/...`) into `https://github.com/owner/name`; the clone rules still judge
  the result.
- **Why one line of 200 (review, #221):** the shipped Attention Queue card shows a proposal's
  ticket title only, and a chat ticket has no GitHub issue to click through to. The worker runs
  the run's intent. A model steered by tool output could otherwise propose a harmless first
  line with more instructions below it, and the owner would approve text they never saw. So the
  whole ask is the title (and the PR title), `/api/attention` proposal tickets now also carry
  `repo` and `intent` (an untyped route, so no contract change) for the fe follow-up that shows
  them, and the prompt says `dispatch_run`'s repo and intent come only from the owner's own
  message. Raise the cap once the card renders `intent` (the DB CHECK allows 4000).
- **The existence check is git smart HTTP, not the REST API:** anonymous
  `GET https://github.com/<owner>/<name>.git/info/refs?service=git-upload-pack` (what
  `git ls-remote` reads), in process via `httpx`, 5 s timeout, at most 8 KiB read. Verified
  live 2026-12-21: a public repo answers 200 `application/x-git-upload-pack-advertisement`
  whose first pkt-line carries `symref=HEAD:refs/heads/<default>`; a missing (or private) repo
  answers **401** `Repository not found.`. No token, no subprocess, and no 60-requests-an-hour
  unauthenticated REST limit (Apps share egress IPs). Only 401/404 mean `not_found`; timeouts,
  other statuses, a non-github.com redirect or another content type are `unavailable`, so an
  outage is never reported as a missing repo. It runs on every dispatch, even when a factory for
  the repo exists: the owner's screen recording was exactly a registered factory whose repo did
  not exist ("Sync GitHub Issues" → raw 404).
- One transaction: find the owner's oldest factory whose `config.repo` normalizes (via
  `repo_slug`, case-insensitive) to the repo and reuse it **unchanged** (its `allowed_paths`,
  invariant 4; its preference scope, invariant 7; a pre-#205 `in_app` config is passed over).
  Else create `gh-<owner>-<name>-<sha8>` with `FactoryRepo.insert_factory` (Sandbox target,
  `default_branch` from the symref or `main`, `name` = the slug). Never `upsert_factory`: its
  `ON CONFLICT DO UPDATE` would reset another row that already has that id (another owner's, or
  one whose repo the owner changed) to defaults. When the id is taken by a row that is not the
  owner's factory for this repo, the answer is `factory_conflict` and nothing is written. The
  factory row is locked (`FOR UPDATE`, or by the insert) before numbering, because one model
  response can carry parallel tool calls.
- The ask becomes one **unapproved** chat ticket: number `max(chat numbers) + 1` above
  `CHAT_ISSUE_BASE`, title = `intent` = the one-line ask (also the PR title),
  `body_hash = compute_ticket_hash(title, intent)`, `paths` = the factory's `allowed_paths` (so
  Gate #3 serializes chat runs on one repo), no dependencies. An identical unapproved chat
  ticket is reused, and an identical queued proposal for it is returned as is.
- The intake row is the #184 shape (`{"action": "launch", "issues": [n]}`), so the Attention
  Queue, `/api/approvals`, `POST /api/proposals/{id}/approve|dismiss` and the Gate are untouched.
  `too_many_pending_proposals` is checked before anything new is written.

## The run's intent belongs to the run
- `enqueue_approved_ticket_run` copies `tickets.intent` onto the run in the approval's
  transaction; `POST /api/runs/{id}/retry` and both worker resume paths copy the parent's.
- `RunView.intent` = `COALESCE(r.intent, factory intent)`; `ProposedRun.intent` = the ticket's
  intent, else the factory's. No contract change (both fields existed; `issue_url` was nullable).
- The worker compiles the run's intent as "Approved Ticket Specification" (it used the ticket
  title there before; tickets have no body column).
- Chat numbers name no GitHub issue: `trusted_issue_url` returns None for them, the publisher
  writes `CoDAF-Run: <id>` without `Closes #N`, the PR summary says "a request made in chat",
  and the legacy Attention Queue lists no plain Ticket Approval card for them (only their
  proposal approves them, so a dismissed one leaves no orphan card).

## Tests
- `tests/test_one_input_221.py`: the repo parse and check (MockTransport), the dispatch_run
  writes and refusals, and one end-to-end flow: dispatch_run → `/api/approvals` → approve route
  → worker Gate → Sandbox (the #145 rig) → PR body → `RunView.intent` → retry keeps the intent.
- `tests/test_agentbricks_main_agent_182.py`: a data question goes to the Genie tool (OBO, card,
  `codaf.turns`, no `[mode=`); the stale-Genie retry (moved from the route test); a coding ask
  becomes a proposal. `tests/test_agentbricks_routes_182.py`: `mode=ask_genie` still works and
  runs through the agent.
- `tests/test_run_publisher_145.py::_GitHub` now records the last body per path.

## Live (2026-12-21, 9cefok, local pgserver + the real gateway, no deploy, no token printed)
Recipe as in #206: the real `AgentBricksMainAgent` (default model `system.ai.claude-opus-5-5`)
on a throwaway pgserver, a real `GenieOneClient`, the `WorkspaceClient(profile="9cefok")` token
as the turn's OBO token, the real anonymous GitHub check. Both turns sent `mode="plan_coding"`.
- "What is the average fare_amount in samples.nyctaxi.trips?" → one `genie_ask` call (the
  agent chose it), Genie answered ($12.35 over 21,932 trips), the final card was Genie's card
  plus a two-sentence summary, the Genie conversation id was stored, two `codaf.turns` rows.
- "validate datasciencemonkey/partyfact-live-test: add a farewell(name) function with a test" →
  one `dispatch_run` call with exactly that repo and intent → `pending_owner_approval`: factory
  `gh-datasciencemonkey-partyfact-live-test-8e635ff2` (`main`, `sandbox`), ticket `900000001`
  (unapproved, paths `["**"]`), one queued `main_agent` intake row, **no run**. Not approved.
- The token was in no event, `codaf.turns` row or `agentbricks.agent_messages` row.
- **Arca pitfall:** the first dispatch came back `repo_check_unavailable`, and the agent told the
  owner GitHub could not be reached and nothing was saved (the fail-closed path, live). Cause:
  this Arca's egress re-signs `github.com` with `Databricks Prd SaaS Issuing CA`, which the
  system store trusts (curl works) but `httpx`'s certifi bundle does not
  (`CERTIFICATE_VERIFY_FAILED`). Run live GitHub checks here with
  `SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt`; Databricks Apps see GitHub's real cert.

## Known gaps
- Genie questions now cost a main-model call (recorded in `codaf.llm_calls`, `run_id` NULL), so
  a Genie-heavy day counts toward Gate #5's daily spend caps; the old direct call did not.
- The worker compiles `runs.intent`, which only the approval transaction writes; Gate #1 checks
  the ticket's hash, not that column (defence in depth would recompute the hash before compile).
- A dismissed proposal leaves its factory row (and its inert ticket): every repo the agent ever
  proposed appears in the Factories list.
- The compiled instructions' heading still reads `Issue #900000001: <title>` for a chat run
  (`execution/compiler.py`, left alone while #217 works in `execution/`).
- Private repos are refused as not found (the check is anonymous, and v1 workers clone public
  repos only, spec §8).
- `draft_tickets` still needs a factory id; the old "File on GitHub → Sync issues" hand-off is
  unchanged. A dismissed chat ticket row stays in `codaf.tickets` (inert: unapproved, unlisted).
