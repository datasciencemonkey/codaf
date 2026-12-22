# PartyFact as a Unity Catalog MCP service for Genie One (spike #337)

The question: can PartyFact, a Databricks App, serve MCP and be registered in Unity Catalog as an
MCP service with an **app source**, so the owner adds it in Genie One and talks to their factory?
Live on `9cefok` (workspace `7474645105283837`), 2026-12-22, with
`scripts/spikes/app_mcp_spike.py` and the throwaway app in `scripts/spikes/app_mcp_spike_app/`.

| # | Question | Verdict |
|---|---|---|
| 1 | An App serving `/mcp` with a read-only `whoami` | **Works** (direct, as the owner) |
| 2 | Register it as a UC MCP service with an app source | **Doesn't work on 9cefok**: the flag is off |
| 3 | Call it through `/ai-gateway/mcp-services/<svc>` as Genie One does | **Not reached** (no service could exist) |
| 4 | What PartyFact's trust boundary needs | Read from the code, below |
| 5 | Genie One steps for the owner | Below; they need the flag first |

## Runs (every resource deleted, checked gone)
| App | Result |
|---|---|
| `pf-spike-mcp-508c18` | Deploy failed: `command "uvicorn" not found` (see pitfalls). |
| `pf-spike-mcp-9d1317`, `-6ad690`, `-8d76a6` | App up, direct MCP works, all three registrations refused. |
| `pf-spike-mcp-01cc42`, `-f10edd` | The same, with the reviewed script (created-only cleanup, token guard); `whoami` returns the JWKS-verified `sub`. |

Each run tried three services in the owner's own work schema in `serverless_9cefok_catalog`
(not PartyFact's): `pf-spike-mcp-<short>-appkit`, `-cli` and `-rest`. None was created. The
finally step deleted the app and its `/Workspace/Users/<owner>/pf-spike-mcp-<short>` source
folder and checked that each was gone.

## 1. App-hosted MCP (works)
- Stateless streamable HTTP with JSON replies (no SSE, no session id) is enough. Calling
  `https://<app>/mcp` directly with the owner's U2M bearer gave: `initialize` 200 (protocol
  `2025-06-18`), `notifications/initialized` 202, `tools/list` 200 with `whoami`, and `tools/call
  whoami` returned the owner's userName.
- **Headers the Apps proxy forwards** on a direct bearer call: `x-forwarded-access-token`,
  `x-forwarded-user` (`<user id>@<workspace id>`, PartyFact's proxy id), `x-forwarded-email`,
  `x-forwarded-preferred-username`, `x-forwarded-host`, `x-forwarded-proto`, `x-forwarded-for`,
  `x-real-ip`, `x-request-id`, `x-databricks-org-id` (= workspace id), plus `x-databricks-*` edge
  metadata, `x-envoy-*` and `traceparent`/`tracestate`. **Not forwarded:** `Authorization` (the
  proxy strips the caller's bearer). Nothing here is an `Origin`, a cookie, `sec-fetch-*` or a
  CSRF header, because the client sent none; for what passes through when a client does, see the
  browser-like probe below.
- **The forwarded token is the proxy's, not the caller's.** It is a fresh JWT with the same `iss`
  (`<host>/oidc`), `aud` (`["<workspace id>"]`), `sub` (the userName) and `client_id`
  (`databricks-cli`) as the caller's token. Its `scope` is cut down to the app's
  `effective_user_api_scopes` (`iam.access-control:read iam.current-user:read sql`, where the
  caller's token had `all-apis offline_access`). The workspace JWKS verifies it (RS256), so it
  passes PartyFact's `CachedJwksVerifier` checks: `iss`, `aud` and `sub` equal to the owner. The
  results file records both sides (`caller_token_claims` and each observation's
  `forwarded_token`), never a token.
- **`x-forwarded-preferred-username` is the display name** (the owner's full name), not the user
  name. Take the user name from the verified token's `sub` (what PartyFact does) or
  `x-forwarded-email`.
- **The proxy passes browser-style headers through, and doesn't police `Origin` on a bearer
  call.** A direct bearer call that also sent `Cookie: pf_probe=1`, `Origin:
  https://pf-probe.invalid`, `Referer`, `Sec-Fetch-Site: cross-site` and `X-CoDAF-CSRF: probe` got
  200. The app saw `Origin`, `Referer` and `Sec-Fetch-Site` with the values sent, the cookie
  `pf_probe` (the app records cookie names only) and an `x-codaf-csrf` header (name only). So the
  app must enforce `Origin` itself, as PartyFact already does. Whether the proxy forwards its own
  session cookie on a real browser request was not tested.

## 2. Registration with an app source (flag off on 9cefok)
The register call is `POST /api/2.1/unity-catalog/mcp-services?mcp_service_id=<svc>&parent=schemas/<cat>.<schema>`
with body `{"config": {"source_app": {"name": "<app>", "mcp_path": "/mcp"}}}`. AppKit 0.117.0's
`mcp register` sends exactly this through `databricks api post` (read from its source).

| Path | Result on 9cefok |
|---|---|
| `appkit mcp register <fqn> --app <app> --profile 9cefok` (AppKit 0.117.0) | exit 1: `Error: MCP services backed by a Databricks App are not enabled`. AppKit's friendlier "flag databricks.unitycatalog.aigov.enableMcpAppSource is off" message did not fire: its regex doesn't match this wording. |
| REST through the SDK's API client (`w.api_client.do("POST", …)`) | `InvalidParameterValue: MCP services backed by a Databricks App are not enabled` |
| CLI v1.32.0 `ai-gateway create-mcp-service … --json '{"config":{"source_app":…}}'` | `Warning: unknown field: source_app`, then `config requires a source: config.source_connection, config.internal, or config.source_app`. The CLI drops the field before sending. |
| SDK 0.178 typed `w.ai_gateway.create_mcp_service` | Can't express it: `McpServiceConfig` has only `source_connection`, so only a raw call can send `source_app`. |

**Recipe where the flag is on** (unverified here): deploy the app, then
`npx @databricks/appkit mcp register <cat>.<schema>.<svc> --app <app> --profile <p>` (needs
`CAN_MANAGE` on the app, and schema ownership or `CREATE_SERVICE` + `USE_SCHEMA`, plus
`USE_CATALOG`), or the REST call above. The service URL is
`<host>/ai-gateway/mcp-services/<cat>.<schema>.<svc>`.

**The flag.** AppKit's docs name `databricks.unitycatalog.aigov.enableMcpAppSource` as the
workspace flag app sources need, and the server's refusal above is what a workspace without it
gets. It is not a workspace preview the owner can switch on: `GET /api/2.1/settings-metadata`
(390 settings on 9cefok) lists none for app-backed MCP services. Turning it on for 9cefok is a
request to Databricks.

## 3. The Gateway call (not reached)
No service could be created, so nothing went through `/ai-gateway/mcp-services/<svc>`, and which
token and headers the Gateway sends the app is still open. From AppKit 0.117.0's docs (not
verified live):
- The app runs tools as the caller from the forwarded identity headers, which the Apps proxy sets
  from whatever token the Gateway presents. The first thing to check live is that token's claims
  (`sub`, `aud`, `client_id`, `scope`) against the direct path above.
- Until a user signs in once at `<host>/mcp-service-login?name=<cat.schema.svc>&o=<workspace id>`,
  every Gateway call returns HTTP 401, JSON-RPC `-32006` ("You're not signed in to the MCP
  service"). It is a browser sign-in; an agent can't do it.
- Callers need `CAN_USE` on the app and `EXECUTE` on the service, plus `USE CATALOG` and
  `USE SCHEMA` on its parents. `CAN_USE` also lets them call `/mcp` directly, around the Gateway.

To finish this step once a workspace has the flag: run the spike with `--wait-for-signin 900`;
it prints the sign-in link and retries while the owner signs in. It then records the Gateway's
replies and the headers that reached the app.

## 4. What PartyFact's trust boundary would need (read only; no code changed)
`TrustBoundaryMiddleware` (`backend/codaf/auth/middleware.py`) on a Gateway `POST /mcp`:

| Check | Today | Would a Gateway call pass? | Needed |
|---|---|---|---|
| Duplicate / comma-stuffed identity headers | 400 | Yes | Keep. |
| JWKS on `x-forwarded-access-token` (sig, `iss = <host>/oidc`, `aud = <workspace id>`) | 403 on fail | Expected yes, since the Apps proxy mints it (direct path verified) | Keep. Verify the Gateway path's claims live before relying on it. |
| `x-forwarded-user` = bound owner, JWT `sub` = owner userName | 403 | Yes, if the Gateway's token is the owner's | Keep. Only the owner can ever call. |
| `Origin` in `allowed_origins` on every POST | 403 | **No.** The Gateway is server to server and sends no `Origin`. | For `/mcp` only: accept a missing `Origin`, and refuse any `Origin` that is present but not the app's own. |
| HMAC `X-CoDAF-CSRF` on every POST | 403 | **No.** The Gateway can't know it. | For `/mcp` only: replace it with checks a cross-site browser request can't pass: `Content-Type: application/json` exactly (a cross-site JSON POST needs a CORS preflight, which PartyFact never answers), any `Sec-Fetch-Site` other than `same-origin` refused, and the `Origin` rule above. The proxy passes all of these headers through (probe above), so the app sees what the client sent. |
| 1 MB body cap and body hash | as is | Yes | Keep. |

Beyond the middleware:
- **A new principal, not `owner_browser`.** An MCP call is chosen by a model (Genie One) that reads
  untrusted context, so it must not count as the owner's own click. Invariant 7 lets only
  `owner_browser` signals feed the preference store, and approvals are owner clicks. Give `/mcp`
  its own principal (for example `owner_mcp`): read-only tools first (runs, status, attention
  items). Any write is a proposal that lands as an Attention card for the owner to approve in
  PartyFact, through the existing approvals path.
- **Route audit.** `tests/test_app_and_route_audit.py` proves every route goes through the real
  middleware; `/mcp` and its exemptions must be in it.
- **Direct calls skip Gateway governance** (rate limits, service policies) until "blocking direct
  calls" ships (AppKit docs). For a single-owner app only the owner passes the owner check, so
  that gap is governance, not access. PartyFact can't yet tell a Gateway call from a direct one;
  don't build on guesses such as token lifetime or `client_id`.
- **`/mcp` must not refresh `obo_token_cache`.** Today every owner request puts its
  `x-forwarded-access-token` there (middleware lines 206-208), and the terminal and OBO callers
  reuse it for up to 3300 s. A Gateway-path token may be shorter-lived or narrower, so an `/mcp`
  call must not replace the browser's token.
- Path A (`loopback_cli`) is unaffected.

## 5. Adding it in Genie One (for the owner; needs the flag and a registered service)
1. Sign in to the service once, in a browser:
   `https://fevm-serverless-9cefok.cloud.databricks.com/mcp-service-login?name=<cat>.<schema>.<svc>&o=7474645105283837`.
2. Open Genie One. Click the **+** at the bottom left of the search bar, then **Connectors**.
3. Click **Browse connectors** at the bottom of the list and pick the service
   (`<cat>.<schema>.<svc>`). Click **Sign in** if it asks, then **Use connector**.
4. In the chat, ask for the tool by name ("use whoami"): connector tools don't always run on
   their own.

To disconnect: **Connectors** → **Browse connectors** → the service → the arrow next to
**Connected** → **Revoke credentials** (Genie One docs, `genie-one/external-sources`).

## Options (owner decisions)
- **Get the flag turned on for 9cefok**, then rerun this spike with `--wait-for-signin 900`.
- **Test on a workspace that already has it**: this breaks the 9cefok-only rule, so it needs the
  owner's OK.
- **Not recommended: a connection-backed service** (a UC HTTP connection to the app's `/mcp` with
  OAuth M2M as a service principal, then an MCP service on top; not tried). The app would see that
  service principal for every caller, so PartyFact's owner check rejects it by design.

## Pitfalls found live
- **`requirements.txt` hides the runtime's uvicorn.** With one present, the deploy failed with
  `command "uvicorn" not found`; pin `fastapi` and `uvicorn` in it.
- **Isaac sessions export `DATABRICKS_WORKSPACE_ID`** for a different workspace. The SDK takes
  it before the profile's `workspace_id`, which is why `w.get_workspace_id()` "is not the `?o=`
  id on 9cefok" (AGENTS.md §6, `omni-sandbox-spike.md`): with the variable unset it returns
  `7474645105283837`. A wrong id gives a wrong `o=` in the sign-in link, and the typed
  `ai_gateway` methods send it as `X-Databricks-Workspace-Id`. The spike pops it.
- **Running the AppKit CLI without the real HOME:** `/usr/local/bin/databricks` is a dbexec
  wrapper that fails under a temp HOME. The real binary is
  `~/.cache/dbexec/databricks/latest/databricks`. The spike gives the child a temp HOME, a
  host-only profile, that binary first on `PATH`, and the owner's OAuth access token as
  `DATABRICKS_TOKEN` (shown as `auth_type: pat`; nothing is written), in its own process group
  so a timeout kills the `databricks` grandchild too. Install AppKit with
  `npm install --ignore-scripts @databricks/appkit@0.117.0` in a directory only you can write
  (default `~/.cache/pf-spike-mcp/appkit-run`; the spike checks the whole tree).
