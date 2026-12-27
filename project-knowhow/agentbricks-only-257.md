# Agent Bricks is the only main agent (#257)

Owner decision: the embedded Agent Bricks main agent (`codaf.agentbricks`) is the one main
agent, Marketplace included. S9 (#249) removes the Factories form and the Attention Queue, the
orchestrator's only ways to a run (it has no `dispatch_run`), so this had to land first.

## PR A: the default flip
- `CODAF_MAIN_AGENT` defaults to `agentbricks` in `config.py` (`load_settings` and the
  `Settings` field) and in the DAB `main_agent` variable; the `marketplace` target pins it and
  the `dev` override is gone (it equalled the default). `app.yaml` stays silent: a Marketplace
  listing boots from it alone, so the code default is what a listing runs.
- `scripts/audit_marketplace_build.py` now pins `agentbricks` (variable default, marketplace
  target, and `app.yaml` when it sets the env var) and, in both forms (working tree and
  `--git-ref`), refuses a `pyproject.toml` that does not list `databricks-agentbricks` and
  `openai-agents` as unconditional `[project].dependencies` (a dev group, an extra or an
  environment marker would leave them out of a runtime install). The default main agent imports
  both when the slot is built at boot.
- **The Marketplace-synced tree could not build the project** (review, #257): `pyproject.toml`
  had `readme = "AGENTS.md"`, which the `marketplace` target excludes, and hatchling refuses a
  missing readme (`uv build` → `OSError: Readme file does not exist: AGENTS.md`). The dev target
  syncs `AGENTS.md`, so dev deploys never showed it. The readme is now `README.md` (synced), and
  the audit refuses a readme the target excludes. How the Apps runtime installs a
  `pyproject.toml` app (`uv sync`, which builds the project) is not verified here.
- Recipe that proves the Marketplace tree carries the agent's packages, offline of the app: copy
  `stage_marketplace_files(root, dab)` to a temp dir, `uv build --wheel --offline` there, make a
  fresh venv from `uv export --frozen --no-dev --no-hashes --no-emit-project` (proxy index via
  `uv pip install`), then `PYTHONPATH=backend python -c "import codaf.agentbricks.agent"` from the
  staged dir (the app runs from `backend/`, as `app.yaml` says; the wheel lacks `shared/`, so
  importing from the installed wheel fails on the A2UI catalog). pytest is absent there, as it
  should be.
- **The flip moves every CUJ that boots `bootstrap_runtime`.** With no `CODAF_MAIN_AGENT` in
  their `load_settings` dict they now get an `AgentBricksMainAgent` pointed at the CUJ's
  loopback "workspace" (the secure-code IdP), so a CUJ that mocks only the orchestrator's model
  (`orchestrator_transport`) sends its chat turn to nowhere and times out (the agent panel, the
  first run, the v1 loop and the secure-code sign-in CUJs). They pin
  `CODAF_MAIN_AGENT=orchestrator` until the orchestrator retires; a CUJ that registers its own
  `main_agent` component (S9's first session) is unaffected, because an overridden slot never
  reads the setting. The fast suite did not notice the flip at all: only the chrome job does.
- `CODAF_MAIN_AGENT=orchestrator` on the process env does not reach those CUJs: they build
  settings from a literal dict, not `os.environ`.

## PR B: the orchestrator is retired
- **Where its pieces went.** `llm/orchestrator.py` is deleted. The agent's seven carried-over
  tools are native `FunctionTool`s (since #394 `render_surface` in `agentbricks/bounded.py`, the
  others in `developer/agent/bounded.py`; names, descriptions and JSON
  schemas byte-identical to the old `@beta_async_tool` ones: dump `t.params_json_schema` against
  the old `to_dict()["input_schema"]` before changing either). The cards are in
  `agentbricks/cards.py`, the prompt is a literal, since #394 in `developer/agent/prompt.py` (it used to be the
  orchestrator's prompt with three spans swapped at import), `append_turn_pair` is in
  `memory/conversation.py`, and ticket drafting is `llm/ticket_drafter.TicketDrafter` (the same
  Anthropic-route structured-output call). `ComponentContext.orchestrator` became
  `ticket_drafter`; `bootstrap_runtime(orchestrator_transport=)` became `anthropic_transport=`
  (the drafter's). `anthropic` stays a dependency (drafter, `PreferenceDistiller`).
- **`CODAF_MAIN_AGENT` is gone** from config, the DAB (variable and env) and the audit. The slot
  always builds the agent. A leftover `CODAF_MAIN_AGENT` env is ignored, not refused.
- **Path A never gets the agent**, so `/path-a/ask` calls Genie One directly with the broker
  token (`genie_answer_text` turns the payload into the CLI's `answer`), and
  `/path-a/tickets/draft` and `/api/tickets/draft` use `app.state.ticket_drafter`.
- **The plan hand-off has no Sync button** (the Floor has no issue sync; the contract PR drops
  `sync_factory_issues` from the catalog). Its intro says to ask in chat and approve in Needs
  you. Pitfall: an `<placeholder>` in the intro looks like raw HTML to the A2UI Markdown
  validator, and `final_surface` then silently drops the whole hand-off. Keep angle brackets out
  of server-built Markdown.
- **Refusal and truncation (ported).** The SDK drops `finish_reason`, so
  `GatewayChatCompletionsModel.finish_reason` keeps each call's (reset per call); `"length"` ends
  the turn `truncated` (text kept under a Response Truncated alert, turn recorded).
  **Pitfall (review):** `/api/a2ui/turn` recorded every outcome but `ok` as a turn error, and a
  turn with an error reads back on the Floor with `surface: null`, so the truncated answer
  vanished behind "Couldn't finish that reply". `truncated` is an answered outcome
  (`_ANSWERED_OUTCOMES`) and `refused` has its own `_OUTCOME_ERRORS` line; a new agent outcome
  needs a decision in both places, tested through `/api/conversation`. Live on 9cefok
  (2026-12-21): `/ai-gateway/mlflow/v1` streams `finish_reason: "length"` at `max_tokens=16` and
  `"stop"` otherwise. A refusal is the SDK's `ModelRefusalError` (chat completions
  `delta.refusal`, or a `content_filter` finish); it ends `refused` (Request Declined), or with
  `CODAF_REFUSAL_FALLBACK_MODEL` set reruns on that model after `_rewind_session` pops the
  attempt's items back to the session tail it started from (never past it; it compares by value,
  so a tail identical to the new ask stops it early and leaves the ask twice, harmless). The
  rerun happens only when the refused attempt asked for no tool: a rerun would run tools again
  (a second MCP write approval, a second paid draft). The tail is read only when a fallback is
  set; a failed read or rewind just skips the fallback, and usage is recorded in a `finally`.
  How the gateway reports a Claude refusal on this route is not verified live.
- **Gone with it:** the turn route's orchestrator branch, the never-enabled auto-distill hook
  (`PreferenceDistiller` has no caller now), the orchestrator-only tests (stop-reason mapping,
  #100's double persistence, which came from its live-sink branch), the live-evals CI job and
  its eval suite (so there is no live eval harness for the main agent now), and the shim + CI
  step. The agent panel CUJ runs the real agent on a
  content-routed `FakeGateway` through `_main_agent_slot`. The no-main-agent direct Genie branch
  of `/api/a2ui/turn` stays (tests use it; production always has the agent).
- **Live (2026-12-21, 9cefok, local pgserver, no deploy, no token printed):** `bootstrap_runtime`
  with `app.yaml`'s env (`CODAF_BUILD_VARIANT=marketplace`) plus dev mode, no component
  overrides, booted in 2.5 s with `AgentBricksMainAgent` (`system.ai.claude-opus-5-5`). Through
  `POST /api/a2ui/turn` and its SSE stream: "Which factories do I have, and can you reach
  Databricks Sandboxes?" (6.6 s, two model calls, a real `pf-` Sandbox list) and "validate
  datasciencemonkey/partyfact-live-test: add a farewell(name) function with a test" (5.6 s) →
  one queued `main_agent` intake row, ticket 900000001, no run. Path A `codaf ask` → Genie One
  answered ($12.35 over 21,932 trips) in 22.8 s. Two `COMPLETED` invocations, four
  `codaf.llm_calls` rows; the token was in no stream, answer or table. The recipe is
  `bootstrap_runtime(..., broker_override=<a broker returning the SDK token>)` +
  `DualListenerServer` + `httpx` with `X-Forwarded-User`, `X-Forwarded-Access-Token`, `Origin`
  and `issue_csrf_token(...)`; run it with `SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt`
  for the GitHub check (`one-input-221.md`).
