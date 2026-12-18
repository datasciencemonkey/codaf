---
description: Plain `databricks` in the Browser Terminal runs as the owner via a loopback Databricks unified-auth metadata-service endpoint (#121) - SDK protocol facts, the one bearer-source seam, CLI config precedence traps, and the real-CLI sim recipe
---

# Browser Terminal: `databricks` CLI as the owner via OBO (#121)

## Why the CLI was unauthenticated
`DATABRICKS_BEARER_COMMAND` belongs to `ug` (ucode `get_databricks_token` runs it before any
`databricks auth token` call). The Go CLI and SDKs ignore it. They do support unified-auth
`metadata-service`, which is what CoDAF now serves.

## Protocol (checked against source, not memory)
- Go SDK `config/auth_metadata_service.go` (databricks-sdk-go, the same code CLI 1.31.0 runs):
  GET `cfg.MetadataServiceURL` with `X-Databricks-Metadata-Version: 1` and
  `X-Databricks-Host: cfg.Host`. **Only `localhost` / `127.0.0.1` URLs are accepted**
  (`errMetadataServiceNotLocalhost`). There's no https requirement on the URL or on
  `DATABRICKS_HOST`. A plain `http://127.0.0.1:<port>` mock workspace works. `Configure` fetches a
  token once as a sanity check, then wraps it in a cached token source (async refresh).
- The response is parsed as `msiToken` (`auth_azure_msi.go`): `access_token` (must be non-empty),
  `token_type`, and `expires_on` as `json.Number` -> `Int64()`. **`expires_on` must be an
  integer**, because a float fails. `expires_on: 0` means expired.
- `cfg.Host` is normalised by `fixHostIfNeeded` to `scheme://host[:port]`, with `https://`
  added when bare. The endpoint compares `(scheme, hostname, port)`, so `https://h`, `h`,
  `https://h/` and `https://h:443` all match. `http://h`, `h:8443` and lookalike suffixes don't.
- The Python SDK (`credentials_provider.MetadataServiceTokenSource`, checked in 0.139.0) sends the
  same two headers with `no_proxy` for localhost. It does not check the HTTP status. It needs
  `access_token` and `token_type`, and it calls `datetime.fromtimestamp(expires_on)`, so a JSON
  string fails. Our 503 body (`{"error": ...}`) therefore fails cleanly with "empty token".
- With `DATABRICKS_AUTH_TYPE=metadata-service` set, both SDKs try only that provider.

## Design
- `codaf.terminal.bearer_source.TerminalBearerSource` is **the one seam**. The 0600 sidecar
  (`ug`, claude, codex) and `TerminalMetadataService` (CLI, SDKs) both resolve through it.
  `obo_bearer_source` = `OboTokenCache`, else the `CredentialBroker` fallback (unchanged
  semantics). Switching to another bearer source is `seam.use(source, mode=..., scopes=...)`.
  `use()` fires the seam's listeners, and the provisioner listens there too, so a deferred
  `ug configure` retries. The status `auth.mode` / `auth.scopes` follow the seam automatically.
- Every `Bearer` carries its `origin` (`obo` / `broker`). Status reports `auth.origin`, and it
  drops the OBO scope list when a broker token is served, because offline device-code tokens
  have different scopes. The bar then says "offline session". `auth.conflict` is
  `"default_profile"` when `~/.databrickscfg` has a `[__settings__] default_profile` (only
  section and key names are read). The bar then warns instead of claiming "runs as you".
- Leases: `expires_on = now + min(600s, cache TTL left, JWT exp)`. The cap stops long-lived SDK
  clients from caching a token until its real expiry. An OBO JWT that is already expired falls
  through to the broker.
- Endpoint hardening: binds `127.0.0.1:0`, uses a `secrets.token_urlsafe(32)` path per boot
  (compared with `hmac.compare_digest`), pins the `Host` header to the loopback authority (DNS
  rebinding), caps the head at 8 KiB (`limit=` on `start_server` plus 431), times out reads at 2s
  and the bearer source at 8s (under the SDKs' 10s client timeout), allows at most 32 concurrent
  connections, sets
  `Connection: close` and `Cache-Control: no-store`, and logs status codes only. It returns 400
  for a bad or missing version or a missing host, 403 for a host mismatch, 404 for a wrong path
  and 503 when there's no bearer.
- PTY env adds `DATABRICKS_AUTH_TYPE=metadata-service` and `DATABRICKS_METADATA_SERVICE_URL`.
  `build_child_env` drops any `extra_safe` key containing "auth", so `DATABRICKS_AUTH_TYPE` is
  the single explicit exemption (`NON_SECRET_EXTRA_KEYS`). It is never inherited from the app
  env. The URL holds the per-boot path secret, not a token, and anything that can read
  `/proc/<pid>/environ` as the same UID could reach the sidecar socket anyway.
- `ug` is unaffected: its token path short-circuits on `DATABRICKS_BEARER_COMMAND`, and any
  `databricks` subprocess ug spawns now authenticates through the same seam.
- The metadata service only starts when `enable_terminal` is on, so it's off for Marketplace.
  No new env flag was added, so the audit is unchanged.

- Shutdown: on Python 3.12+, `Server.wait_closed()` waits for every open connection, so
  `aclose()` aborts tracked transports first and bounds `wait_closed()`. This was checked on
  3.11.13 and 3.12.11, and an in-flight slow request plus an idle socket close in 0.00s.
  Over 16 KiB the head hits `LimitOverrunError`: the client gets a 431 or an RST, and both
  fail safely.
- A failed terminal boot (for example, the metadata bind failing) closes the sidecar socket
  before it re-raises.

## CLI config precedence traps (found by the sim)
- **`[__settings__] default_profile` in `~/.databrickscfg` beats the env wiring in CLI 1.31.0.**
  With it set, the CLI selects that profile. You then get "more than one authorization method
  configured: metadata-service and pat", or worse, the profile's own credentials. Without
  `__settings__`, a plain `[DEFAULT]` profile is ignored: the SDK skips the config file when
  `DATABRICKS_HOST` is set and `cfg.Profile` is empty. `databricks auth login` writes
  `default_profile`; ug in bearer-command mode doesn't. The PTY now always gets
  `HOME = provisioned home`, never an inherited one.
- **The Arca's `/usr/local/bin/databricks` is a `dbexec` wrapper** that injects the Arca's own
  credentials. Never point tests at a PATH `databricks`. The CUJ only uses an explicit ELF binary
  (`CODAF_CUJ_DATABRICKS_CLI`), otherwise a fake script.
- A `databricks.yml` in the cwd makes the CLI resolve "bundle auth configuration" first. With
  env-only auth this still works (verified from the repo root).
- The CLI fetches `/.well-known/databricks-config` (host metadata) unauthenticated first. A mock
  that 404s just prints a `Warn: [hostmetadata]` line.

## Real-artifact sim (fake token, mock workspace)
```bash
SIM=/tmp/codaf121-sim; mkdir -p $SIM/home
# pinned CLI via #120's verified installer (checksum-checked) into the sim HOME
PYTHONPATH=backend .venv/bin/python -I <script calling install_databricks_cli(home_dir=$SIM/home)>
env -i PATH=/usr/bin:/bin HOME=$SIM/home .venv/bin/python -I <sim.py outside repo> \
  $SIM $SIM/home/.local/bin/databricks ~/.local/share/uv/tools/unity-gateway/bin/python
```
`sim.py` starts a ThreadingHTTPServer mock workspace that records `Authorization` and serves
`/api/2.0/preview/scim/v2/Me`. It then starts the real `TerminalMetadataService` and
`TerminalBearerSidecar` on one seam backed by `OboTokenCache("fake-...")`, builds the exact PTY
env (`build_child_env` over the provisioner's `build_pty_env()`), and runs:
- `databricks current-user me`: the mock saw `Bearer <fake>`, and `auth describe` reports
  `Authenticated with: metadata-service`.
- the same with a `[DEFAULT]` bogus-PAT profile: env still wins.
- the Python SDK `WorkspaceClient().current_user.me()` (from ug's venv): `auth_type`
  `metadata-service`, `Bearer <fake>`.
- `sh -c "$DATABRICKS_BEARER_COMMAND"`: the same fake token (ug path, same seam).
- with the cache cleared, the CLI exits 1 with `no_active_databricks_session` and the mock saw
  nothing.

Real-Chrome CUJ: `tests/test_e2e_terminal_obo_cli_cuj.py` (screenshots
`121-<ready|pending>-<desktop|iphone>-<light|dark>.png`).

## Live-container checks (not provable on an Arca)
- In a fresh 9cefok PTY, `databricks current-user me` should print the owner, and
  `databricks auth describe` should report `metadata-service`.
- OBO scopes limit what works. Something like `databricks clusters list` outside
  `model-serving, ai-gateway, unity-catalog, genie, files` (dev, #131) should return a scope 403.
  That's expected.
- Check `grep -n '__settings__' ~/.databrickscfg` in the container. If it's present, the CLI
  ignores OBO (see above).
