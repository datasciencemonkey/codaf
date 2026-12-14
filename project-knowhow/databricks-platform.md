# Databricks Platform Know-How

Verified findings from live checks on Databricks CLI `v1.31.0`, `ug` `0.1.0+f312fed`, `pgserver==0.1.4`, `@a2ui/react@0.17.0`, `uvicorn==0.38.0`, and Genie One (`logfood`) on 2026-12-13.

## CLI & Sandbox (`>= 1.31.0`)
- `databricks sandbox` (`create`, `delete`, `list`, `start`, `stop`, `status`, `ssh`, `ssh-setup`, `fs`, `forward`, `config`) is built into CLI v1.31.0.
- Sandbox SSH uses workspace auth directly—there is no `databricks sandbox register` command in v1.31.0 (use `databricks sandbox ssh-setup` for native SSH / Remote-SSH).
- Pass `--persistence-enabled=false` on ephemeral runs. For `awaiting_input` pauses, snapshot the Claude session to the run folder and tear down the sandbox immediately (resuming in a fresh sandbox when the human answers) rather than holding an idle sandbox alive against the 10-minute idle reaper.
- `databricks auth login --host <url> --profile <p> --use-device-code` writes plaintext `~/.databricks/token-cache.json` and issues 1h access tokens with single-use rotating refresh tokens capped at 24h (non-extendable). CoDAF's `CredentialBroker` therefore runs OIDC device-code directly in Python via `httpx`, serializes refreshes in Postgres (`SELECT ... FOR UPDATE` + monotonic `version`), persists before use, and retains rotated tokens in memory if DB write transiently fails.

## Unity Gateway CLI (`ug`)
- `ug configure --profile <p>` forces interactive OAuth unless `--use-pat` is also passed. Do not assume headless `ug configure` works without a PAT—keep `AgentSetupAdapter` supporting a zero-PAT default path alongside `ug` mode.
- `ug usage` reports total user dollars/budget only (no per-factory split). Use Unity Gateway user budgets as the hard cap (verify block vs alert in Spike S5/S6) and track per-factory spend as soft accounting.

## Genie One MCP & Marketplace
- `system.ai.genie_one_mcp` does NOT auto-proxy other Unity Gateway MCP services; each MCP service is its own UC securable (`EXECUTE` + `USE CATALOG` + `USE SCHEMA`). Store `mcp_services` as a `list[str]`.
- Apps-hosted MCP servers cannot yet be called as the user from Genie One; keep Path A `codaf` CLI local over a pre-bound `0600` Unix domain socket inside a `0700` directory.
- Marketplace Apps prohibit PATs by default (blessed path: App SP + OBO). Exclude Night Owl PAT code at build time by keeping it in a separate top-level package `extras/codaf_night_owl/` excluded via Marketplace DAB `sync.exclude: ["extras/**"]` (never under `backend/codaf/`), audited in CI from Issue #1 onward.

## Runtime & Local Build Environment
- `pgserver==0.1.4` publishes Linux x86_64 wheels for Python `3.9`–`3.12` (NO cp313 or Linux aarch64 wheels); pin CoDAF to Python `>=3.11,<3.13` and keep `pgserver` dev-only.
- `uvicorn` `0.38.0` `chmod`s Unix sockets to `0666` if given `uds=...`, and each `Server.serve()` installs its own SIGTERM/SIGINT handlers. Pre-bind the Unix socket in a `0700` dir under `umask 077`, pass `sockets=[sock]`, and override `capture_signals` as a no-op with one shared signal handler.
- On this Arca, pass `UV_DEFAULT_INDEX="https://pypi-proxy.cloud.databricks.com/simple"` via env at install time — NEVER commit internal `pypi-proxy.cloud.databricks.com` or `npm-proxy.cloud.databricks.com` URLs into `uv.lock` or `package-lock.json`.
- FEVM workspaces (including `fevm-serverless-9cefok.cloud.databricks.com`) block Arca egress IPs by default (`FEVM-514`); workspace owners add a separate `arca` `/32` ALLOW IP access list from laptop on VPN without touching `fevm-managed-allowlist-DoNotModify`.

## Live Workspace Verification Findings (2026-12-14)
- **OIDC Discovery & Regional `jwks_uri`:** Databricks workspaces advertise `jwks_uri` on the regional control plane (e.g. `https://<region>.cloud.databricks.com/oidc/jwks.json`) via `<workspace_host>/oidc/.well-known/oauth-authorization-server`, NOT at `<workspace_host>/oidc/v1/keys`. Point `CODAF_JWKS_URL` at `${workspace.host}/oidc/.well-known/oauth-authorization-server` so `CachedJwksVerifier` resolves the regional `jwks_uri` automatically across clouds/regions.
- **Verified Official OAuth Scopes:** `scopes_supported` explicitly includes `sandbox`, `ai-gateway`, `postgres`, `genie`, `model-serving`, `files`, `sql`, and `offline_access`. `LakebaseOAuthCredentialProvider` defaults to `scope="postgres"`, and `ALLOWED_DEVICE_SCOPES` includes `sandbox` and `ai-gateway`. Note: default workspace `grant_types_supported` is `['client_credentials', 'authorization_code', 'refresh_token']` (device-code grant requires the Workspace Device Code Authorization preview).
- **DAB App Config Constraints (`databricks bundle validate --strict`):** `${workspace.id}` is not a valid DAB substitution, and `resources.apps.<k>.config.env[*].value` rejects empty strings. Use `app_name` default `codaf-${workspace.current_user.domain_friendly_name}` (dev, `<= 30` chars) with `targets.marketplace.variables.app_name: codaf`, and set `CODAF_APP_HOST: auto` so `load_settings()` resolves the real runtime hostname from Databricks Apps' injected `DATABRICKS_APP_URL`.

