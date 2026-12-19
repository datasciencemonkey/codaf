# PartyFact v1 Secure-Code Sign-In (#138)

"Sign in with secure code" (PartyFact spec §6.2) lives in `backend/codaf/auth/secure_code.py`, the
only file under `backend/codaf` allowed to name the public client and the full-workspace scope (the
audit enforces this). Routes are in `api/auth.py`; the header control is
`frontend/src/auth/SecureCodeSignIn.tsx`.

## Wiring
- `register_components(registry)` registers `build_secure_code_broker` for the `broker` slot. The
  factory builds `DatabricksCredentialBroker` directly (public client, `enable_offline_oauth=True`,
  `credential_key="secure_code_user"`, token endpoint `<host>/oidc/v1/token`) and never reads
  `settings.oauth_client_id` / `settings.enable_offline_oauth`. So every broker consumer (worker
  loop, Genie, orchestrator, terminal bearer source) now sees the secure-code session. They all
  prefer the request OBO token first, so in-browser behaviour is unchanged.
- The sign-in service is found from the broker: `sign_in_for(request.app.state.broker)` reads a
  `WeakKeyDictionary` that `SecureCodeSignIn.__init__` fills. That keeps `runtime.py` untouched
  (`attach_to` only sets `app.state.broker`). A `broker_override` (tests) has no service, so the
  routes answer 503 `unavailable`.
- `secure_code_credential_provider(broker)` returns the `SECURE_CODE` `BrokerCredentialProvider`
  (or None for a foreign broker). Signed out, `access_token()` raises `CredentialUnavailableError`.
- No migration: `codaf.credentials` already holds one row per key. Versions 141–149 stay unused.

## Broker seams added (`auth/broker.py`)
- `credential_key=` (default `"databricks_oauth"`, unchanged for old callers) keeps the session in
  its own row; every load/save/delete uses it.
- `adopt_session(bundle)` saves a fresh sign-in **before** setting the in-memory copy, and clears
  `_paused_due_to_error`. Without it, a broker paused by an expired session stays `PAUSED_AUTH`
  after a new sign-in until restart.

## IdP flow facts the code relies on
- Discovery: `device_authorization_endpoint` from `/oidc/.well-known/oauth-authorization-server`.
  Missing means "not enabled" even when `grant_types_supported` lists the device grant. The old
  `discover_oidc_capabilities` helper **guesses** `/oidc/v1/device/code` in that case, so do not use
  it for this flow.
- Discovered device/token endpoints must share the workspace origin (scheme + host + port), or the
  start is refused. `verification_uri` falls back to `<host>/device/verification` when off-origin.
- One token request: `grant_type=device_code`, `client_id`, `device_code`, `confirmation_code`.
  `invalid_request` + "Invalid confirmation code" uses one of 3 tries; + "Invalid device code" ends
  the flow. `authorization_pending` does not use a try. A reply without `refresh_token` is refused
  (no offline access, so nothing can be kept).
- Session cap: `session_expires_at = signed_in_at + 24 h`; after it the broker reports
  `PAUSED_AUTH` and the API reports `sign_in_again`. Sign out = `forget_session()`, which deletes
  only the `secure_code_user` row.
- One pending flow per process (single owner); a new start replaces it. The device code never
  leaves the process; the browser gets only an opaque `flow_id`.

## API shapes (`/api/auth/secure-code…`)
- `GET` → `{state: signed_out|signed_in|sign_in_again, renews_until, scopes}`.
- `POST /start` → `{state: "code_shown", flow_id, user_code, verification_uri, expires_in, tries_left}`.
- `POST /confirm {flow_id, confirmation_code}` (extra fields rejected, code `[A-Za-z0-9-\s]{1,64}`).
- `POST /sign-out`.
- With no secure-code broker (a `broker_override`), `GET` answers **200**
  `{state: "unavailable"}` and the POSTs answer 503. A 503 on the status call logs a
  "Failed to load resource" console error on every page load, which fails every real-Chrome CUJ
  that asserts a clean console.
- Errors are `JSONResponse({"error": {code, message, tries_left, restart}})`, not `HTTPException`:
  `register_error_handlers` would `json.dumps` a dict detail into a string. Messages are fixed copy,
  never IdP text.

## Hardening from review
- `broker._refresh_with_idp` no longer puts `resp.text` in its `RuntimeError` (status + plain OAuth
  code only). With offline OAuth now always on, that message reaches every broker consumer.
- IdP `error` values are logged only if they match `[a-z_]{1,40}`, else `other`, which stops log
  injection. `flow_id` must match `[A-Za-z0-9_-]{8,64}` before `secrets.compare_digest`, which
  raises `TypeError` on non-ASCII text. `expires_in` is parsed inside the try and clamped to
  60–1800 s.
- A store failure after a successful token reply is `store_error` (503, restart). Only the
  exception type is logged, because its text can quote the payload.

## Frontend pitfalls
- **Always read the response body**, even on errors. An unread `fetch` reply kept the request
  open in headless Chrome, so `page.goto(..., wait_until="networkidle")` timed out in every
  terminal CUJ.
- A reply that arrives after the panel was closed is dropped, using a generation counter bumped on
  close. The confirmation input is focused once the code shows. Only https (or loopback http)
  verification URLs become links. A 422 shows the code-format hint, not "Couldn't reach CoDAF".
- `styles.test.ts` fails on any `codaf-*` class missing from `styles.css`. It now also reads
  component sheets, but **name them `*.styles.css`**: `vite.config` `css.include` is
  `/styles\.css/`, and vitest serves every other stylesheet (even with `?raw`) as empty.
- Many App tests stub `fetch` with `json({})` for unknown URLs. The control validates the status
  shape and hides itself on anything else, so those tests are unaffected.
- `App.notifications.test.tsx` asserts a hidden tab makes no requests; the 60 s status re-check
  skips hidden tabs and refreshes on `visibilitychange`.
- At 390 px the top bar overflows with the full label. Phones show "Sign in" / "Signed in" and keep
  the full accessible name in `aria-label`; the panel is `position: fixed` full width.

## Real-Chrome CUJ
- `tests/test_e2e_secure_code_cuj_138.py` runs the real `bootstrap_runtime` (provider loaded) and
  `DualListenerServer` against `tests/secure_code_idp.py` served on loopback
  (`workspace_host=http://127.0.0.1:<port>`, so the same-origin check passes). Install Playwright
  first (see `playwright-cuj-testing.md`), build `frontend/dist`, then
  `CODAF_CUJ_SCREENSHOT_DIR=.factory/code-a-f/cuj-screenshots/138 uv run --no-sync pytest tests/test_e2e_secure_code_cuj_138.py`.
- "Sign in again" is shown by saving an already-expired bundle into the row from the server loop
  (`asyncio.run_coroutine_threadsafe(rt.cred_store.save(...), loop)`).

## Known follow-ups (not in #138)
- **Night Owl is incompatible** with the secure-code broker. Its device client writes the old
  `databricks_oauth` row, which no broker reads now, and its `forget()` would delete the
  secure-code row. Terminal is off in v1, and retiring `extras/codaf_night_owl/` belongs to issue 1.
- The legacy `/api/auth/device-code/*` routes still write the old row, and `/api/auth/status`
  still reports `offline_oauth_enabled` from settings. Both are inert in v1 and need cleanup.
- `broker.get_model_serving_token` rotates the single-use refresh token with `scope=model-serving`.
  On this broker that could narrow or kill the full-scope session. Only `execution/in_app.py` calls
  it, and in-app is off in v1. Guard it before enabling in-app.
- `_paused_due_to_error` is in memory only. After a restart, a dead refresh token reads as signed
  in until the next token request fails.

## Tests that had to change
- `tests/test_interfaces_components_137.py`: "providers register nothing" became "the secure-code
  provider owns the broker slot".
- `tests/test_runtime_components_137.py` and `tests/test_e2e_terminal_night_owl_cuj.py`: a test
  that needs a different broker swaps in a fresh `runtime.COMPONENTS` and patches
  `codaf.auth.secure_code.register_components` to a no-op. Otherwise the real provider's
  registration raises `ComponentConflictError` (one owner per slot). Do **not** replace the whole
  module in `sys.modules`: `codaf.api.auth` imports names from it, so the server fails to start
  when that import runs first.
