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
