# Remove passkeys (WebAuthn) and the legacy offline-OAuth path (#193, build-plan issue 2)

Owner decision 2026-12-18 (PartyFact spec §12): no passkeys. `TrustBoundaryMiddleware`
(closed until claimed, then owner + JWKS `sub` + `Origin` + HMAC CSRF) is the whole request
boundary. Secure-code sign-in (`v1-secure-code-138.md`) is the only offline session, so the
older custom-app device-code path went too.

## What went
- Backend: `auth/webauthn.py` (`WebAuthnService`, `DefaultDenyWebAuthnMiddleware`,
  `WEBAUTHN_EXEMPT_ROUTES`, the WS tickets), `auth/cbor.py`, `api/webauthn.py`,
  `db/webauthn_store.py`, the `WebAuthnCredential` / `WebAuthnCredentialStore` /
  `InMemoryWebAuthnStore` protocols, the `webauthn_store=` parameter of `create_main_app` and
  `DualListenerServer`, `BootstrappedRuntime.webauthn_store`, the settings `require_webauthn`,
  `allow_in_memory_webauthn`, `webauthn_setup_code` (`CODAF_REQUIRE_WEBAUTHN`,
  `CODAF_ALLOW_IN_MEMORY_WEBAUTHN`, `CODAF_WEBAUTHN_SETUP_CODE`), and the `/api/me` fields
  `require_webauthn`, `webauthn_active`, `ws_ticket_required`, `passkey_count`.
- Legacy offline OAuth: `auth/databricks_oidc.py` (`DatabricksDeviceCodeClient`,
  `build_ephemeral_cli_env`, `ephemeral_cli_env`, `validate_oauth_client_and_scopes`, the
  `discover_oidc_capabilities` helper that guessed `/oidc/v1/device/code`),
  `POST /api/auth/device-code/{start,poll}`, `GET /api/auth/oidc/capabilities` (no caller; it used
  the guessing helper), `offline_oauth_enabled` in `/api/auth/status`, the settings
  `enable_offline_oauth`, `oauth_client_id`, `oauth_scopes` (`CODAF_ENABLE_OFFLINE_OAUTH`,
  `CODAF_OAUTH_CLIENT_ID`, `CODAF_OAUTH_SCOPES`), `BootstrappedRuntime.oidc_client`.
- Config: the `require_passkey`, `webauthn_setup_code_secret_key`, `enable_offline_oauth` and
  `oauth_client_id` DAB variables with their env lines, the `codaf-webauthn-setup-code` secret
  resource, `CODAF_WEBAUTHN_SETUP_CODE` in `app.yaml`, and `require_passkey` in the audit's
  `OFF_ON_EVERY_TARGET`. No audit rule guarded the offline-OAuth knobs alone.
- Frontend: `StepUpSheet`, `auth/webauthn.ts`, the Settings "Passkey Protection" card, every
  "(Touch ID)" suffix (`showTouchIdBadge`, `touchIdSuffix`, `actionSuffix`), the terminal WS
  ticket (`wsTicketRequired`), the "Start Device-Code Login" button and `offlineOAuthEnabled`, the
  secure-code client's `stepUp` hook, and the `.codaf-stepup-*` CSS. `mutatingHeaders()` takes no
  arguments now: JSON content type plus `X-CoDAF-CSRF`.
- Tests for all of it (rule 10). The GitHub device-flow test that lived in the WebAuthn file moved
  to `tests/test_github_vault_and_parser.py`.

## What deliberately stayed
- **The row-HMAC keyring** (`auth/cred_store.py` `derive_keyring`, `compute/verify_row_hmac_ring`)
  and `backfill_row_hmacs`: MCP write approvals (HMAC v2, #184) still use them. The rotation and
  backfill test moved from WebAuthn credentials onto `codaf.mcp_write_approvals`
  (`test_security_cycle5a_lakebase_hardening.py`).
- **`codaf.webauthn_credentials`**: no destructive migration. `SCHEMA_SQL` still creates it (fresh
  installs get an empty table) and the grant check still lists it; the backfill no longer signs
  its rows, since nothing reads them. Same pattern as `codaf.terminal_auth_mode` (#160).
- `DatabricksCredentialBroker(enable_offline_oauth=…)`: `auth/secure_code.py` passes `True`. The
  default `broker` slot factory (only reached when the secure-code provider is not registered,
  i.e. tests) is now OBO only (`client_id=""`, `enable_offline_oauth=False`), which is what the
  old knob produced at its default.

## The route audit (`tests/test_app_and_route_audit.py`)
- Sentinel trick: append a pure-ASGI middleware to `app.user_middleware` before the first request.
  Appended last means innermost, so every request still crosses `SecurityHeaders` → `PeerPolicy` →
  `TrustBoundary`, and a `{"reached": true}` reply means "got through" without running any route
  handler (no DB, no network, no side effects).
- The open lists are pinned in the test (`OPEN_CLAIM_PAGE`, `OPEN_CLAIM_API`) and asserted equal
  to the middleware's sets, so widening them fails (review finding: reading them from the code under
  test would let a new "open" route pass).
- Read routes on a claimed install: the owner reaches the sentinel; no / other user and no / forged
  / other-`sub` token answer 403 (`/api/me` carries the CSRF token).
- Mutating routes: the valid owner request reaches the sentinel; ten refusals each answer 403 (no
  or another `X-Forwarded-User`, no / forged / other-`sub` token, no or foreign `Origin`, no CSRF,
  CSRF for another user, CSRF from another secret). WebSocket upgrades: the same minus the CSRF
  cases (close 4403), driven through the ASGI stack with a hand-built `websocket` scope.
- `POST /api/install/claim` is the one mutating route without an owner: it needs a verified token, `Origin` and the
  claim-scoped CSRF token, and an owner CSRF token is refused.
- Closed until claimed: an unclaimed install (real `InstallOwnerBinding.boot` on pgserver) answers
  403 on every route but health and the claim screen, even to the verified creator. That loop moved
  here from `test_install_owner_189.py`, which keeps the SPA/claim-screen/Path A checks.
- Mutation-checked: making `verify_csrf_token` always pass, allowing a foreign Origin, or
  accepting any `sub` each fail the audit.

## Security notes for later
- The terminal WS upgrade lost its single-use, 60 s ticket (minted by a step-up POST). It is now
  owner + JWKS + Origin, the same as every deploy already ran (`require_passkey` was `"false"` on
  every target, so the ticket was off). The terminal is off by default on every target. If a
  CSRF-equivalent is wanted on the upgrade, mint a short single-use ticket from a CSRF-guarded POST
  rather than putting the long-lived CSRF token in the WS URL (proxies log URLs).
- An owner who had enrolled a passkey on an older build is no longer prompted; their row stays in
  `codaf.webauthn_credentials`, unread.

## Measured on the Arca (`-n 4`)
| Run | Before (main 24939f8) | After |
| --- | --- | --- |
| default `pytest -q` | 1217 passed, 58.7 s | 1192 passed, 47.2 s |
| `-m chrome` | 5 passed, 54.8 s | 5 passed, 51.9 s |
| `-m terminal` | 106 passed, 27.5 s | 106 passed, 28.2 s |
| `npm test -- --run` | 463 passed (59 files), 13.3 s | 449 passed (57 files), 12.7 s |

Default 1217 → 1192: WebAuthn, CBOR, opt-in passkey, legacy device-code, scope-validator and
`ephemeral_cli_env` tests deleted; the route audit's two WebAuthn tests became two boundary tests plus the pinned-open-lists test;
the closed-until-claimed loop moved files (same count).

## Not done here (follow-ups)
- The old custom-app path wrote `codaf.credentials` row `databricks_oauth`; nothing reads it now
  (secure code uses `secure_code_user`). It is encrypted and its refresh token died within 24 h.
  Deleting it on boot would be a data change, so it is left.
- Delete the `webauthn_setup_code` secret from the deploy's secret scope by hand after this ships.
