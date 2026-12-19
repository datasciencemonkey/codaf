# Go Authentication Patterns

PWAF-compliant authentication patterns for Go integrations with Databricks using the Databricks SDK for Go and Databricks SQL Driver for Go.

## PWAF Documentation Quick Links

| Resource | URL |
|----------|-----|
| **PWAF Home** | https://databrickslabs.github.io/partner-architecture/ |
| **Authentication Best Practices** | https://databrickslabs.github.io/partner-architecture/isv-partners/lakehouse-patterns/access-auth/ |
| **OAuth M2M Guide** | https://databrickslabs.github.io/partner-architecture/isv-partners/lakehouse-patterns/access-auth/oauth-m2m |
| **OAuth U2M Guide** | https://databrickslabs.github.io/partner-architecture/isv-partners/lakehouse-patterns/access-auth/oauth-u2m |
| **User-Agent (Databricks SDK for Go)** | https://databrickslabs.github.io/partner-architecture/isv-partners/telemetry-attribution/sdks#go-sdk |
| **User-Agent (SQL Drivers)** | https://databrickslabs.github.io/partner-architecture/isv-partners/telemetry-attribution/sql-drivers |
| **Databricks SDK for Go** | https://docs.databricks.com/aws/en/dev-tools/sdk-go |
| **Databricks SQL Driver for Go** | https://github.com/databricks/databricks-sql-go |

---

## Packages

| Package | Use Case | Install | SQL Warehouse? |
|---------|----------|---------|----------------|
| `github.com/databricks/databricks-sdk-go` | Workspace management, Jobs, UC (REST APIs) | `go get github.com/databricks/databricks-sdk-go` | **No** (REST APIs only) |
| `github.com/databricks/databricks-sql-go` | SQL queries, data access | `go get github.com/databricks/databricks-sql-go` | **Yes** (`DATABRICKS_HTTP_PATH`) |

> **When to choose:** Use the **Databricks SDK for Go** (`databricks-sdk-go`) for workspace REST APIs (Unity Catalog, Jobs, Clusters, etc.) — no SQL warehouse needed. Use the **Databricks SQL Driver for Go** (`databricks-sql-go`) when you need to run SQL queries via a warehouse.

---

## Authentication Decision Guide

```
Which authentication method to use?

Production / automated workloads?
  → OAuth M2M (client credentials)  ✅ RECOMMENDED

User-interactive flows (ISV custom app)?
  → U2M Custom OAuth App (PKCE)  ✅ SUPPORTED

Already have an OAuth access token?
  → U2M Token-Env  ✅ SUPPORTED

Local development/testing only?
  → PAT (Personal Access Token)  ⚠️ LIMITED

Azure workloads?
  → Azure Managed Identity  ✅ SUPPORTED
```

---

## Common Connection Fields

| Field | Description | Example |
|-------|-------------|---------|
| `Host` | Databricks workspace hostname | `myworkspace.cloud.databricks.com` |
| `HTTPPath` | SQL Warehouse path | `/sql/1.0/warehouses/abc123` |
| `Port` | Connection port | `443` |

---

## Config/Connector Parameters Reference

### Databricks SDK for Go (`databricks.Config`)

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `Host` | string | Yes | Workspace URL (include `https://`) |
| `Token` | string | PAT only | Personal access token |
| `ClientID` | string | OAuth M2M | Service principal UUID |
| `ClientSecret` | string | OAuth M2M | Service principal OAuth secret |
| `AzureUseMSI` | bool | Azure only | Enable Azure Managed Identity |
| `AzureClientID` | string | Azure MSI | Client ID for user-assigned MSI |
| `AuthType` | string | Optional | Force auth type: `pat`, `oauth-m2m`, `azure-msi`. **Always use the hyphenated runtime string `"oauth-m2m"` — do NOT use the Go constant value `"oauth_m2m"` (underscore) which will cause "auth type not found".** |
| `Product` | string | Telemetry | Product name for User-Agent |
| `ProductVersion` | string | Telemetry | Product version for User-Agent |

### Databricks SQL Driver for Go (`dbsql.NewConnector`)

| Functional Option | Required | Description |
|-------------------|----------|-------------|
| `WithServerHostname(host)` | Yes | Bare hostname (no `https://`) |
| `WithHTTPPath(path)` | Yes | SQL Warehouse HTTP path |
| `WithPort(443)` | Yes | Connection port |
| `WithAccessToken(token)` | PAT/Token-Env | Access token |
| `WithClientCredentials(clientID, secret)` | OAuth M2M | Service principal credentials |
| `WithUserAgentEntry(entry)` | PWAF | User-Agent telemetry (format: `Company_Product/1.0.0`) |
| `WithMaxRows(limit)` | Optional | Maximum rows per fetch (default: 10000) |
| `WithTimeout(d)` | Optional | Connection timeout |
| `WithRetries(n, min, max)` | Optional | Retry configuration |

---

## Redirect URI Reference

| Scenario | Default URI | Notes |
|----------|-------------|-------|
| SDK U2M (built-in) | `http://localhost:8080/callback` | SDK default |
| SQL Driver U2M | `http://localhost:8040/callback` | Driver default |
| Custom OAuth App | `http://localhost:8040/callback` | Must match App connections registration |
| Port conflict | `http://localhost:8050/callback` | Use alternative port if 8040 in use |

**Registering Custom Redirect URIs:**
1. Databricks Account Console → Settings → App connections
2. Select your OAuth app → Edit
3. Add redirect URI under "Redirect URIs"
4. Set `DATABRICKS_REDIRECT_URI` environment variable to match

---

## User-Agent (Required per PWAF)

### Format

```
<isv-name>_<product-name>/<product-version>
```

### Databricks SDK for Go

Use `useragent.WithPartner()` and `useragent.WithProduct()` for partner telemetry registration. These are **package-level/global** functions — call once before creating `WorkspaceClient`.

```go
import (
    "github.com/databricks/databricks-sdk-go"
    "github.com/databricks/databricks-sdk-go/useragent"
)

useragent.WithPartner("YourCompany")
useragent.WithProduct("YourCompany_YourProduct", "1.0.0")

client, err := databricks.NewWorkspaceClient(&databricks.Config{
    Host:  "https://<host>",
    Token: "<token>",
})
```

- `WithPartner()` identifies the ISV or integration owner
- `WithProduct()` specifies the product name and version (must follow SemVer)

**Note:** The older `Product` / `ProductVersion` fields on `Config` struct also work, but `useragent.WithPartner()` / `useragent.WithProduct()` is the PWAF-recommended approach.

### SQL Driver

```go
import dbsql "github.com/databricks/databricks-sql-go"

connector, err := dbsql.NewConnector(
    dbsql.WithServerHostname(host),
    dbsql.WithPort(443),
    dbsql.WithHTTPPath(httpPath),
    dbsql.WithAccessToken(token),
    dbsql.WithUserAgentEntry("YourCompany_YourProduct/1.0.0"),
)
```

### Validation

```sql
SELECT event_time, user_agent, action_name
FROM system.access.audit
WHERE event_time > current_timestamp() - INTERVAL 1 HOUR
  AND lower(user_agent) LIKE '%yourcompany%'
ORDER BY event_time DESC;
```

---

## Auth Type 1: Personal Access Token (PAT)

**Use case**: Testing, development
**Status**: Limited - not sufficient alone for validation

### Databricks SDK for Go

```go
package main

import (
    "context"
    "fmt"

    "github.com/databricks/databricks-sdk-go"
    "github.com/databricks/databricks-sdk-go/service/catalog"
    "github.com/databricks/databricks-sdk-go/useragent"
)

func main() {
    useragent.WithPartner("YourCompany")
    useragent.WithProduct("YourCompany_YourProduct", "1.0.0")

    w, err := databricks.NewWorkspaceClient(&databricks.Config{
        Host:  "https://myworkspace.cloud.databricks.com",
        Token: "dapi...",
    })
    if err != nil {
        panic(err)
    }

    ctx := context.Background()
    table, err := w.Tables.Get(ctx, catalog.GetTableRequest{
        FullName: "samples.nyctaxi.trips",
    })
    if err != nil {
        panic(err)
    }
    fmt.Printf("Table: %d column(s)\n", len(table.Columns))
    for _, col := range table.Columns {
        fmt.Printf("  - %s : %s\n", col.Name, col.TypeName)
    }
}
```

### SQL Driver

```go
package main

import (
    "database/sql"
    "fmt"
    "os"

    dbsql "github.com/databricks/databricks-sql-go"
)

func main() {
    connector, err := dbsql.NewConnector(
        dbsql.WithServerHostname(os.Getenv("DATABRICKS_HOST")),
        dbsql.WithPort(443),
        dbsql.WithHTTPPath(os.Getenv("DATABRICKS_HTTP_PATH")),
        dbsql.WithAccessToken(os.Getenv("DATABRICKS_TOKEN")),
        dbsql.WithUserAgentEntry("YourCompany_YourProduct/1.0.0"),
    )
    if err != nil {
        panic(err)
    }

    db := sql.OpenDB(connector)
    defer db.Close()

    rows, err := db.Query("DESCRIBE TABLE samples.nyctaxi.trips")
    if err != nil {
        panic(err)
    }
    defer rows.Close()

    cols, _ := rows.Columns()
    fmt.Printf("PAT OK: DESCRIBE TABLE (%d result columns)\n", len(cols))
}
```

### UI Fields

| Field | Type | Required | Validation |
|-------|------|----------|------------|
| Token | Password | Yes | Non-empty, starts with `dapi` |

---

## Auth Type 2: OAuth M2M (Client Credentials)

**Use case**: Automated jobs, service-to-service, production
**Status**: Recommended for production

### Databricks SDK for Go

```go
package main

import (
    "context"
    "fmt"

    "github.com/databricks/databricks-sdk-go"
    "github.com/databricks/databricks-sdk-go/service/catalog"
    "github.com/databricks/databricks-sdk-go/useragent"
)

func main() {
    useragent.WithPartner("YourCompany")
    useragent.WithProduct("YourCompany_YourProduct", "1.0.0")

    w, err := databricks.NewWorkspaceClient(&databricks.Config{
        Host:         "https://myworkspace.cloud.databricks.com",
        ClientID:     "<service-principal-uuid>",
        ClientSecret: "<oauth-secret>",
    })
    if err != nil {
        panic(err)
    }

    ctx := context.Background()
    table, err := w.Tables.Get(ctx, catalog.GetTableRequest{
        FullName: "samples.nyctaxi.trips",
    })
    if err != nil {
        panic(err)
    }
    fmt.Printf("Table: %d column(s)\n", len(table.Columns))
}
```

### SQL Driver (driver-native authenticator)

The Databricks SQL Driver for Go has a **built-in M2M authenticator** that handles token fetch and refresh. No need for the SDK package:

```go
package main

import (
    "database/sql"
    "fmt"
    "os"

    "github.com/databricks/databricks-sql-go/auth/oauth/m2m"
    dbsql "github.com/databricks/databricks-sql-go"
)

func main() {
    host := os.Getenv("DATABRICKS_HOST")
    authenticator := m2m.NewAuthenticator(
        os.Getenv("DATABRICKS_CLIENT_ID"),
        os.Getenv("DATABRICKS_CLIENT_SECRET"),
        host,
    )

    connector, err := dbsql.NewConnector(
        dbsql.WithServerHostname(host),
        dbsql.WithPort(443),
        dbsql.WithHTTPPath(os.Getenv("DATABRICKS_HTTP_PATH")),
        dbsql.WithAuthenticator(authenticator),
        dbsql.WithUserAgentEntry("YourCompany_YourProduct/1.0.0"),
    )
    if err != nil {
        panic(err)
    }

    db := sql.OpenDB(connector)
    defer db.Close()

    rows, err := db.Query("DESCRIBE TABLE samples.nyctaxi.trips")
    if err != nil {
        panic(err)
    }
    defer rows.Close()

    cols, _ := rows.Columns()
    fmt.Printf("OAuth M2M OK: DESCRIBE TABLE (%d result columns)\n", len(cols))
}
```

### UI Fields

| Field | Type | Required | Validation |
|-------|------|----------|------------|
| Client ID | Text | Yes | UUID format |
| Client Secret | Password | Yes | Non-empty |

---

## Auth Type 3: OAuth U2M (User-to-Machine)

**Use case**: Interactive tools, desktop apps; user context in Databricks
**Status**: Required for PWAF validation alongside M2M

### Flow 3a: U2M Browser (SQL Driver only)

The Databricks SQL Driver for Go has a **built-in U2M authenticator** that opens the user's default browser for sign-in. It starts a local HTTP server on a dynamic port and handles the redirect automatically.

```go
package main

import (
    "database/sql"
    "fmt"
    "os"
    "time"

    "github.com/databricks/databricks-sql-go/auth/oauth/u2m"
    dbsql "github.com/databricks/databricks-sql-go"
)

func main() {
    host := os.Getenv("DATABRICKS_HOST")
    authenticator, err := u2m.NewAuthenticator(host, 2*time.Minute)
    if err != nil {
        panic(err)
    }

    connector, err := dbsql.NewConnector(
        dbsql.WithServerHostname(host),
        dbsql.WithPort(443),
        dbsql.WithHTTPPath(os.Getenv("DATABRICKS_HTTP_PATH")),
        dbsql.WithAuthenticator(authenticator),
        dbsql.WithUserAgentEntry("YourCompany_YourProduct/1.0.0"),
    )
    if err != nil {
        panic(err)
    }

    db := sql.OpenDB(connector)
    defer db.Close()

    rows, err := db.Query("DESCRIBE TABLE samples.nyctaxi.trips")
    if err != nil {
        panic(err)
    }
    defer rows.Close()

    cols, _ := rows.Columns()
    fmt.Printf("U2M OK: DESCRIBE TABLE (%d result columns)\n", len(cols))
}
```

**Key points:**
- The driver uses Databricks' built-in OAuth application (client_id=`databricks-sql-connector`).
- Do NOT set `DATABRICKS_CLIENT_ID` or `DATABRICKS_TOKEN` — only `DATABRICKS_HOST` and `DATABRICKS_HTTP_PATH`.
- The redirect URL is not user-configurable; the driver picks an available localhost port at runtime.
- Timeout parameter (e.g. `2*time.Minute`) controls how long the driver waits for the user to sign in.
- Ensure a browser can open (`DISPLAY`/`HOME` set when running from test runner or IDE).

### Flow 3b: U2M Custom OAuth App (PKCE) — both SDK and SQL Driver

Implement OAuth Authorization Code + PKCE (S256 code challenge) for custom OAuth apps:

**PKCE Flow Requirements:**
- **S256 Code Challenge**: Generate cryptographically random code_verifier, hash with SHA256
- **Local HTTP Server**: Start server on configurable port (default 8040) to receive callback
- **Browser Interaction**: Open user's default browser for authentication
- **Token Exchange**: Exchange authorization code for access token

**Implementation Pattern:**

```go
import (
    "crypto/rand"
    "crypto/sha256"
    "encoding/base64"
    "encoding/json"
    "fmt"
    "net/http"
    "net/url"
    "os/exec"
    "runtime"
)

func runPKCEFlow(host, clientID, clientSecret, redirectURI string) (string, error) {
    // Generate PKCE code verifier (32 random bytes, base64url encoded)
    verifierBytes := make([]byte, 32)
    rand.Read(verifierBytes)
    codeVerifier := base64.RawURLEncoding.EncodeToString(verifierBytes)
    
    // Generate code challenge (SHA256 hash of verifier, base64url encoded)
    hash := sha256.Sum256([]byte(codeVerifier))
    codeChallenge := base64.RawURLEncoding.EncodeToString(hash[:])
    
    // Generate state for CSRF protection
    stateBytes := make([]byte, 32)
    rand.Read(stateBytes)
    state := base64.RawURLEncoding.EncodeToString(stateBytes)

    // Build authorization URL
    authURL := fmt.Sprintf("https://%s/oidc/v1/authorize?"+
        "client_id=%s&redirect_uri=%s&response_type=code&scope=all-apis&"+
        "code_challenge=%s&code_challenge_method=S256&state=%s",
        host, clientID, url.QueryEscape(redirectURI), codeChallenge, state)

    // Start local server, open browser, wait for callback...
    // (see full implementation in skills/go-sdk/SKILL.md or skills/go-sql-driver/SKILL.md)
    
    // Exchange code for token
    tokenURL := fmt.Sprintf("https://%s/oidc/v1/token", host)
    data := url.Values{
        "grant_type":    {"authorization_code"},
        "code":          {code},
        "redirect_uri":  {redirectURI},
        "code_verifier": {codeVerifier},
        "client_id":     {clientID},
    }
    // POST to tokenURL, parse JSON response for access_token
}
```

**Usage with SQL Driver:**
```go
token, err := runPKCEFlow(host, clientID, clientSecret, redirectURI)
connector, _ := dbsql.NewConnector(
    dbsql.WithServerHostname(host),
    dbsql.WithPort(443),
    dbsql.WithHTTPPath(httpPath),
    dbsql.WithAccessToken(token),
    dbsql.WithUserAgentEntry(userAgent),
)
```

**Usage with Databricks SDK for Go:**
```go
token, err := runPKCEFlow(host, clientID, clientSecret, redirectURI)
w, _ := databricks.NewWorkspaceClient(&databricks.Config{
    Host:  host,
    Token: token,
})
```

**Key points:**
- Use `DATABRICKS_U2M_CLIENT_ID` (custom OAuth app), not `DATABRICKS_CLIENT_ID` (M2M)
- Optional: `DATABRICKS_U2M_CLIENT_SECRET` (if confidential app), `DATABRICKS_REDIRECT_URI` (default `http://localhost:8040/callback`)
- Register redirect URI in account console: Settings → App connections → your app → Redirect URIs

### Flow 3c: U2M Token-Env (both SDK and SQL Driver)

Pass a pre-obtained OAuth access token. The token may come from a previous browser flow, a refresh-token exchange, or a hosted OAuth callback. Mechanically identical to PAT (bearer token), but semantically distinct — the token is from an OAuth flow, not a PAT.

**Databricks SDK for Go:**
```go
w, err := databricks.NewWorkspaceClient(&databricks.Config{
    Host:  "https://<host>",
    Token: os.Getenv("DATABRICKS_ACCESS_TOKEN"),
})
```

**SQL Driver:**
```go
connector, err := dbsql.NewConnector(
    dbsql.WithServerHostname(host),
    dbsql.WithPort(443),
    dbsql.WithHTTPPath(httpPath),
    dbsql.WithAccessToken(os.Getenv("DATABRICKS_ACCESS_TOKEN")),
    dbsql.WithUserAgentEntry(userAgent),
)
```

**Key points:**
- Use `DATABRICKS_ACCESS_TOKEN` (preferred) or fall back to `DATABRICKS_TOKEN`.
- No browser interaction, no client_id/secret needed.
- Token has a limited lifetime; the application is responsible for refresh.

### U2M: Databricks SDK for Go vs SQL Driver

| SDK/Driver | U2M browser | U2M custom OAuth app (PKCE) | U2M token-env |
|------------|------------|-----------------------------|---------------|
| **Databricks SQL Driver for Go** | `u2m.NewAuthenticator()` (driver-native, dynamic port) | `runPKCEFlow()` → `WithAccessToken(token)` | `WithAccessToken(token)` |
| **Databricks SDK for Go** | Not built-in (uses `databricks-cli` cached tokens) | `runPKCEFlow()` → `Config.Token` | `Config.Token` |

---

## Auth Type 4: Azure Managed Identity

**Use case**: Azure-hosted applications
**Status**: Recommended for Azure workloads

### Databricks SDK for Go with Azure MSI

```go
package main

import (
    "context"
    "fmt"

    "github.com/databricks/databricks-sdk-go"
    "github.com/databricks/databricks-sdk-go/useragent"
)

func main() {
    useragent.WithPartner("YourCompany")
    useragent.WithProduct("YourCompany_YourProduct", "1.0.0")

    config := &databricks.Config{
        Host:        "https://adb-xxx.azuredatabricks.net",
        AzureUseMSI: true,
        // For user-assigned managed identity, also set:
        // AzureClientID: "<client-id>",
    }

    client, err := databricks.NewWorkspaceClient(config)
    if err != nil {
        panic(err)
    }

    ctx := context.Background()
    me, err := client.CurrentUser.Me(ctx)
    if err != nil {
        panic(err)
    }
    fmt.Printf("Authenticated as: %s\n", me.UserName)
}
```

### UI Fields

| Field | Type | Required | Validation |
|-------|------|----------|------------|
| Use Managed Identity | Checkbox | Yes | - |
| Client ID | Text | No | UUID (user-assigned only) |

---

## Multi-Auth Pattern

Support multiple auth types in a single application by dispatching based on an environment variable.

### Databricks SDK for Go Multi-Auth

Use `APP_AUTH_TYPE` (not `DATABRICKS_AUTH_TYPE`, which the SDK reads internally):

| `APP_AUTH_TYPE` | Auth flow |
|-----------------|-----------|
| `pat` | Personal Access Token |
| `oauth_m2m` (default) | OAuth M2M (client credentials) |
| `u2m_custom_oauth_app` | U2M custom OAuth app (PKCE) |
| `u2m_token_env` | U2M pre-obtained token |

**CRITICAL:** Use `APP_AUTH_TYPE` because the Databricks SDK for Go reads `DATABRICKS_AUTH_TYPE` internally and expects its own values.

### Databricks SQL Driver for Go Multi-Auth

| `DATABRICKS_AUTH_TYPE` | Auth flow |
|------------------------|-----------|
| `pat` (default) | Personal Access Token |
| `oauth_m2m` (or `m2m`) | OAuth M2M (client credentials) |
| `u2m_browser` (or `u2m`) | U2M browser sign-in |
| `u2m_custom_oauth_app` | U2M custom OAuth app (PKCE) |
| `u2m_token_env` | U2M pre-obtained token |

### Auth Isolation

Run each auth type with a **clean environment** (`env -i`) passing only the vars for that flow:

```bash
# OAuth M2M
env -i PATH=$PATH HOME=$HOME \
  DATABRICKS_HOST=$DATABRICKS_HOST \
  DATABRICKS_CLIENT_ID=$DATABRICKS_CLIENT_ID \
  DATABRICKS_CLIENT_SECRET=$DATABRICKS_CLIENT_SECRET \
  ./your_binary

# PAT
env -i PATH=$PATH HOME=$HOME \
  DATABRICKS_HOST=$DATABRICKS_HOST \
  DATABRICKS_TOKEN=$DATABRICKS_TOKEN \
  ./your_binary

# U2M Custom OAuth
env -i PATH=$PATH HOME=$HOME DISPLAY=$DISPLAY USER=$USER \
  DATABRICKS_HOST=$DATABRICKS_HOST \
  DATABRICKS_U2M_CLIENT_ID=$DATABRICKS_U2M_CLIENT_ID \
  ./your_binary
```

---

## Connection Factory Pattern

```go
package databricks

import (
    "database/sql"
    "fmt"

    "github.com/databricks/databricks-sdk-go"
    "github.com/databricks/databricks-sql-go/auth/oauth/m2m"
    "github.com/databricks/databricks-sql-go/auth/oauth/u2m"
    dbsql "github.com/databricks/databricks-sql-go"
    "github.com/databricks/databricks-sdk-go/useragent"
    "time"
)

type AuthType string

const (
    AuthTypePAT        AuthType = "pat"
    AuthTypeOAuthM2M   AuthType = "oauth_m2m"
    AuthTypeU2MBrowser AuthType = "u2m_browser"
    AuthTypeU2MToken   AuthType = "u2m_token_env"
    AuthTypeAzureMSI   AuthType = "azure_msi"
)

type Credentials struct {
    Token        string
    ClientID     string
    ClientSecret string
}

type ConnectionFactory struct {
    Host     string
    HTTPPath string
    ISV      string
    Product  string
    Version  string
}

func NewConnectionFactory(host, httpPath, isv, product, version string) *ConnectionFactory {
    useragent.WithPartner(isv)
    useragent.WithProduct(product, version)

    return &ConnectionFactory{
        Host: host, HTTPPath: httpPath,
        ISV: isv, Product: product, Version: version,
    }
}

func (f *ConnectionFactory) GetSDKClient(authType AuthType, creds Credentials) (*databricks.WorkspaceClient, error) {
    config := &databricks.Config{Host: f.Host}

    switch authType {
    case AuthTypePAT, AuthTypeU2MToken:
        config.Token = creds.Token
    case AuthTypeOAuthM2M:
        config.ClientID = creds.ClientID
        config.ClientSecret = creds.ClientSecret
        // If you need to FORCE M2M (e.g. override ~/.databrickscfg DEFAULT profile),
        // add: config.AuthType = "oauth-m2m"  ← hyphen, NOT underscore
        // The Go constant AuthTypeOAuthM2M = "oauth_m2m" (underscore) is NOT the
        // same as the SDK runtime wire value "oauth-m2m" (hyphen). Using the
        // constant string value will cause: "auth type not found".
    case AuthTypeAzureMSI:
        config.AzureUseMSI = true
        if creds.ClientID != "" {
            config.AzureClientID = creds.ClientID
        }
    default:
        return nil, fmt.Errorf("unknown auth type: %s", authType)
    }

    return databricks.NewWorkspaceClient(config)
}

func (f *ConnectionFactory) GetSQLDB(authType AuthType, creds Credentials) (*sql.DB, error) {
    ua := fmt.Sprintf("%s_%s/%s", f.ISV, f.Product, f.Version)
    host := f.Host

    switch authType {
    case AuthTypePAT, AuthTypeU2MToken:
        connector, err := dbsql.NewConnector(
            dbsql.WithServerHostname(host), dbsql.WithPort(443),
            dbsql.WithHTTPPath(f.HTTPPath),
            dbsql.WithAccessToken(creds.Token),
            dbsql.WithUserAgentEntry(ua),
        )
        if err != nil { return nil, err }
        return sql.OpenDB(connector), nil

    case AuthTypeOAuthM2M:
        auth := m2m.NewAuthenticator(creds.ClientID, creds.ClientSecret, host)
        connector, err := dbsql.NewConnector(
            dbsql.WithServerHostname(host), dbsql.WithPort(443),
            dbsql.WithHTTPPath(f.HTTPPath),
            dbsql.WithAuthenticator(auth),
            dbsql.WithUserAgentEntry(ua),
        )
        if err != nil { return nil, err }
        return sql.OpenDB(connector), nil

    case AuthTypeU2MBrowser:
        auth, err := u2m.NewAuthenticator(host, 2*time.Minute)
        if err != nil { return nil, err }
        connector, err := dbsql.NewConnector(
            dbsql.WithServerHostname(host), dbsql.WithPort(443),
            dbsql.WithHTTPPath(f.HTTPPath),
            dbsql.WithAuthenticator(auth),
            dbsql.WithUserAgentEntry(ua),
        )
        if err != nil { return nil, err }
        return sql.OpenDB(connector), nil

    default:
        return nil, fmt.Errorf("unsupported auth type for SQL: %s", authType)
    }
}
```

---

## Authentication Method Comparison

| Method | Production Ready | Secrets Required | Auto-Refresh | Browser | Use Case |
|--------|-----------------|------------------|--------------|---------|----------|
| PAT | No | Yes (token) | No | No | Testing only |
| OAuth M2M | **Yes** | Yes (secret) | Yes | No | Automated/service |
| U2M browser | **Yes** | No | Yes (driver) | Yes | Interactive tools |
| U2M custom OAuth app | **Yes** | Optional (client_secret) | No | Yes | ISV custom apps |
| U2M token-env | **Yes** | No (token) | No | No | Hosted apps, pass-through |
| Azure MSI | **Yes** | No | Yes | No | Azure workloads |

---

## Troubleshooting

### Common Errors

| Error | Cause | Solution |
|-------|-------|----------|
| `dial tcp: connection refused` | Network/host issues | Verify host URL is correct and reachable |
| `401 Unauthorized` | Invalid credentials | Check token/secret; verify PAT hasn't expired |
| `403 Forbidden` | Missing permissions | Grant access to resources; for M2M ensure SP has permissions |
| `x509: certificate` | SSL issues | Check CA certificates; verify TLS configuration |
| `context deadline exceeded` | Timeout | Increase timeout or check network connectivity |
| `more than one authorization method configured` | Multiple auth env vars set | Use `env -i` to run with only the vars for one auth type |
| `PERMISSION_DENIED` for M2M on warehouse | SP lacks warehouse permission | Grant `CAN_USE` on the SQL warehouse to the service principal |

### OAuth-Specific Errors

| Error | Cause | Solution |
|-------|-------|----------|
| `OAuth application not available` | Account not enabled | Enable OAuth in Databricks account console |
| `redirect_uri mismatch` | URI not registered | Add redirect URI in Settings → App connections → Redirect URIs |
| `invalid_client` | Wrong client ID/secret | Verify credentials match registered OAuth app |
| `invalid_grant` | Auth code expired/reused | Auth codes are single-use; restart the OAuth flow |

### U2M Browser Flow Issues

| Symptom | Cause | Solution |
|---------|-------|----------|
| U2M browser doesn't open | Missing env vars | Pass `DISPLAY`, `HOME`, `USER` to subprocess |
| "localhost refused to connect" in browser | Stale browser tab | **Normal behavior** if auth succeeded; local server shuts down after token exchange. Check terminal for success message. |
| Port 8040 in use | Another process | Set custom `DATABRICKS_REDIRECT_URI=http://localhost:8050/callback` |
| Browser opens but hangs | Workspace login issues | Check workspace authentication settings; try incognito window |

### Environment Variable Conflicts

**Critical:** Do NOT use `DATABRICKS_AUTH_TYPE` as your app-level auth selector. The Databricks SDK for Go reads this internally and expects its own values (`pat`, `oauth-m2m`, etc.).

**Solution:** Use `APP_AUTH_TYPE` for your multi-auth example and always run tests with `env -i`:

```bash
# Example: Clean environment for OAuth M2M test
env -i PATH=$PATH HOME=$HOME \
  DATABRICKS_HOST=$DATABRICKS_HOST \
  DATABRICKS_CLIENT_ID=$DATABRICKS_CLIENT_ID \
  DATABRICKS_CLIENT_SECRET=$DATABRICKS_CLIENT_SECRET \
  APP_AUTH_TYPE=oauth_m2m \
  ./go_sdk_all_auth
```

---

## Environment Variables Reference

| Variable | Description | Used by |
|----------|-------------|---------|
| `DATABRICKS_HOST` | Workspace URL | All |
| `DATABRICKS_TOKEN` | Personal access token | PAT, U2M token-env fallback |
| `DATABRICKS_ACCESS_TOKEN` | Pre-obtained OAuth token | U2M token-env (preferred) |
| `DATABRICKS_CLIENT_ID` | Service Principal UUID | OAuth M2M |
| `DATABRICKS_CLIENT_SECRET` | OAuth secret | OAuth M2M |
| `DATABRICKS_U2M_CLIENT_ID` | Custom OAuth app client ID | U2M custom OAuth app (PKCE) |
| `DATABRICKS_U2M_CLIENT_SECRET` | Custom OAuth app secret | U2M custom OAuth app (optional, if confidential) |
| `DATABRICKS_REDIRECT_URI` | OAuth redirect URI | U2M custom OAuth app (default `http://localhost:8040/callback`) |
| `DATABRICKS_HTTP_PATH` | SQL Warehouse HTTP path | SQL Driver only |
| `DATABRICKS_CONFIG_PROFILE` | Profile from ~/.databrickscfg | SDK auto-discovery |
| `ARM_USE_MSI` | Use Azure Managed Identity | Azure |
| `ARM_CLIENT_ID` | Azure client ID | Azure (user-assigned MSI) |
| `APP_AUTH_TYPE` | Databricks SDK for Go all_auth selector | `go_all_auth_example.go` (SDK) |
| `DATABRICKS_AUTH_TYPE` | Databricks SQL Driver for Go all_auth selector | `go_all_auth_example.go` (SQL Driver) |

---

## Auth Isolation

Use `env -i` to ensure each authentication method is tested in isolation without interference from other environment variables:

### PAT Test

```bash
env -i PATH=$PATH HOME=$HOME \
  DATABRICKS_HOST=$DATABRICKS_HOST \
  DATABRICKS_TOKEN=$DATABRICKS_TOKEN \
  DATABRICKS_HTTP_PATH=$DATABRICKS_HTTP_PATH \
  ./your_go_binary
```

### OAuth M2M Test

```bash
env -i PATH=$PATH HOME=$HOME \
  DATABRICKS_HOST=$DATABRICKS_HOST \
  DATABRICKS_CLIENT_ID=$DATABRICKS_CLIENT_ID \
  DATABRICKS_CLIENT_SECRET=$DATABRICKS_CLIENT_SECRET \
  DATABRICKS_HTTP_PATH=$DATABRICKS_HTTP_PATH \
  ./your_go_binary
```

### U2M Custom OAuth App Test

```bash
env -i PATH=$PATH HOME=$HOME USER=$USER DISPLAY=$DISPLAY \
  DATABRICKS_HOST=$DATABRICKS_HOST \
  DATABRICKS_U2M_CLIENT_ID=$DATABRICKS_U2M_CLIENT_ID \
  DATABRICKS_HTTP_PATH=$DATABRICKS_HTTP_PATH \
  ./your_go_binary
```

**Note:** U2M requires `DISPLAY`, `HOME`, `USER` for browser launching.

### U2M Token-Env Test

```bash
env -i PATH=$PATH HOME=$HOME \
  DATABRICKS_HOST=$DATABRICKS_HOST \
  DATABRICKS_ACCESS_TOKEN=$DATABRICKS_ACCESS_TOKEN \
  DATABRICKS_HTTP_PATH=$DATABRICKS_HTTP_PATH \
  ./your_go_binary
```

---

## Error Handling Patterns

### Go SDK Error Classification

```go
import (
    "errors"
    "github.com/databricks/databricks-sdk-go/apierr"
)

func classifyError(err error) (string, bool) {
    var apiErr *apierr.APIError
    if errors.As(err, &apiErr) {
        switch apiErr.StatusCode {
        case 401:
            return "AUTHENTICATION_ERROR", false // Do not retry
        case 403:
            return "PERMISSION_DENIED", false
        case 404:
            return "NOT_FOUND", false
        case 429:
            return "RATE_LIMITED", true // Retry with backoff
        case 500, 502, 503, 504:
            return "SERVER_ERROR", true // Retry
        default:
            return "UNKNOWN_ERROR", false
        }
    }
    return "NETWORK_ERROR", true // Retry network errors
}
```

### SQL Driver Error Classification

```go
func classifySQLError(err error) (category string, retryable bool, msg string) {
    errStr := err.Error()
    
    switch {
    case strings.Contains(errStr, "401") || strings.Contains(errStr, "Unauthorized"):
        return "AUTHENTICATION_ERROR", false, "Check credentials"
    case strings.Contains(errStr, "403") || strings.Contains(errStr, "Forbidden"):
        return "PERMISSION_DENIED", false, "Check user/SP permissions"
    case strings.Contains(errStr, "404"):
        return "NOT_FOUND", false, "Check warehouse path"
    case strings.Contains(errStr, "429"):
        return "RATE_LIMITED", true, "Retry with exponential backoff"
    case strings.Contains(errStr, "WAREHOUSE_NOT_RUNNING"):
        return "WAREHOUSE_UNAVAILABLE", true, "Wait for warehouse startup"
    case strings.Contains(errStr, "timeout") || strings.Contains(errStr, "deadline"):
        return "TIMEOUT", true, "Increase timeout or check query"
    case strings.Contains(errStr, "connection refused"):
        return "NETWORK_ERROR", true, "Check connectivity"
    default:
        return "UNKNOWN_ERROR", false, errStr
    }
}
```

### Retry with Exponential Backoff

```go
import (
    "math"
    "math/rand"
    "time"
)

func retryWithBackoff(maxRetries int, operation func() error) error {
    var lastErr error
    for attempt := 0; attempt <= maxRetries; attempt++ {
        err := operation()
        if err == nil {
            return nil
        }
        
        _, retryable := classifyError(err)
        if !retryable {
            return err
        }
        
        lastErr = err
        if attempt < maxRetries {
            backoff := time.Duration(math.Pow(2, float64(attempt))) * time.Second
            jitter := time.Duration(rand.Intn(1000)) * time.Millisecond
            time.Sleep(backoff + jitter)
        }
    }
    return lastErr
}
```

---

## Validation Query

Use this query to verify authentication and User-Agent:

```sql
SELECT event_time, user_agent, action_name, request_params
FROM system.access.audit
WHERE event_time > current_timestamp() - INTERVAL 1 HOUR
  AND lower(user_agent) LIKE '%yourcompany%'
ORDER BY event_time DESC
LIMIT 10;
```

### SQL Driver Validation

```go
func validateConnection(db *sql.DB) error {
    var result int
    err := db.QueryRow("SELECT 1").Scan(&result)
    if err != nil {
        return fmt.Errorf("connection validation failed: %w", err)
    }
    if result != 1 {
        return fmt.Errorf("unexpected result: %d", result)
    }
    return nil
}
```

### SDK Validation

```go
func validateSDKConnection(client *databricks.WorkspaceClient) error {
    ctx := context.Background()
    me, err := client.CurrentUser.Me(ctx)
    if err != nil {
        return fmt.Errorf("SDK connection validation failed: %w", err)
    }
    fmt.Printf("Connected as: %s\n", me.UserName)
    return nil
}
```

---

## PKCE Flow with Timeout

For custom OAuth app PKCE implementations, always include a timeout for the browser auth flow:

```go
import (
    "context"
    "time"
)

func authenticateWithTimeout(timeout time.Duration) (string, error) {
    ctx, cancel := context.WithTimeout(context.Background(), timeout)
    defer cancel()
    
    tokenChan := make(chan string, 1)
    errChan := make(chan error, 1)
    
    go func() {
        token, err := performPKCEFlow()
        if err != nil {
            errChan <- err
            return
        }
        tokenChan <- token
    }()
    
    select {
    case token := <-tokenChan:
        return token, nil
    case err := <-errChan:
        return "", err
    case <-ctx.Done():
        return "", fmt.Errorf("authentication timed out after %v", timeout)
    }
}
```

---

## Key Differences: SDK vs SQL Driver

| Aspect | Databricks SDK for Go | Databricks SQL Driver for Go |
|--------|----------------------|------------------------------|
| **Import** | `github.com/databricks/databricks-sdk-go` | `github.com/databricks/databricks-sql-go` |
| **Host Format** | Include `https://` | Bare hostname only |
| **SQL Warehouse** | Not required | Required (`DATABRICKS_HTTP_PATH`) |
| **User-Agent** | `useragent.WithPartner()`, `useragent.WithProduct()` | `WithUserAgentEntry()` |
| **M2M Auth** | `ClientID` + `ClientSecret` in Config | `WithClientCredentials()` |
| **Token Auth** | `Token` in Config | `WithAccessToken()` |
| **Use Case** | REST APIs (UC, Jobs, Clusters) | SQL queries via warehouse |
