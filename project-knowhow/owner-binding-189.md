# Runtime Owner Binding (#189, build-plan issue 3)

A Marketplace or Labs install cannot pass variables, so `CODAF_OWNER_USER` may be unset. The
app's creator then claims the install at first visit (PartyFact spec §4). Code:
`backend/codaf/auth/install_owner.py` (binding, Apps API lookup), `auth/middleware.py`
(enforcement), `api/install.py` (claim API + page routes), `claim_page/` (the static screen).

## Identity facts (observed 2026-12-19 on 9cefok, read-only `GET /api/2.0/apps/<name>`)
- `creator` is the workspace **userName** (an email), the same value as `updater` and
  `active_deployment.creator`. Not a SCIM id.
- `X-Forwarded-User` from the Apps proxy is `<scim_id>@<ws_id>` (`config.py`); the JWT `sub` on
  `X-Forwarded-Access-Token` is the userName. So the creator can only be matched through the
  **verified JWT `sub`**; the proxy id is just the value to bind.
- The app URL ends `-<ws_id>.<cloud>.databricksapps.com`; `Settings.workspace_id` comes from
  `DATABRICKS_WORKSPACE_ID` or that suffix, and a proxy id from another workspace is refused.
- A creator that looks like a service principal application id (a UUID) can never sign in, so
  the install is reported unclaimable with that reason.
- **Unverified live:** whether the app service principal may `GET` its own app. If it gets 403
  the claim screen says so and tells the admin to grant it Can Use (or set `CODAF_OWNER_USER`).

## How the binding works
- `codaf.install_owner` (migration **131**, block 131–139): `id SMALLINT PRIMARY KEY CHECK
  (id = 1)`, `proxy_user`, `user_name` (both `CHECK (x <> '' AND x = lower(btrim(x)))`),
  `creator` (raw, as the API spelt it), `claimed_at`. Claim =
  `INSERT … ON CONFLICT (id) DO NOTHING RETURNING`: only a returned row is a win. The race test
  boots 12 bindings on 12 connections and `gather`s their claims: exactly one `claimed`.
- Claim rules (`InstallOwnerBinding.claimant`): a header alone never claims; the normalised,
  ASCII-only verified `sub` must equal the normalised creator. Behind the Apps proxy (workspace
  id known) the header must be a proxy id (`^\d+@\d+$`) from this workspace: a username-form
  header is refused even with the creator's token, so a token holder inside the container cannot
  pin a made-up id and lock the creator out. With no workspace id (local, tests) the header may
  instead be the same userName. Non-ASCII is refused because Python and Postgres lowercase it
  differently (the table CHECK would raise).
- Audit: `install_claimed` (actor = userName, proxy id in details) and `install_claim_refused`
  go to the `codaf.audit` logger; a lookup failure logs its (token-free) reason.
- Precedence: `CODAF_OWNER_USER` set (DAB deploys, dev mode) = config owner, `user_name` =
  `CODAF_JWKS_SUBJECT or CODAF_OWNER_USER`; the claim API answers 409 `owner_fixed`.
- Boot (`InstallOwnerBinding.boot`, called in `bootstrap_runtime`): config owner, else the stored
  row (no Apps API call), else the creator via the Apps API (SDK `WorkspaceClient` as the SP,
  `auth_type="oauth-m2m"`, 2 retries). The SDK does the SP OAuth, so no scope string lands in
  our code (the audit bans the full-workspace scope outside `auth/secure_code.py`).
- A lookup failure is sticky for the process: the reason (type and status only, never the
  response text) is shown on the claim screen with "fix it and restart, or set
  CODAF_OWNER_USER". Sticky on purpose: `ComponentContext.owner_workspace_user` (run folders
  under `/Workspace/Users/<creator>/.partyfact/runs`) is fixed at boot from the creator.
- Before a claim, `owner()` re-reads the row at most once a second, so a claim made by another
  instance (redeploy overlap) is seen without a restart. After a claim it is cached forever.
- No DB (`server.main()` without a DSN) and no configured owner = unclaimable, with a reason.

## Enforcement (`TrustBoundaryMiddleware`)
- Open before a claim: `/api/health*`, `GET /claim`, `/claim/claim.js`, `/claim/claim.css`
  (static, no identity), `GET /api/install/status` and `POST /api/install/claim` (identity
  parsed, JWT verified, POST also Origin + CSRF). Everything else: 403. `GET /` answers 403 with
  the claim page as its body, so the browser lands on the screen.
- Path A (`_PathAGuardMiddleware`) shares the binding: 403 until claimed, then acts for
  `owner.proxy_user` (it used to read `settings.owner_user`).
- After a claim every request needs `X-Forwarded-User` == `proxy_user` **and** JWT `sub` ==
  `user_name` (normalised, constant-time). `CachedJwksVerifier.__call__` now returns the
  verified claims (or None); with no `expected_sub` it leaves `sub` to the middleware.
- The claim CSRF token is `HMAC(secret, "codaf-csrf:install-claim:<forwarded user>")`, never
  valid as an owner token. `verify_csrf_token` compares bytes (a non-ASCII header no longer
  raises `TypeError`). `POST /api/install/claim` is the one mutating route that takes no owner (there is none yet);
  `test_app_and_route_audit.py` checks its JWKS + Origin + claim-CSRF rules with the rest.
- JWKS URL/issuer/audience default to `auto` when unset (app.yaml sets none); explicit values
  win. Boot still fails closed in Apps when JWKS cannot be resolved (no `DATABRICKS_HOST`).

## Claim screen
- Plain static page (`claim_page/`), PartyFact tokens copied from `home.css`, system fonts,
  theme from `codaf-theme` or `prefers-color-scheme`, every server value set with
  `textContent`. States (`#claim[data-state]`): `claimable`, `yours`, `not_your_install`,
  `unavailable` (admin box), `error`.
- CUJ: `test_install_claim_states_in_real_chrome` in `tests/test_e2e_secure_code_cuj_138.py`
  boots a production-mode install twice per view/theme (failing lookup, working lookup) with a
  FAKE JWKS verifier (`fake-jwt:<sub>`) and Playwright `extra_http_headers`. Chrome logs every
  refused document load as a console error; the CUJ allows exactly those 403 URLs.

## Follow-ups (not in #189)
- No unclaim or transfer. Recovery today: an admin deletes the `codaf.install_owner` row as
  the app SP and restarts. A real transfer route needs its own design (who approves it).
- Verify live that the app SP can read its own app; if not, document the grant in the install doc.
- A creator lookup that failed at boot needs a restart; re-trying at runtime would also need
  `owner_workspace_user` to be late-bound.

## Pitfall: SDK client timeouts (fixed after #196)
- `WorkspaceClient(...)` does not accept `http_timeout_seconds` / `retry_timeout_seconds`; they are `Config` fields. Build `Config(...)` and pass `WorkspaceClient(config=cfg)`. Passing them directly raised `TypeError` on every app-SP call (creator lookup, credential-key read), and the dev install booted locked. Fakes hid it: `tests/test_sp_client_factory.py` now builds the real SDK client, stubbing only the network.
