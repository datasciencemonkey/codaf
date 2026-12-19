# Auth, Middleware & ASGI Security Know-How

Verified lessons captured while building and testing CoDAF Issue #1 (FastAPI `0.166.0`, Uvicorn `0.56.0`, Starlette `1.10.0`).

## FastAPI `>= 0.166.0` Route Auditing (`_IncludedRouter`)
- In FastAPI `0.166.0`, `app.include_router(router)` inserts a `fastapi.routing._IncludedRouter` wrapper into `app.routes` rather than flattening `APIRoute` objects directly.
- Any route-audit walker MUST recurse through `getattr(route, "original_router", None)` (combining `include_context.prefix`) **and** `getattr(route, "routes", None)` (for `Mount` sub-apps), otherwise it silently skips every `include_router()` route!

## Starlette Middleware Execution Order
- `app.add_middleware(...)` wraps **outside-in** (last added runs first).
- CoDAF's mandatory layering in `backend/codaf/app.py`:
  1. `PeerPolicyMiddleware` (added last → runs 1st, rejecting container-local peers before headers/body are touched)
  2. `TrustBoundaryMiddleware` (runs 2nd: validates `X-Forwarded-User`, JWKS hook, `Origin`, HMAC `X-CoDAF-CSRF`, hashes raw body with 1 MB `413` cap, injects strict CSP)
  3. `DefaultDenyWebAuthnMiddleware` (added first → runs 3rd: consumes `raw_body_sha256` & `owner_user` from `scope["state"]` and enforces default-deny WebAuthn on every mutating HTTP/WS route not in `WEBAUTHN_EXEMPT_ROUTES`).

## Dual-Listener Uvicorn (`backend/codaf/server.py`)
- Always pass `proxy_headers=False` to BOTH `uvicorn.Config` instances; uvicorn defaults to `proxy_headers=True`, which lets a container-local client at `127.0.0.1` forge `X-Forwarded-For` and rewrite `scope["client"]`.
- Rejecting only `127.0.0.1`/`::1` is bypassable via `127.0.0.2` (tested with `httpx.AsyncHTTPTransport(local_address="127.0.0.2")`) or a non-loopback container interface IP; always check `addr.is_loopback`, `addr.is_link_local`, `addr.is_unspecified`, AND `psutil.net_if_addrs()` after unwrapping IPv4-mapped IPv6 (`addr.ipv4_mapped`).
- Pre-bind the Path A Unix socket in a `0700` parent dir under `umask 077` (`0600`) and pass `sockets=[unix_sock]` to `Server.serve(...)` so uvicorn does not `chmod 0666`.
- Override `uvicorn.Server.capture_signals` as a no-op `@contextmanager` on both servers and install one shared `SIGINT`/`SIGTERM` handler on the asyncio loop.

## WebAuthn Step-Up Subtle Edge Cases
- Synced passkeys (iCloud Keychain / Google Password Manager) report `sign_count == 0` on every assertion. Treat `stored == 0 and new == 0` as "counter unsupported" (allowed), while rejecting any regression or stagnation once `stored > 0` (e.g., `5 -> 5` rejected).
- Browser WebSockets cannot send custom HTTP headers; mint a single-use WS ticket via WebAuthn-verified `POST /api/auth/webauthn/ws-ticket` bound to `(owner_user, session_id)` and consume it once on WS upgrade.
- Always refuse `CODAF_DEV_MODE=true` when `DATABRICKS_APP_NAME` or `DATABRICKS_APP_PORT` are present, and refuse `InMemoryWebAuthnStore` in production (otherwise restarts reopen TOFU registration).

## DB-Serialized `DatabricksCredentialBroker`
- Single-use rotating device-code refresh tokens MUST be serialized across redeploy overlaps via `SELECT ... FOR UPDATE` inside a Postgres transaction on `codaf.credentials` (`backend/codaf/auth/broker.py`).
- Bind `key_id` into AES-GCM AAD (`f"{key_name}:{key_id}"`) so `CODAF_CRED_KEY` can be rotated without decrypting/rewriting all rows during downtime, and hard-reject any key containing `github` / `gh_` from Lakebase storage.
- Never discard a freshly rotated single-use refresh token on a transient DB write failure: retain it in memory first and retry persistence; on IdP `invalid_grant`, back off and re-read `codaf.credentials` before entering `PAUSED_AUTH`.
- Night Owl and the `codaf.auth_plugins` seam were removed in #160 (secure-code sign-in replaces it); the audit still bans the name everywhere Marketplace ships.

## Cycle 4 Defense-in-Depth, Staged Marketplace Audit & Hostile Artifacts (`#39`, `#42`, `#43`, `#45`, `#62`)
- **Outermost Header/Request-ID Layering:** Mount `SecurityHeadersAndRequestIdMiddleware` OUTSIDE `PeerPolicyMiddleware` so even 403 local-peer denials carry `X-Request-ID`, `X-Content-Type-Options: nosniff`, `Referrer-Policy`, `Permissions-Policy`, `COOP`, `CORP`, `HSTS` (prod), and `Cache-Control: no-store` on `/api/*`.
- **Hostile Run-Folder Artifacts (`O_NOFOLLOW`):** Agent-writable `events.jsonl` and `input_request.json` MUST be opened with `os.O_RDONLY | os.O_NOFOLLOW` + `stat.S_ISREG(fstat)` + strict byte caps (`64 KiB` / `2 MiB`) + JSON re-serialization so symlinked `/proc/<pid>/environ` reads and SSE frame injections are impossible.
- **Stage the Actual Marketplace Sync Tree:** Grepping `backend/codaf/` alone missed internal proxy URLs inside `AGENTS.md` that were not excluded in `databricks.yml`. Always stage the resolved `targets.marketplace.sync.exclude` file list in `scripts/audit_marketplace_build.py` and keep `marketplace` as `default: true`.

## Cycle 5A Security Hardening (`#35`, `#36`, `#37`, `#38`, `#41`)
- **Fail-Closed Apps Proxy & JWKS (`#36`):** `CachedJwksVerifier` validates RS256/ES256 JWT signatures, `exp`, `iss`, `aud` (and, since #189, returns the claims so the middleware checks `sub` against the bound owner; see `owner-binding-189.md`) with TTL cache + unknown-`kid` refresh, and `load_settings()` fails closed when `DATABRICKS_APP_*` is present without `CODAF_JWKS_URL`. Reject duplicate or comma-stuffed `X-Forwarded-User` / `X-Forwarded-Access-Token` headers with HTTP `400`, keep `psutil` in runtime `[project.dependencies]`, and fail `PeerPolicyMiddleware` startup if `local_ips` is empty under `reject_local`.
- **Real WebAuthn Attestation & Opaque GitHub Flow (`#38`):** `POST /api/auth/webauthn/register` uses `ConfigDict(extra="forbid")` to reject raw PEM public keys and verifies a full `navigator.credentials.create()` ceremony (`clientDataJSON` + CBOR `attestationObject` `rpIdHash`, `UP | UV | AT`, COSE ES256 P-256 `(x, y)`), with mandatory single-use `CODAF_WEBAUTHN_SETUP_CODE` (5-attempt lockout) in prod. `GitHubTokenVault` keeps `device_code` strictly server-side behind an opaque `flow_id` and refuses session swap while authenticated.
- **Same-UID Secret Isolation & Marketplace Default-Off (`#37`):** Route EVERY child spawn (`PtySessionManager`, `OmnigentHostSupervisor`, `ephemeral_cli_env`) through `codaf.security.child_env.build_child_env()`, passing short-lived Databricks CLI tokens via a `0600` temp `.databrickscfg` file inside a `0700` dir instead of `DATABRICKS_TOKEN` in `/proc/<pid>/environ`. Default `enable_terminal`, `enable_in_app`, and `enable_omnigent_host` to `False` in Marketplace and fail closed (`503`) if `prctl(PR_SET_DUMPABLE, 0)` fails or `UID == 0`.
- **Lakebase HKDF Keyring, TLS & Row HMACs (`#41`):** Derive separate 32-byte AEAD and row-HMAC keys via HKDF-SHA256 (`derive_keyring("v2:...,v1:...")`), enforce `sslmode=verify-full` on remote prod Postgres hosts (`enforce_tls_conninfo`), never embed literal `postgresql://user:pass@host` strings in unit tests (use `psycopg.conninfo.make_conninfo(...)` so pre-commit secret-scan stays clean), and verify `codaf.webauthn_credentials` & `codaf.mcp_write_approvals` rows with `row_hmac`.
- **Scoped Consented OAuth (`#35`):** Marketplace defaults to `INTERACTIVE_OBO_ONLY`; offline OAuth requires explicit `CODAF_ENABLE_OFFLINE_OAUTH=true` + custom `CODAF_OAUTH_CLIENT_ID` and allows only `{"model-serving", "genie", "files", "offline_access"}`. `scripts/audit_marketplace_build.py` hard-fails if `all-apis` or `databricks-cli` appears in `backend/codaf/`.

