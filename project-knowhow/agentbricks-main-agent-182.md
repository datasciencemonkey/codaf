# Embedded Agent Bricks Main Agent (#182)

Chat turns run through `codaf.agentbricks.agent.AgentBricksMainAgent`, an embedded Agent Bricks
`DurableAgentServer` with the OpenAI Agents SDK. Since #257 it is the only main agent, on every
target, Marketplace included: the orchestrator (`llm/orchestrator.py`) and `CODAF_MAIN_AGENT`
are retired (`agentbricks-only-257.md`). Lines below that mention the orchestrator are history.

## Research findings (package source read 2026-12-19, never executed from the download dir)
- **Package:** `databricks-agentbricks` **0.14.0** on PyPI (Databricks, `Requires-Python >=3.10`,
  uploaded 2026-12-18). Two import packages: `databricks_agentbricks` (the `agentbricks` CLI and
  templates) and `databricks_agentkit` (SDK + runtime). Base deps: `fastapi`, `uvicorn`,
  `sqlalchemy[asyncio]`, `psycopg[binary]`, `mlflow-skinny`, `databricks-ai-bridge[memory]`
  (pulls `pandas`, `tiktoken`), `databricks-sdk`. The docs site and web search were not reachable
  from Arca; the README in the wheel `METADATA` and `databricks_agentkit/runtime/README.md` are the
  reference.
- **`DurableAgentServer`** = `databricks_agentkit.runtime.app.DurableAgentServer`, a `FastAPI`
  subclass (`AgentApp` is a deprecated alias). `DurableAgentServer(runtime_store=None,
  auth_policy=None, allowed_origins=None)`; register `@app.invoke` (and `@app.recover`). Routes:
  `POST /api/invocations` (`{id: uuid, session_id?, input, background?, stream?}`; the id is the
  idempotency key, a different body for a used id is 409), `GET /api/invocations/{id}`,
  `GET /api/invocations/{id}/events?after=` (SSE replay). Handlers publish with
  `await context.emit({...})` and return JSON.
- **OpenAI Agents SDK template:** `databricks_agentbricks/templates/agent-openai`
  (`agentbricks init --framework openai`): `runtime/main.py` is `DurableAgentServer()` +
  `invoke`/`recover`; `runtime/adapter.py` turns `Runner.run_streamed` events into `delta` /
  `message` events; `agent/agent.py` uses `AsyncDatabricksOpenAI(use_ai_gateway=True)`, i.e.
  **`<host>/ai-gateway/mlflow/v1`** chat completions with `system.ai.*` model names.
- **Model route:** Claude through Unity Gateway's OpenAI-compatible route
  `/ai-gateway/mlflow/v1/chat/completions`, model `CODAF_ORCHESTRATOR_MODEL`
  (`system.ai.claude-opus-5-5`), bearer = the turn's OBO token (or the broker token).
- **Runtime store:** `runtime_store_from_environment()` reads `DATABRICKS_AGENTBRICKS_RUNTIME_STORE_*`
  (managed: `_LAKEBASE_BRANCH`/`_DATABASE`/`_USERNAME`; legacy: `_LAKEBASE_ENDPOINT` + `_SCHEMA` +
  `PG*`), default schema `databricks_agentkit_runtime`, else an in-memory store. To point it at an
  **existing** Lakebase connection and schema, pass
  `LakebaseDurableRuntimeStore(schema="agentbricks", lakebase=obj)` where `obj` has an
  `AsyncEngine` `engine` and `async create_schema()` (our `AgentBricksLakebase`). Schema names must
  match `^[A-Za-z_][A-Za-z0-9_]*$`. Tables: `invocations`, `invocation_events` (+ indexes).
- **Memory:** the managed Session/Memory Stores are AgentKit REST APIs (need the `agent-kit` scope,
  which apps cannot request), not a Lakebase connection we can point. We use the Agents SDK
  `SQLAlchemySession` on the same engine. Its tables are unqualified and it has no schema option:
  `engine.execution_options(schema_translate_map={None: "agentbricks"})` puts them in
  `agentbricks` (create_all honours it). The library's `memory_tools` (model-written
  `remember`/`forget`) are **not** used: invariant 7 allows distillation only from owner signals.
- **Auth:** `InvocationAuthPolicy.from_manifest` reads `agent.toml`; request-user mode takes
  `X-Forwarded-Access-Token`/`X-Forwarded-User` and refuses recovery
  (`MCP_USER_AUTH_RECOVERY_UNSUPPORTED`). We pass `InvocationAuthPolicy()` and keep the OBO token
  ourselves, in process memory only.
- **Extras to avoid:** the `[openai]` extra pulls `databricks-openai` 0.19, which needs full `mlflow`
  and `openai-agents<0.21`. We depend on `openai-agents` 0.27 directly.

## How the embed works
- **Lifespan:** a FastAPI app mounted or called as an ASGI app does not run its lifespan, so
  `AgentBricksMainAgent.start()` enters `server.router.lifespan_context(server)` itself (once,
  lazily, on the first turn or read). `aclose()` exits it and disposes the engine;
  `bootstrap_runtime` calls `aclose()`.
- **In-process HTTP:** the adapter calls the documented routes in process (`codaf.agentbricks.asgi`).
  `httpx.ASGITransport` buffers the whole response, which hides live SSE; the small ASGI client
  streams chunk by chunk.
- **Admission:** the adapter stores the turn (owner, OBO token, per-turn tool state) under a fresh
  invocation UUID before POSTing. The `@invoke` handler runs only admitted ids; anything else (a
  direct POST) returns `not_admitted` without a model call. The persisted request holds only
  `conversation_id`, `mode`, `factory_id`, `prompt`; events carry deltas and tool names; results
  carry text, outcome and token counts. Errors are mapped to safe outcomes, never exception text.
- **Recovery:** `@recover` ends a crashed turn as `interrupted` (the OBO token is gone), so tools
  never re-run.
- **Latency pitfall:** the runtime's SSE stream checks for a terminal state every 1 s. The handler
  emits a final `turn_finished` event and the adapter polls `GET` status every 20 ms instead.
- **Tracing:** the Agents SDK exports traces to OpenAI by default; every run passes
  `RunConfig(tracing_disabled=True)`.
- **Parity by construction (until #257):** the eight carried-over tools were the orchestrator's
  own `@beta_async_tool` closures, bridged into `FunctionTool`s with the same JSON schemas; since
  #257 they are native (since #394 in `developer/agent/bounded.py`), and the conversation rows, alerts, plan
  hand-off and final-card merge live in `memory/conversation.py`, `developer/agent/handoff.py`
  and `agentbricks/cards.py`
  (`agentbricks-only-257.md`). Usage goes to `codaf.llm_calls` (Gate #5 spend).
- **New tools:** `dispatch_run` writes one `codaf.intake` row (`source='main_agent'`, reused when an
  identical one is queued). It never touches runs, an approved ticket, an existing factory config
  or the worker (since #221 it takes `repo, intent` and adds one unapproved chat ticket, plus the
  repo's factory when the owner has none: `one-input-221.md`). Since
  #184 the worker skips these rows and the owner approves or dismisses them as a Proposed run in
  the Attention Queue (`agent-approvals-184.md`).
  `run_status` is read-only. `read_evidence` returns `not_available` until #181.
- **Routes:** `api/agentbricks.py` (registry) forwards `GET .../invocations/{id}` and `.../events`
  (`Last-Event-ID` or `?after=`) behind the main-app owner boundary. The server's POST is not
  exposed. `main_agent` is attached to the main app only, never to Path A.

## Live smoke (2026-12-19, 9cefok, background subagent, no token printed)
- Raw: `AsyncOpenAI(base_url=<host>/ai-gateway/mlflow/v1)` streaming `system.ai.claude-opus-5-5`
  returned 200 `text/event-stream`, and the usage chunk arrives with
  `stream_options={"include_usage": true}` (about 1.3 s).
- Full `AgentBricksMainAgent` turn (pgserver, one seeded factory): `list_factories` called once,
  DONE `ok`, one `COMPLETED` row in `agentbricks.invocations`, two `codaf.llm_calls` rows
  (about 4.4k input tokens per call, mostly the system prompt and tool schemas), 2.8 s per turn,
  and the token appears in no `agentbricks` or `codaf` table.
- `codaf.llm_calls.latency_ms` is the turn time split evenly across its model calls: the Agents
  SDK does not report per-call latency.

## Review fixes worth remembering (#182)
- **Spend:** record `result.raw_responses` after the run whether it succeeded or failed
  (`MaxTurnsExceeded`, a 429 after a paid call): Gate #5 reads chat spend from
  `codaf.llm_calls WHERE run_id IS NULL`. A usage-write failure is logged, never fails the turn.
- **Token redaction:** an upstream error can echo the bearer, and tool output is stored in
  `agentbricks.agent_messages`; every bridged tool result is redacted of the turn's tokens.
- **MCP read allowlist** (`genie/client.py`) applies to `system.ai.genie_one_mcp` only;
  `genie_cancel_response` is not a read. Any other service waits for owner approval, and since
  #184 the approval runs only on the service it was queued for (`agent-approvals-184.md`).
- **800-token cap:** `estimate_tokens` was ~4 chars/token, up to 6.7x under real cl100k (emoji;
  random base62 2.8x, hex 2.3x). It is now the UTF-8 byte count: cl100k is byte-level BPE, so
  every token covers at least one byte and the cap is a hard bound (about three full 200-char
  preferences fit).
- **Markdown images** in model text made the A2UI validator fail the whole turn; the adapter
  escapes `![` so the turn survives and no image renders.

## Testing
- `tests/agentbricks_support.py::FakeGateway` is an `httpx2.MockTransport` that streams OpenAI
  chat-completion chunks (tool call or text, plus a usage chunk), so the real
  `OpenAIChatCompletionsModel` client runs with no live call. `openai` 3.x uses `httpx2`.
- Every test drops the `agentbricks` schema first; `db_conn` drops only `codaf`.
- Chat CUJs: the Floor's agent panel and first session run the real agent on a `FakeGateway`
  (`_main_agent_slot` in `tests/test_e2e_floor_cuj.py`); the `CODAF_MAIN_AGENT` CI step is gone
  (#257).

## Packaging
- `openai-agents` 0.28.0 was in the proxy's JSON API but not its `/simple` index on 2026-12-19
  (uploaded the day before), so `uv lock` failed for `>=0.28`; pinned `>=0.27,<0.28`.
- Lock with `UV_DEFAULT_INDEX=https://pypi-proxy.cloud.databricks.com/simple uv lock`, then
  `python3.11 scripts/rewrite_lockfiles.py` (the Arca `python3` is 3.6, which rejects
  `from __future__ import annotations`), then check that `grep -c cloud.databricks.com uv.lock` prints 0.
