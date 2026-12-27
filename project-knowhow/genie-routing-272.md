# Genie One first, three routes, the ai_decide tie-breaker (#272)

The owner (2026-12-21, dev app): "the agent does not seem to understand any of the Genie
questions anymore". Asked "Can you go figure out what's on my calendar today?", the agent
called `list_skills`, said none of its tools connect to a calendar and offered "today's CoDAF
runs" instead. Genie One answers that question.

## Root cause
- Before #221 the chat had a Genie mode: the route sent the owner's words straight to Genie One,
  with no model in between. #221 made Genie one agent tool among many, and the Floor sends no
  mode (#242 defaults it to `plan_coding`), so the model decides.
- What it was told: the prompt (the orchestrator's, edited at import, then a literal copy in
  #257) said "Data, analytics and workspace questions: call `genie_ask`", and the tool said
  "a read-only question about the owner's data or workspace (tables, metrics, SQL)". A
  calendar, people or docs question reads as none of those, so the model refused.
- Its stale self-description came from the same prompt ("Control Plane Orchestrator", runs,
  factories and Sandboxes), the card title `CoDAF Planner` (the default title for `plan_coding`),
  and the skills tools' `not_configured` note ("the owner picks a catalog in the Skills view";
  `skills/mcp.py`, which #264 rewrites).

## Genie One live (9cefok, 2026-12-21, `GenieOneClient.ask_and_poll` as the owner, read-only)
- All 10 probes completed, through the same MCP path the app uses
  (`system.ai.genie_one_mcp`, `genie_ask` → `genie_poll_response`): calendar (today's meetings,
  times, links; 35 s), a `samples.nyctaxi` average (16 s), the `samples.tpch` tables (17 s), SQL
  warehouses (51 s), the caller's groups (10 s), who owns `samples` (13 s), Databricks Apps
  OAuth docs (20 s), jobs in the last day (**93 s**), dashboards (23 s). "Do I have unread
  emails?" completed with Genie saying it searched Gmail but could not confirm (the natural
  "can't answer" case).
- So Genie One reads calendars, mail search, people and docs, not just tables. `GENIE_MAX_POLLS`
  is now 60 (about 3 minutes with the 3 s backoff cap); the old 35 (about 100 s) nearly cut off
  the jobs answer.
- The poll response has `final_answer`, `deep_link`, `query_items`, `progress_steps` and
  `narration_instruction` (null in every probe). `tools/list` now also offers `ontology_search`,
  `ontology_get_asset_info`, `ontology_create_page` (a write: not on the read allowlist),
  `ontology_list_domains` and `ontology_submit_feedback`.

## The three routes (the owner's policy) and where each rule lives
- `developer/agent/prompt.py`: the PartyFact agent's instructions, written for the product after S9:
  runs, repos from chat, the Floor, Needs you, the Agent sheet; no factories, modes or Skills
  view. Each message is one of three kinds:
  1. **Business or general context** (anything the PartyFact tools don't cover): `genie_ask`
     straight away, no permission asked, relayed as Genie One's answer; refuse only after Genie
     One could not answer, and say it was asked.
  2. **A coding or validation request**: `dispatch_run` once, then reply with only its `confirm`
     field (`confirm_question`: "Ready to start: <intent> on <owner/name>?", built by the
     server from the proposal's own words). The owner's Start on the proposal card is the
     approval (AGENTS.md section 2); the model never approves, and a typed "yes" does not start a run.
  3. **PartyFact itself** (runs, Needs you, skills): its own read tools.
- The preamble "I'm going to gather context from Genie before I answer your question." is
  streamed by the adapter, not the model: on the turn's first `genie_ask` tool call it is a
  `TEXT_DELTA`, the first paragraph of every later progress card, and the first block of the
  final card (`genie-preamble-md`). It is not in the session or `codaf.turns`.
- `genie_note(status)` (`agentbricks/tools.py`): completed → summarize, attributed; failed,
  cancelled, `genie_error`, `unavailable` → "tell the owner you asked Genie One and why";
  still running after the polls → "still working, the card links to the thread";
  `auth_required` → sign in again. Never "I have no tool for that".
- Cards are titled `PartyFact` (`AGENT_TITLE`), Genie's card stays `Genie One`.

## ai_decide as the tie-breaker (`developer/agent/routing.py`)
- Chosen: a **server-side pre-check**, not an agent tool. `route_signals` (regexes: business
  nouns and "how many"/"who"; coding verbs; PartyFact nouns) runs on every turn for free; only
  when two or more kinds show up does the turn call `ai_decide` (2–4.5 s live). It runs
  alongside the preference and summary loads, with a "Reading your message…" progress card.
- Keep the signals narrow, since each tie costs a call (review, #272): an `owner/name` repo
  reference (a letter on both sides, so `12/21` is a date; not inside a URL path) **settles it
  as a run**, whatever else the message says ("fix the docs in acme/site"); generic verbs ("add",
  "write") are not run signals. Signals never route by themselves: with no tie the model decides
  alone.
- **Live contract (9cefok, 2026-12-21):** `choice` needs `criteria` as an **object** mapping 1 to
  255 option names to descriptions (a string or null is `AI_FUNCTION_COMPILATION_ERROR`). The
  answer is `{"choice": "genie", "confidence": 0.89, "probabilities": {...}, "type": "choice"}`.
  Live picks: "how many partners validated a connector this quarter?" → genie 0.89; "validate
  the connector in repo …" → run 0.99; "did my last validation run pass?" → partyfact 0.89.
- As pf-judge: the words are a named STRING parameter prefixed `UNTRUSTED OWNER MESSAGE:` and
  capped at 4000 characters; the SQL holds only the fixed questions. Statement wait 10 s, `CANCEL`
  on timeout, 12 s overall. A non-200, an error, an unknown route or a confidence under 0.5 is no
  decision, and the agent picks the route itself (the turn is never blocked). Logs carry type
  names only. A failed call (non-200, timeout, error) skips ai_decide for 60 s and forgets a
  discovered warehouse (it may be gone). A malformed `CODAF_JUDGE_WAREHOUSE_ID` logs and falls
  back to discovery instead of failing the boot. The questions are a SQL literal (as pf-judge;
  `ai_decide` wants a constant), so an import guard refuses non-ASCII or backslashes in them.
- The answer goes into that turn's **instructions** as one fixed sentence (`route_hint`, a route
  from the enum plus a number), never into the session.
- Warehouse: `CODAF_JUDGE_WAREHOUSE_ID` (the workers' pf-judge setting), else the first
  serverless PRO warehouse the owner can use (RUNNING first), cached; none found is retried
  after 5 minutes. It runs with the turn's token (OBO, else the secure-code session), so no app
  resource binding is needed. **Unverified live under an app OBO token** (the `sql` scope is in
  `user_api_scopes`); the probes used the SDK profile. Discovery prefers a RUNNING warehouse; a
  stopped serverless one wakes on the call.

## After the owner presses Start
- `approve_proposal` queues the run in the approval transaction and wakes the worker; the loop
  ticks at once (a wake during a tick is not lost: the event is cleared only at the loop top).
- Holds before a Sandbox: GitHub disconnected (#258, Needs you `connect_github`), Gate #3 (a chat
  ticket's paths are `["**"]`, so runs on one repo go one at a time), Gate #4 concurrency, Gate
  #5 daily spend (chat model calls count, `run_id IS NULL`), Gate #6 auth runway (the secure-code
  session TTL must be at least the 240-minute wall clock).
- **Fixed:** signed out, Gate #6 sees TTL 0 and holds every queued run without a summary, and
  the Floor showed no reason. A queued run now gets Needs you `sign_in` when signed out
  (`api/floorplan.py`). Not fixed (a Gate rule, report only): in the last 4 hours of the 24-hour
  secure-code session a queued run waits silently, and Gate holds record no reason anywhere.

## Evals
- `tests/test_main_agent_routing_272.py`: signals, the request (untrusted parameter), the answer
  parsing, discovery, never-blocking failures, and `genie_note` per outcome.
  `tests/test_agentbricks_main_agent_182.py`: the preamble order, the PartyFact title and
  instructions, and the hint only for an ambiguous message.
- `tests/evals/test_main_agent_routing_eval.py` (live, `CODAF_LIVE_EVAL=1`): 13 cases over the
  three kinds, the calendar example and three ai_decide borderline ones, each through the real
  agent, model, Genie One MCP and ai_decide on a throwaway pgserver. CI: the opt-in `live-evals`
  job (`workflow_dispatch` with `run_live_evals`; `DATABRICKS_HOST`/`DATABRICKS_TOKEN` secrets,
  optional `CODAF_JUDGE_WAREHOUSE_ID` variable). Locally:
  `CODAF_LIVE_EVAL=1 DATABRICKS_CONFIG_PROFILE=9cefok SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt uv run --no-sync pytest tests/evals -n 4 -rA`.
  Red first, on `main` at 29ca4f8 (6 cases): all 6 failed. Calendar called only `list_skills`
  and refused; the calendar, validate, runs and skills replies used retired screen names; the
  data and people answers came from Genie but with no preamble. After the fix, all 13 pass.
- With xdist, `-s` does not show a passing test's prints; `-rA` does.
- **Never print a Genie reply in an eval** (review, #272): it carries the token user's calendar,
  mail, people and resources, and this public repo's Actions logs are world-readable. The eval
  records tools, counts and booleans only. The CI job runs in the `live-evals` environment
  (give it required reviewers in the repo settings) with a 30-minute timeout.
- The skills tools' stale `not_configured` note ("the owner picks a catalog in the Skills
  view") is gone with #264: built-ins need no catalog, and the note now names the Agent sheet.
