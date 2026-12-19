# Environment Isolation for PWAF Connectors

> **Read this first.** The single most common cause of test failures across all PWAF
> connector implementations is environment variable pollution. These rules apply to all
> connector types: Python SDK, Go SDK, Java SDK, REST API, SQL drivers, and JDBC.

---

## The `DATABRICKS_AUTH_TYPE` Trap

**Never set `DATABRICKS_AUTH_TYPE` in the process or test environment.**

The Python SDK, Go SDK, and Java SDK all read `DATABRICKS_AUTH_TYPE` from the process
environment as an **internal** SDK-level auth type selector. The SDK-level values it
expects are: `pat`, `oauth-m2m`, `azure-msi`, `external-browser` — not the
application-level names like `"oauth_m2m"`, `"u2m_custom_oauth_app"`, `"pat"` (if
mapped differently), etc.

**What happens when you set it:**

| What you set | What the SDK does | Failure mode |
|---|---|---|
| `DATABRICKS_AUTH_TYPE=oauth_m2m` | SDK sees `"oauth_m2m"`, not a valid SDK type | `cannot configure default credentials` |
| `DATABRICKS_AUTH_TYPE=u2m_custom_oauth_app` | SDK sees unknown type string | `default auth: cannot configure default credentials` |
| `DATABRICKS_AUTH_TYPE=pat` | SDK forces PAT but DATABRICKS_TOKEN may not be set | `cannot configure default credentials` |

**Solution: use `APP_AUTH_TYPE` as your application-level auth selector.**

```bash
# ✅ Correct — use APP_AUTH_TYPE for your app's auth type selector
APP_AUTH_TYPE=oauth_m2m ./your_connector

# ❌ Wrong — DATABRICKS_AUTH_TYPE is read by the SDK itself
DATABRICKS_AUTH_TYPE=oauth_m2m ./your_connector
```

Inside your connector code, read `APP_AUTH_TYPE` (or `AUTH_TYPE`) and translate to the
SDK-internal value when passing to Config:

```python
# Python: translate app auth type to SDK auth type
app_auth_type = os.environ.get("APP_AUTH_TYPE", "pat")
if app_auth_type == "oauth_m2m":
    config = Config(host=host, client_id=client_id, client_secret=client_secret,
                    auth_type="oauth-m2m")  # SDK expects "oauth-m2m" with hyphen
```

```go
// Go: read APP_AUTH_TYPE, never set config.AuthType from it directly
// SDK-level value must be "oauth-m2m" (hyphen), not "oauth_m2m" (underscore)
authType := os.Getenv("APP_AUTH_TYPE")
if authType == "" {
    authType = os.Getenv("AUTH_TYPE")
}
```

---

## The `~/.databrickscfg` DEFAULT Profile Leakage Problem

When `~/.databrickscfg` contains a `[DEFAULT]` profile with a PAT token, the Databricks
SDK automatically picks it up. If you also set `DATABRICKS_CLIENT_ID` and
`DATABRICKS_CLIENT_SECRET` in the environment (for M2M), the SDK sees **two auth
methods** simultaneously and raises:

```
more than one authorization method configured: oauth and pat
```

**This happens because:**
- The DEFAULT profile provides `host` + `token` (PAT)
- The environment provides `client_id` + `client_secret` (M2M)
- The SDK considers both active at the same time

**Solution: use `env -i` (isolated environment) for tests.** See below.

**Also affected:** If you set `DATABRICKS_CLIENT_ID` for a U2M custom OAuth app flow
while a PAT is in the DEFAULT profile, you get the same "multiple auth methods" error.
Use `DATABRICKS_U2M_CLIENT_ID` for U2M flows to keep M2M and U2M credentials separate.

---

## The `env -i` Test Isolation Pattern

Every connector test should run in a clean subprocess with **only** the variables needed
for that specific auth type. Use `env -i` to start from an empty environment:

```bash
# PAT test — only token vars
env -i \
  PATH="$PATH" HOME="$HOME" USER="${USER:-}" LANG="${LANG:-en_US.UTF-8}" \
  DATABRICKS_HOST="$DATABRICKS_HOST" \
  DATABRICKS_TOKEN="$DATABRICKS_TOKEN" \
  AUTH_TYPE=pat \
  APP_AUTH_TYPE=pat \
  ./your_connector

# M2M test — only client credential vars; no token, no DATABRICKS_AUTH_TYPE
env -i \
  PATH="$PATH" HOME="$HOME" USER="${USER:-}" LANG="${LANG:-en_US.UTF-8}" \
  DATABRICKS_HOST="$DATABRICKS_HOST" \
  DATABRICKS_CLIENT_ID="$DATABRICKS_CLIENT_ID" \
  DATABRICKS_CLIENT_SECRET="$DATABRICKS_CLIENT_SECRET" \
  AUTH_TYPE=oauth_m2m \
  APP_AUTH_TYPE=oauth_m2m \
  ./your_connector

# U2M Custom OAuth App — use U2M-specific client_id var to avoid M2M conflict
env -i \
  PATH="$PATH" HOME="$HOME" USER="${USER:-}" LANG="${LANG:-en_US.UTF-8}" \
  DATABRICKS_HOST="$DATABRICKS_HOST" \
  DATABRICKS_U2M_CLIENT_ID="$DATABRICKS_U2M_CLIENT_ID" \
  DATABRICKS_U2M_CLIENT_SECRET="$DATABRICKS_U2M_CLIENT_SECRET" \
  DATABRICKS_REDIRECT_URI="$DATABRICKS_REDIRECT_URI" \
  AUTH_TYPE=u2m_custom_oauth_app \
  APP_AUTH_TYPE=u2m_custom_oauth_app \
  ./your_connector
```

**What to include in the base environment (`env -i` minimum):**
- `PATH` — required for finding executables
- `HOME` — required for `~/.databrickscfg` lookup (SDK reads this)
- `USER` — some tools need it
- `LANG` — prevents locale errors
- Language-specific extras: `JAVA_HOME` (Java), `GOPATH`/`GOROOT` (Go), `MAVEN_HOME` (Maven)

**What to NEVER include in the base env:**
- `DATABRICKS_TOKEN` — exclude for M2M and U2M tests
- `DATABRICKS_CLIENT_ID` / `DATABRICKS_CLIENT_SECRET` — exclude for PAT and U2M tests
- `DATABRICKS_AUTH_TYPE` — exclude always; let the SDK auto-detect or set via Config
- `DATABRICKS_ACCESS_TOKEN` — exclude unless testing u2m_token_env

---

## M2M vs U2M Client ID Variables — Keep Them Separate

| Auth Type | Client ID Variable | Secret Variable | Notes |
|---|---|---|---|
| OAuth M2M | `DATABRICKS_CLIENT_ID` | `DATABRICKS_CLIENT_SECRET` | Service principal UUID |
| U2M Custom App | `DATABRICKS_U2M_CLIENT_ID` | `DATABRICKS_U2M_CLIENT_SECRET` | OAuth app from App connections |

Using `DATABRICKS_CLIENT_ID` for U2M custom OAuth app flows creates conflicts when:
- The same env file also has M2M credentials
- `~/.databrickscfg` DEFAULT profile has a PAT token

Always use the `DATABRICKS_U2M_CLIENT_ID` variable for U2M custom app flows, even if
the OAuth app happens to have a client ID. The separate variable names prevent accidental
co-activation of M2M and PAT auth simultaneously.

---

## Quick Diagnostic Table

| Error message | Most likely cause | Fix |
|---|---|---|
| `more than one authorization method configured: oauth and pat` | PAT in `~/.databrickscfg` + M2M env vars both active | Use `env -i`; exclude DATABRICKS_TOKEN; don't mix auth vars |
| `cannot configure default credentials` | `DATABRICKS_AUTH_TYPE` set to unrecognized value | Remove `DATABRICKS_AUTH_TYPE` from env; use `APP_AUTH_TYPE` instead |
| `auth type "xxx" not found` | Wrong SDK-level auth type string | Go SDK expects `"oauth-m2m"` (hyphen), not `"oauth_m2m"` or `"client-credentials"` |
| `OAuth application with client_id '...' not available` | M2M service principal used for U2M browser flow | U2M needs a custom OAuth app registered in App connections, not the M2M SP UUID |
