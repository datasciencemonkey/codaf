---
description: Night Owl knob (#122) - neutral core bearer-mode seam vs extras/ plugin, device-code facts (custom clients, 24h session cap, ai-gateway scope), how each terminal consumer re-fetches tokens, the rotation lead that outlives every cache, plugin loading on a dev deploy, and the sim/CUJ recipes
---

# Browser Terminal: Night Owl mode knob (#122)

## Shape (who owns what)
- **Core (`backend/codaf/`) never names the plugin.** `codaf.terminal.auth_modes.TerminalAuthModes`
  owns which source the one `TerminalBearerSource` seam serves: `obo`, plus any
  `TerminalAuthMode` a plugin registers. Plugins call `activate(mode_id, source, scopes=)` /
  `revert_to_obo()`. The owner's choice lives in `codaf.terminal_auth_mode` (migration V5,
  row-HMAC domain `codaf.terminal_auth_mode` over `(owner_user, mode_id)`). A bad HMAC, a
  different key ring, or a mode id no installed plugin provides restores to OBO.
- **Routes are core and neutral:** `POST /api/terminal/auth-mode {mode}` and
  `POST /api/terminal/auth-mode/forget {mode}`. Being mutating POSTs outside
  `WEBAUTHN_EXEMPT_ROUTES`, ON, OFF and Forget all need WebAuthn step-up with no extra code.
  `obo` reverts immediately even if the plugin's `turn_off` throws. Plugin refusals raise
  `TerminalAuthModeError` -> calm 409. No plugin -> 404 and `auth.knob = null`.
- **Plugin (`extras/codaf_night_owl/`)**: `plugin.NightOwlAuthPlugin.start(ctx)` registers
  `mode.NightOwlMode`; `rotator.ProactiveRotator` replaced the old PAT rotator (no PAT minting
  anywhere now). `ctx` is `codaf.auth.plugin_context.AuthPluginContext` (settings, host, db,
  cred store, broker, device-code client, terminal modes).
- **SPA stays neutral too:** `AuthModeKnob.tsx` renders whatever `auth.knob.options` the server
  sends; labels, badge and hints are server strings. The audit fails on `night[\s_-]?owl` in
  `backend/codaf/**` and in non-test `frontend/src/**` (dist ships to Marketplace). Test files may
  name it. Watch docstrings: `api/auth.py` said "zero Night Owl code" and had to be reworded.

## Security review findings that changed the design
- **OFF must mean OBO only.** #121's `obo_bearer_source(cache, broker)` falls back to the broker
  when the OBO token ages out (~55 min). Once Night Owl stored a device-code row, that fallback
  kept serving rotating tokens after OFF. With a plugin mode registered, runtime swaps OBO to
  `obo_bearer_source(cache, None)` (`TerminalAuthModes.use_obo_source`). The no-plugin
  (Marketplace) shape keeps the #121 fallback. Test with the *real* OBO source, not a stub.
- **ON/Forget always need a passkey.** In opt-in passkey mode with nothing enrolled the
  middleware lets mutations through (`webauthn_verified=False`), so the knob routes check
  `scope["state"]["webauthn_verified"]` themselves outside dev mode. OFF is exempt (it only
  reduces risk). Events: `terminal_auth_mode_select|forget[_refused]`.
- **OFF must be durable:** `revert_to_obo` retries the row write and raises (409) if it still
  fails, otherwise the next boot would resume Night Owl without a step-up.
- **An uncommitted rotation is authoritative.** psycopg errors are not `OSError`; a failed or
  cancelled write after the IdP rotated left Postgres with the consumed token -> `invalid_grant`.
  The broker keeps `_unpersisted` and commits it under the row lock before any reuse.
- **Legacy `/api/auth/device-code/start|poll` (core, #15)** returned `device_code` and let the
  client pick the token endpoint. They now use a server-held opaque `flow_id` like GitHub's flow.
- Verification links: https to the workspace host or a Databricks domain, no userinfo; http only
  for loopback mocks. The SPA also refuses to link URLs with userinfo.
- The audit also scans every staged non-`.md` Marketplace file for the plugin name.
- Deferred (documented, not fixed): Forget deletes the row but does not RFC 7009-revoke at the IdP
  (the token is single-use and capped at 24 h); the mode row's HMAC binds `(owner, mode)` only,
  so a principal with write access to `codaf.*` (app SP only, per S8) could replay an old row.

## Device-code facts that bound "indefinitely" (docs.databricks.com, 2026-12)
- **24 h hard session cap.** "Refresh tokens work for at most 24 hours after you complete the
  device code flow. Your OAuth application's token access policy can shorten this limit but can't
  extend it." Device-code refresh tokens are always single-use (30 s resend grace). So Night Owl
  runs unattended until the IdP ends the session (<= 24 h), then goes `PAUSED_AUTH` and the bar
  asks for one re-login. The broker's `session_expires_at = now + 86400` matches this.
- **Custom OAuth apps:** "Device code authorization supports only a limited set of Databricks
  OAuth applications and doesn't support custom OAuth applications. To use device code
  authorization with another OAuth application, contact Databricks support." CoDAF forbids the
  public `databricks-cli` client (audit), so the owner's custom app needs device code enabled.
- **`ai-gateway` is a real scope:** listed under Databricks Apps "Supported scopes"
  (`/api/workspace/api/scopes#ai-gateway`) and in the live 9cefok `scopes_supported` (see
  `databricks-platform.md`). It must also be in the custom app integration's scope list, or the
  device-code start fails with `invalid_scope`. Night Owl requests exactly
  `model-serving ai-gateway unity-catalog genie files offline_access` (#131 added
  `unity-catalog`; `scopes.enforce_scopes` rejects anything else and requires `offline_access`);
  refreshes send no `scope`, so they keep that set.
- Not verifiable from an Arca without a real login: whether 9cefok's custom client has device
  code enabled and `ai-gateway` consented. The first real ON shows it.

## Consumers and why tokens never go stale inside a cache
| Consumer | Re-fetch rule (verified in source/docs) |
| --- | --- |
| `databricks` CLI / Go SDK, Python SDK | metadata-service lease `expires_on = now + min(600, remaining - 30)`; cached token source refreshes before expiry |
| `ug auth-token` | re-runs `DATABRICKS_BEARER_COMMAND` on **every** fetch (`ucode/databricks.py` "the command is re-run on every fetch") |
| Claude Code `apiKeyHelper` | re-runs after `CLAUDE_CODE_API_KEY_HELPER_TTL_MS` (default 5 min), on 401/403, and before a request when its cached JWT expired (>= 2.1.246) |
| Codex `[model_providers.*.auth]` | re-runs after `refresh_interval_ms` (CoDAF writes 900000 = 15 min; default 300000) and on the 401 retry path (`codex-rs/login/src/auth/external_bearer.rs`, `refresh_after_unauthorized`) |

`REFRESH_LEAD_SECONDS = 1200` (also used by `resume()` at boot): the rotator rotates when < 20 min of access-token life remain, so
any token a consumer is handed outlives its longest cache (Codex 15 min). Never serves a token in
its last 60 s. Nothing extra had to be wired into the agent configs.

## Pitfalls found while building
- **A declined re-login from PAUSED must stay PAUSED** (still selected, still serving nothing).
  The first cut flipped to "off" while the seam was still the empty Night Owl source; the CUJ
  caught it. `_end_flow` now returns to the state the flow started from.
- `turn_on` clears the error before the device-code start returns, so a page loading in that
  window sees `paused_auth` without an error line. CUJ waits on the error *text*, not presence.
- `invalid_grant` now drops the broker's in-memory bundle so the dead session's access token is
  never re-served; the re-read honours the caller's `min_valid_seconds`.
- Status polling: 3 s while a plugin mode is `enabling`, 60 s while `active` (freshness line),
  none otherwise, so a no-plugin build adds zero requests.
- `DATABRICKS_BEARER_COMMAND` and the metadata URL carry no token; the sim asserts no fake token
  appears in the PTY env.

## Dev deploy: loading the plugin without pip
Entry points need an installed distribution, which the Apps runtime doesn't have for `extras/`.
`CODAF_AUTH_PLUGIN_PATHS=extras/codaf_night_owl` (dev builds only) makes core read that
project's own `[project.entry-points."codaf.auth_plugins"]` table and import it from the synced
tree, so the plugin's `pyproject.toml` stays the single registration. DAB vars (defaults keep
today's deploy unchanged): `build_variant=marketplace`, `auth_plugin_paths=none`,
`enable_offline_oauth=false`, `oauth_client_id=unconfigured`. The audit pins the marketplace
target to `build_variant: "marketplace"` and `auth_plugin_paths: "none"`. Note `build_variant=dev`
also defaults `CODAF_ENABLE_IN_APP` to true.

## Proof recipes (fake tokens only)
- `tests/night_owl_idp.py`: mock IdP (discovery, device authorization, token endpoint with
  single-use rotating refresh tokens, `slow_down`/deny/revoke switches) plus a mock workspace
  whose `/api/*` rejects unknown or expired bearers with 401. Usable as `httpx.MockTransport` or
  a real loopback server (`serve_http`).
- Unit: `tests/test_night_owl_mode.py` drives the real broker + real device-code client + real
  Postgres with a manual clock (`ManualTime.advance`) so rotations need no wall time.
- Real Chrome: `tests/test_e2e_terminal_night_owl_cuj.py` (needs `playwright` in the venv:
  `UV_DEFAULT_INDEX=... uv pip install playwright==1.65.3`, not a dev dependency). Screenshots
  `122-<off|enabling|active|paused|error>-<desktop|iphone>-<light|dark>.png`.
- Rotation-survival sim (outside the repo, temp HOME, `env -i`): install CLI 1.31.0 with
  `install_databricks_cli(home_dir=$SIM/home, ...)`, boot `bootstrap_runtime` with the plugin path
  and a 90 s-TTL mock IdP, approve ON, then with nobody at the app run each round after a
  rotation: real `databricks current-user me`, `ug auth-token --host`, the written Claude
  `apiKeyHelper`, the Codex auth command, plus one long-running Python SDK `WorkspaceClient`
  looping for 160 s. All returned the newest rotated token every round; the SDK made 17 calls
  across ~2 token lifetimes with 0 errors; after an IdP revoke the CLI and ug exit 1 and nothing
  reaches the workspace.
