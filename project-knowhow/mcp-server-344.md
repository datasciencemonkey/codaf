# PartyFact as an MCP server at `/mcp` (#344)

The owner checks and steers the factory from a coding agent (Claude Code), Agent Bricks or the
AI Playground. Built on spike #337 ([`app-as-mcp-spike.md`](app-as-mcp-spike.md)). Unity Catalog
registration for Genie One waits for the workspace flag (recipe below).

Code: `backend/codaf/api/mcp.py` (route, tools, limits, audit); the `/mcp` rules in
`backend/codaf/auth/middleware.py` (`mcp_refusal`, `MCP_PATH`); tests in
`tests/test_mcp_server_344.py`, with the boundary pinned in `tests/test_app_and_route_audit.py`.

## What it serves
**Transport.** Stateless streamable HTTP with JSON replies, as the spike proved: `POST /mcp`
carries one JSON-RPC message. The id must be a string or an integer, and `NaN`/`Infinity` are a
parse error, because a reply could not carry them. Configure the URL **without a trailing
slash**: `/mcp/` gets the browser rules and a 403. There are no batches (400, `-32600`), no SSE and no
`Mcp-Session-Id`. A notification answers 202. `GET /mcp` answers 405, so a client opens no stream
(the official Python SDK and Claude Code both handle this).

**Protocol versions.** The server accepts `2025-11-25`, `2025-06-18` and `2025-03-26`. An unknown
version asked for in `initialize` gets the newest; an unknown `MCP-Protocol-Version` header gets
400.

**Contract.** The route is `include_in_schema=False`, like the claim page: it is not in
`shared/openapi.json`, because the frontend never calls it and it is not a frontend/backend
contract.

**Tools.**

| Tool | Does |
|---|---|
| `list_runs(repo?, state?)` | The Floor's runs (unfinished, newest 50 stopped, newest 20 shipped), newest first |
| `get_run(run_id)` | One run: state and stage, the Done / You / Matters summaries of each update, links (PR, Omni, Sandbox), chat, guardrail counts, its pending Needs-you items |
| `floor_stats(utc_offset_minutes?)` | The status chart (`FloorStatsView`, the same numbers as `GET /api/floor/stats`) |
| `list_needs_you()` | Pending decisions (proposals, blocked commands, questions, tool writes, flags) and the runs in Needs you |
| `start_run(repo, intent)` | The chat agent's own `dispatch_run`: one **pending proposal**, the same "Start this run?" card in Needs you. It never approves, queues or starts a run. |
| `message_worker(run_id, text)` | `run_chat.post_worker_message`, the #314 route's body: the owner's run only, its own session only, recorded in `codaf.worker_messages` |

**Refusals.** Any other tool name gets JSON-RPC `-32602`, with a message saying approvals,
Allow/Deny, Close, Archive, Delete and settings happen only in PartyFact. Arguments are pydantic
models with `extra="forbid"`, so an unknown argument such as `approve: true` is a tool error, not
ignored.

**Results.** Each result is plain JSON in both `structuredContent` and one text item. **Every
free-text value** comes as `{"untrusted": "<text>"}`, not only what agents and repositories wrote
(intents, titles, summaries, Done/You/Matters, replies, blocked commands, questions, the main
agent's tool names) but the app's own reasons too. A bundle-check reason in `push_held_reason`
quotes the repo's file names verbatim, so a worker can plant a sentence there (security review).
Only enums, ids, numbers, times, repo slugs and the app's own links are bare. The server
`instructions` tell the model to treat wrapped values as data.

## The trust boundary for `/mcp`
- **Kept.** The bound owner (`X-Forwarded-User`) and JWKS on `x-forwarded-access-token` with
  `sub` = owner. The 1 MB body cap and body hash. The install stays closed until it is claimed.
- **New principal.** `owner_mcp` applies to every method on `/mcp`. It never feeds the
  preference store, which takes only `owner_browser`.
- **No OBO refresh.** A `/mcp` request never refreshes `obo_token_cache`, so a Gateway-path token
  (which may be shorter-lived or narrower) never replaces the browser's.
- **CSRF replaced, on `POST /mcp` only** (`mcp_refusal`). The request is refused (403) when:
  - it carries a foreign `Origin`, including `null` (a missing one is allowed);
  - its `Content-Type` is anything but `application/json`, optionally `; charset=utf-8`;
  - its `Sec-Fetch-Site` is anything but `none` or `same-origin`, when present;
  - it carries any `Cookie`.

  A cross-site page can't pass these: a JSON body needs a CORS preflight, which PartyFact never
  answers, and a browser always sends its cookies and `Sec-Fetch-Site`. Other methods on `/mcp`
  keep the browser rules.
- **Rate limits.** Limits are in-process sliding windows on `app.state.mcp_limits`. Every POST is
  limited to 120 a minute (then HTTP 429 with `Retry-After`, JSON-RPC `-32000`). `start_run` and
  `message_worker` together are limited to 10 a minute (then a tool error `rate_limited` with
  `retry_after_seconds`). `dispatch_run` still caps pending proposals at 50.
- **Audit.** Each message produces one `mcp_call` event on the `codaf.audit` logger
  (`emit_security_audit`). It records the actor, request id, `principal: owner_mcp`, JSON-RPC
  method, tool and outcome (`ok`, `error`, `refused`, `invalid`, `rate_limited`), plus `run_id`,
  `approval_id` or `message_id`.
- **Audit of refusals.** Every refusal on `/mcp` in the middleware is an `mcp_refused` event with
  the HTTP method, status and reason.
- **Never in the audit.** A token, or the text sent.

## Adding PartyFact in Claude Code (OAuth, nothing stored)
Claude Code's `headersHelper` runs a command at every connect and reconnect. The command prints
the headers as JSON on stdout and is killed after 10 s. On a 401 or 403 from a tool call, Claude
Code runs it again and retries once (code.claude.com/docs/en/mcp, "Use dynamic headers"). So a
fresh U2M token comes from the Databricks CLI each time, and no token is written to any config.

1. `databricks auth login --host https://<workspace-host> --profile <p>`, once (OAuth U2M).
2. Save this helper as `~/.claude/bin/partyfact-headers.sh` and make it executable (`chmod 700`):
   ```sh
   #!/bin/sh
   tok=$(databricks auth token -p "${PF_PROFILE:-<p>}" | jq -r .access_token) || exit 1
   printf '{"Authorization":"Bearer %s"}\n' "$tok"
   ```
3. Register it at user scope. A project `.mcp.json` would need the folder's trust dialog first,
   and Claude Code strips credential-like env vars from it.
   ```bash
   claude mcp add-json --scope user partyfact \
     '{"type":"http","url":"https://<app-url>/mcp","headersHelper":"$HOME/.claude/bin/partyfact-headers.sh"}'
   ```
   `claude mcp add` has no flag for `headersHelper`; a static `--header "Authorization: …"` would
   store a token, so don't use it.
4. In Claude Code, `/mcp` lists `partyfact` and its six tools. Try "list my PartyFact runs", then
   "propose a run on owner/name to …"; the proposal waits in PartyFact's Needs you.

Only the app's owner gets through: anyone else gets 403 from PartyFact, even with `CAN_USE` on
the app.

**Verify the no-Cookie rule on the deployed path.** The MCP Python SDK, databricks-mcp and
`mcp_smoke.py` all keep a cookie jar. If any hop behind the Apps proxy sets a cookie, the next
call gets 403 "Cookies are not accepted on /mcp". The local check had no proxy, so it couldn't
show this. The rule is defence in depth (a foreign `Origin` already stops browsers), so drop it
if the deployed run shows a proxy cookie.

**Not verified live.** The databricks-mcp source says the Apps proxy answers a bad or expired
token with a **302 to its login page**, not a 401. If so, Claude Code's retry on 401 may not fire
when the one-hour token expires mid-session; reconnect from `/mcp`. Check this in the live run.

## Adding PartyFact in Agent Bricks and the AI Playground
PartyFact admits **only the owner's own identity**, so a caller works only when it calls as the
owner. Callers need `CAN_USE` on the app, and an OAuth token (a PAT is refused for
`*.databricksapps.com`). Sources: Databricks docs "Host custom MCP servers using Databricks Apps"
and "Use MCP tools in custom agents".

- **Code-authored agent, run as the owner** (a notebook, or a local run on the owner's profile):
  ```python
  from databricks.sdk import WorkspaceClient
  from databricks_mcp import DatabricksMCPClient

  client = DatabricksMCPClient(
      server_url="https://<app-url>/mcp", workspace_client=WorkspaceClient(profile="<p>")
  )
  tools = client.list_tools()
  ```
  For agent frameworks, the same URL works with `databricks_openai.agents.McpServer` and
  `databricks_langchain.DatabricksMCPServer` / `DatabricksMultiServerMCPClient`.
- **Deployed agent.** A deployed agent calls as its own service principal by default (an Agent
  Bricks agent app, or Model Serving without OBO). PartyFact refuses that by design: the SP is not
  the owner. To make it work, the agent must call as the end user: on-behalf-of (Apps user
  authorization with `get_user_workspace_client()`, or Model Serving
  `ModelServingUserCredentials`), and the end user must be the owner. OBO from an agent into a
  separate MCP app was not tested end to end.
- **Supervisor Agent (marked legacy in the docs).** Go to *Agents → Create Agent → Supervisor
  Agent → Tools and sub-agents*, then pick a *Custom MCP server* hosted on Databricks Apps. It
  needs `CAN_USE` on the app for end users, and it works only for the owner.
- **AI Playground.** Go to *Tools → + Add tool → MCP*. The Playground lists only apps whose name
  starts with `mcp-`, so PartyFact appears there only when its app is named that way. Renaming
  the app is out of scope for #344.

## Unity Catalog registration (later: needs `enableMcpAppSource`)
The flag is off on 9cefok. Turning it on is a request to Databricks (spike §2). Once a workspace
has it:

1. **Register.** Either
   `npx @databricks/appkit mcp register <cat>.<schema>.<svc> --app <app> --profile <p>`, or the
   REST call:
   `POST /api/2.1/unity-catalog/mcp-services?mcp_service_id=<svc>&parent=schemas/<cat>.<schema>`
   with `{"config": {"source_app": {"name": "<app>", "mcp_path": "/mcp"}}}`. CLI v1.32 drops
   `source_app`, and the SDK's typed call can't express it. Either way, you need:
   - `CAN_MANAGE` on the app;
   - schema ownership, or `CREATE_SERVICE` + `USE_SCHEMA`;
   - `USE_CATALOG`.
2. **Sign in once in a browser** at
   `<host>/mcp-service-login?name=<cat.schema.svc>&o=<workspace id>`. Until then the Gateway
   answers 401 with `-32006`.
3. **Verify the Gateway call before relying on it.** Re-run `scripts/spikes/app_mcp_spike.py
   --wait-for-signin 900`. Check two things:
   - the token the Gateway forwards passes JWKS with `sub` = owner;
   - the Gateway sends no `Origin` and no cookie. A cookie would trip `mcp_refusal`, so change
     that rule only after seeing the headers.
4. **Add it in Genie One:** *+ → Connectors → Browse connectors →* the service *→ Use
   connector* (spike §5). The service URL is `<host>/ai-gateway/mcp-services/<cat>.<schema>.<svc>`.

## Live checks
- **Local (done 2026-12-23).** The real `bootstrap_runtime` and `DualListenerServer` ran on
  `pgserver` in dev mode, the CUJ harness's boot.
  - `scripts/mcp_smoke.py --local` passed every step: initialize, initialized 202, six tools,
    `list_runs`, foreign Origin 403, `approve_proposal` refused, `start_run` → `proposal:1`, found
    in `list_needs_you`.
  - The official MCP Python SDK client (`mcp` 2.3.0, `streamable_http_client` + `ClientSession`)
    negotiated `2025-11-25`, listed the six tools and called `list_runs` and `get_run`.
  - `GET /api/approvals` showed `proposal:1` pending as `run_proposal`, and `codaf.runs` was
    unchanged.
- **Deployed (the Director, after a deploy).**
  `uv run --no-sync python scripts/mcp_smoke.py --app <app-name> --repo <owner/name>`, or
  `--list-only` for reads and refusals only. It uses `--profile 9cefok` by default, takes OAuth
  only (a PAT profile is refused), never follows a redirect and redacts JWT-shaped text. It leaves
  one pending proposal; dismiss it in Needs you. Then add the app in Claude Code as above and ask
  for the runs.

## Pitfalls
- **The in-process GitHub check fails on this Arca.** `lookup_public_repo` fails here with
  `CERTIFICATE_VERIFY_FAILED`: TLS interception, and certifi lacks the local CA. So a local
  `start_run` answers `repo_check_unavailable` and records nothing. Local harnesses set
  `app.state.repo_lookup`; the deployed app reaches GitHub itself.
- **`mcp` 2.x names.** The Python SDK uses snake_case attributes (`protocol_version`,
  `server_info`, `structured_content`, `is_error`) and `streamable_http_client` on `httpx2`, not
  1.x's `streamablehttp_client`.
- **Fake tokens in tests.** The pre-commit secret scan blocks a JWT literal, even a fake one.
  Build JWT-shaped strings at runtime.

## Follow-ups (not built)
- **Provenance** (security review). An MCP-sent message is recorded and posted exactly as the
  owner's own (`sent_by` = owner, "Message from the owner: ..."), and an MCP proposal looks like
  a chat proposal. Only the `mcp_call` audit line tells them apart. So a client model that read
  injected text in one run could message another run's worker as the owner. The issue asked for
  the #314 path, so this is accepted for now. Next: record the principal on
  `codaf.worker_messages` and `codaf.intake`, label it in the bubble and on the card (contract
  lane), and mark MCP-sent text to the worker. Changing the posted text needs care: the
  transcript matcher compares it.
- **Shared budgets.** The rate windows and the 50-pending-proposal cap are shared with the chat
  agent, so a runaway client can fill Needs you in about 5 minutes. An MCP-only pending cap needs
  the provenance above.
- **Refusal audit volume.** Each refused `/mcp` request logs one `mcp_refused` line, and
  refusals are not rate-limited. Anyone with `CAN_USE` can add lines, as every request already
  adds an `http_request` line; throttle it if it gets noisy.
- `message_worker` takes no idempotency key, so a client that retries after a timeout may send a
  message twice. The HTTP route has `Idempotency-Key`.
