# Java SDK (databricks-sdk-java) Authentication Patterns

PWAF-compliant authentication patterns for the **Databricks SDK for Java** (`databricks-sdk-java`). Use for workspace management, Jobs, Unity Catalog, and REST-style API access — no JDBC driver or SQL warehouse needed. Reference: [PWAF SDKs telemetry](https://databrickslabs.github.io/partner-architecture/isv-partners/telemetry-attribution/sdks).

**Package:** Maven `com.databricks:databricks-sdk-java:0.54.0` (or later). [Docs](https://docs.databricks.com/aws/en/dev-tools/sdk-java)

---

## PWAF Documentation Links

| Resource | URL |
|----------|-----|
| **PWAF Home** | https://databrickslabs.github.io/partner-architecture/ |
| **Authentication Best Practices** | https://databrickslabs.github.io/partner-architecture/isv-partners/lakehouse-patterns/access-auth/ |
| **OAuth M2M Guide** | https://databrickslabs.github.io/partner-architecture/isv-partners/lakehouse-patterns/access-auth/oauth-m2m |
| **OAuth U2M Guide** | https://databrickslabs.github.io/partner-architecture/isv-partners/lakehouse-patterns/access-auth/oauth-u2m |
| **User-Agent (SDKs)** | https://databrickslabs.github.io/partner-architecture/isv-partners/telemetry-attribution/sdks |

---

## Authentication Decision Guide

```
Which authentication method to use?

Production / automated workloads?
  → OAuth M2M (client credentials)  ✅ RECOMMENDED

User-interactive flows (ISV custom app)?
  → U2M Custom OAuth App (external-browser)  ✅ SUPPORTED

Already have an OAuth access token?
  → U2M Token-Env  ✅ SUPPORTED

Local development/testing only?
  → PAT (Personal Access Token)  ⚠️ LIMITED
```

---

## Authentication Comparison

| Method | PWAF Status | Auto Token Refresh | Browser Required | Use Case |
|--------|-------------|-------------------|------------------|----------|
| PAT | ⚠️ Limited | No | No | Testing only |
| OAuth M2M | ✅ Recommended | Yes (SDK handles) | No | Production/automated |
| U2M Custom OAuth | ✅ Supported | No | Yes | Interactive (custom app) |
| U2M Built-in | ✅ Supported | No | Yes | Interactive (built-in app) |
| U2M Token-Env | ✅ Supported | No | No | Headless/CI |

---

## CLIENT_ID Distinction (CRITICAL)

| Variable | Purpose | Value Source | Use Case |
|----------|---------|--------------|----------|
| `DATABRICKS_CLIENT_ID` | M2M Service Principal | Account Console → Service Principals → UUID | Automated/production |
| `DATABRICKS_U2M_CLIENT_ID` | U2M Custom OAuth App | Account Console → Settings → App connections → Client ID | User-interactive |

**Never mix these.** M2M uses `client_id + client_secret` for server-to-server auth. U2M custom OAuth uses a registered app for user login.

---

## Auth Mapping (DatabricksConfig)

| Auth Method | DatabricksConfig Fields |
|-------------|------------------------|
| PAT | `setHost()`, `setToken()` |
| OAuth M2M | `setHost()`, `setClientId()`, `setClientSecret()` |
| U2M Built-in | `setHost()`, `setAuthType("external-browser")` |
| U2M Custom OAuth | `setHost()`, `setAuthType("external-browser")`, `setClientId()` |
| Token-Env | `setHost()`, `setToken(accessToken)` (pre-obtained OAuth token) |

---

## Critical: DatabricksConfig and auth isolation

- **DatabricksConfig:** Use `new DatabricksConfig().setHost(...).setToken(...)` (PAT) or `.setClientId(...).setClientSecret(...)` (M2M). The SDK auto-detects the auth method from the fields you set.
- **Auth isolation:** Do not set both `DATABRICKS_TOKEN` and `DATABRICKS_CLIENT_ID`/`DATABRICKS_CLIENT_SECRET` in the same environment. The SDK errors with "more than one authorization method configured: oauth and pat". Run with `env -i` per auth type.
- **DATABRICKS_AUTH_TYPE env var:** The Java SDK reads `DATABRICKS_AUTH_TYPE` from the environment internally. If your app uses a custom env var to select auth mode, **do not name it `DATABRICKS_AUTH_TYPE`** — use a different name (e.g. `APP_AUTH_TYPE`) to avoid conflicts.

---

## User-Agent (required per PWAF)

Per [PWAF SDKs telemetry](https://databrickslabs.github.io/partner-architecture/isv-partners/telemetry-attribution/sdks), use `UserAgent.withProduct()` and `UserAgent.withPartner()` from `com.databricks.sdk.core.UserAgent`. These are **static/global** registrations — call once before creating `WorkspaceClient`.

```java
import com.databricks.sdk.core.UserAgent;

// Call ONCE, before creating any WorkspaceClient
UserAgent.withProduct("<product-name>", "<product-version>");
UserAgent.withPartner("<isv-name>");
```

- `withPartner()` identifies the ISV or integration owner
- `withProduct()` specifies the product name and version (version must follow SemVer)
- The SDK auto-appends `databricks-sdk-java/<version>` alongside your entries

**Java SDK vs JDBC:**
- **Java SDK:** Uses `UserAgent.withProduct()` / `UserAgent.withPartner()` (static methods)
- **JDBC driver:** Uses `UserAgentEntry` property on connection URL/properties (different API)

---

## Auth Type 1: Personal Access Token (PAT)

**Use case:** Testing, development. **Status:** Limited – not sufficient alone for PWAF validation.

```java
import com.databricks.sdk.WorkspaceClient;
import com.databricks.sdk.core.DatabricksConfig;
import com.databricks.sdk.core.UserAgent;
import com.databricks.sdk.service.catalog.TableInfo;

// Register telemetry (once)
UserAgent.withProduct("YourProduct", "1.0.0");
UserAgent.withPartner("YourCompany");

// PAT: host + token only
DatabricksConfig config = new DatabricksConfig()
        .setHost("https://<host>")
        .setToken("<personal-access-token>");

WorkspaceClient client = new WorkspaceClient(config);

// Example: Unity Catalog Tables API (no SQL warehouse needed)
TableInfo table = client.tables().get("samples.nyctaxi.trips");
System.out.println("Columns: " + table.getColumns().size());
```

**Required env vars:** `DATABRICKS_HOST`, `DATABRICKS_TOKEN`.

---

## Auth Type 2: OAuth M2M (Client Credentials)

**Use case:** Automated jobs, service-to-service, production. **Status:** Recommended for production.

```java
import com.databricks.sdk.WorkspaceClient;
import com.databricks.sdk.core.DatabricksConfig;
import com.databricks.sdk.core.UserAgent;

// Register telemetry (once)
UserAgent.withProduct("YourProduct", "1.0.0");
UserAgent.withPartner("YourCompany");

// M2M: host + clientId + clientSecret. SDK handles token fetch + auto-refresh.
DatabricksConfig config = new DatabricksConfig()
        .setHost("https://<host>")
        .setClientId("<service-principal-uuid>")
        .setClientSecret("<oauth-secret>");

WorkspaceClient client = new WorkspaceClient(config);
```

**How it works:**
1. SDK POSTs to `https://<host>/oidc/v1/token` with `grant_type=client_credentials` and your client ID + secret.
2. Receives `access_token` (and expiry).
3. Attaches the token as `Authorization: Bearer <token>` on every REST call.
4. Refreshes automatically before expiry.

**Required env vars:** `DATABRICKS_HOST`, `DATABRICKS_CLIENT_ID`, `DATABRICKS_CLIENT_SECRET`.

**Redirect URL:** Not applicable. M2M uses client credentials (server-to-server); no browser, no redirect.

---

## Host normalization

The Java SDK accepts both `https://myworkspace.cloud.databricks.com` and `myworkspace.cloud.databricks.com`. Being explicit with `https://` is recommended to avoid ambiguity.

```java
private static String ensureScheme(String host) {
    if (!host.startsWith("https://") && !host.startsWith("http://")) {
        return "https://" + host;
    }
    return host;
}
```

---

## Environment variables reference

| Variable | Description |
|----------|-------------|
| `DATABRICKS_HOST` | Workspace URL |
| `DATABRICKS_TOKEN` | Personal access token (PAT) |
| `DATABRICKS_CLIENT_ID` | Service Principal UUID (M2M) |
| `DATABRICKS_CLIENT_SECRET` | OAuth secret (M2M) |
| `DATABRICKS_CONFIG_PROFILE` | Profile name from ~/.databrickscfg |
| `DATABRICKS_AUTH_TYPE` | Auth type override (SDK-internal; do not use for app-level selection) |

---

## Validation pattern

Use the Unity Catalog Tables API (no SQL warehouse required):

```java
TableInfo table = client.tables().get("samples.nyctaxi.trips");
Collection<ColumnInfo> columns = table.getColumns();
System.out.println("Table schema: " + columns.size() + " column(s)");
for (ColumnInfo col : columns) {
    System.out.println("  - " + col.getName() + " : " + col.getTypeName());
}
```

---

## Maven dependency

```xml
<dependency>
    <groupId>com.databricks</groupId>
    <artifactId>databricks-sdk-java</artifactId>
    <version>0.54.0</version>
</dependency>
```

Pin to specific minor version (SDK is in Beta). Java 11+ required.

---

## Java SDK vs JDBC driver

| | Java SDK (`databricks-sdk-java`) | JDBC Driver (`databricks-jdbc`) |
|---|---|---|
| **Use case** | Workspace APIs, Jobs, UC, REST | SQL queries via warehouse |
| **Compute** | No warehouse needed (REST APIs) | SQL warehouse required (httpPath) |
| **Auth** | `DatabricksConfig` setters | JDBC URL properties (`AuthMech`, `Auth_Flow`) |
| **User-Agent** | `UserAgent.withProduct()` / `withPartner()` | `UserAgentEntry` property |
| **Token mgmt** | SDK auto-handles M2M refresh | Driver auto-handles M2M refresh |
| **Java version** | Java 11+ | Java 11+ (17+ needs `--add-opens` for Arrow) |

Use the **SDK** for non-SQL operations (workspace management, UC metadata, job orchestration). Use **JDBC** for SQL execution on a warehouse.

---

## Troubleshooting

| Error | Cause | Solution |
|-------|-------|----------|
| More than one authorization method configured | Both PAT and M2M env vars set | Use clean env: only vars for one auth type |
| default auth: cannot configure default credentials | Incomplete or conflicting config | Verify host + exactly one auth method's vars are set |
| DATABRICKS_AUTH_TYPE conflict | App-level env var collides with SDK internal | Rename your app's env var (e.g. `APP_AUTH_TYPE`) |
| SLF4J: No SLF4J providers were found | Missing logging dependency | Add `slf4j-simple` or `logback` to pom.xml (optional; SDK works without) |
| Unable to parse response | Host URL misconfigured or private link issue | Verify DATABRICKS_HOST is correct and accessible |

---

## Auth Type 3: OAuth U2M (User-to-Machine)

### U2M with Built-in OAuth App

```java
import com.databricks.sdk.WorkspaceClient;
import com.databricks.sdk.core.DatabricksConfig;
import com.databricks.sdk.core.UserAgent;

UserAgent.withProduct("YourProduct", "1.0.0");
UserAgent.withPartner("YourCompany");

// Built-in OAuth app: no clientId needed
DatabricksConfig config = new DatabricksConfig()
        .setHost("https://<host>")
        .setAuthType("external-browser");

WorkspaceClient client = new WorkspaceClient(config);
// Browser opens for login, SDK waits for callback
```

### U2M with Custom OAuth App

```java
// Custom OAuth app: provide clientId from App connections
DatabricksConfig config = new DatabricksConfig()
        .setHost("https://<host>")
        .setAuthType("external-browser")
        .setClientId("<custom-oauth-app-client-id>");

WorkspaceClient client = new WorkspaceClient(config);
```

### U2M Token Pass-through

```java
// Pre-obtained token (from another auth flow or CLI)
String accessToken = System.getenv("DATABRICKS_ACCESS_TOKEN");

DatabricksConfig config = new DatabricksConfig()
        .setHost("https://<host>")
        .setToken(accessToken);

WorkspaceClient client = new WorkspaceClient(config);
```

---

## Auth Isolation

Use clean environment to test each auth method in isolation:

### PAT Test

```bash
env -i PATH=$PATH HOME=$HOME \
  DATABRICKS_HOST=$DATABRICKS_HOST \
  DATABRICKS_TOKEN=$DATABRICKS_TOKEN \
  mvn exec:java -Dexec.mainClass="YourClass"
```

### OAuth M2M Test

```bash
env -i PATH=$PATH HOME=$HOME \
  DATABRICKS_HOST=$DATABRICKS_HOST \
  DATABRICKS_CLIENT_ID=$DATABRICKS_CLIENT_ID \
  DATABRICKS_CLIENT_SECRET=$DATABRICKS_CLIENT_SECRET \
  mvn exec:java -Dexec.mainClass="YourClass"
```

### U2M Custom OAuth App Test

```bash
env -i PATH=$PATH HOME=$HOME USER=$USER DISPLAY=$DISPLAY \
  DATABRICKS_HOST=$DATABRICKS_HOST \
  DATABRICKS_U2M_CLIENT_ID=$DATABRICKS_U2M_CLIENT_ID \
  mvn exec:java -Dexec.mainClass="YourClass"
```

**Note:** U2M requires `DISPLAY`, `HOME`, `USER` for browser launching.

---

## Redirect URI Reference

| Scenario | Default URI | Notes |
|----------|-------------|-------|
| Built-in OAuth App | `http://localhost:8020` | SDK default |
| Custom OAuth App | `http://localhost:8040/callback` | Must register in App connections |

---

## Error Handling Patterns

```java
import com.databricks.sdk.core.DatabricksException;

public void handleSDKCall() {
    try {
        var result = client.currentUser().me();
    } catch (DatabricksException e) {
        int statusCode = e.getStatusCode();
        String errorCode = e.getErrorCode();
        
        switch (statusCode) {
            case 401:
                System.err.println("AUTH_ERROR: Check credentials");
                break;
            case 403:
                System.err.println("PERMISSION_DENIED: " + errorCode);
                break;
            case 404:
                System.err.println("NOT_FOUND: Resource doesn't exist");
                break;
            case 429:
                System.err.println("RATE_LIMITED: Retry with backoff");
                break;
            case 500: case 502: case 503: case 504:
                System.err.println("SERVER_ERROR: Retry");
                break;
            default:
                System.err.println("Error: " + e.getMessage());
        }
    }
}
```

---

## Retry with Exponential Backoff

```java
import java.util.concurrent.TimeUnit;
import java.util.function.Supplier;

public <T> T retryWithBackoff(Supplier<T> operation, int maxRetries) {
    int attempt = 0;
    while (true) {
        try {
            return operation.get();
        } catch (DatabricksException e) {
            if (!isRetryable(e) || attempt >= maxRetries) {
                throw e;
            }
            long backoff = (long) Math.pow(2, attempt) * 1000;
            try {
                TimeUnit.MILLISECONDS.sleep(backoff + (long)(Math.random() * 1000));
            } catch (InterruptedException ie) {
                Thread.currentThread().interrupt();
                throw e;
            }
            attempt++;
        }
    }
}

private boolean isRetryable(DatabricksException e) {
    int code = e.getStatusCode();
    return code == 429 || code >= 500;
}
```

---

## Multi-Auth Pattern

```java
public WorkspaceClient createClient(String authType) {
    String host = System.getenv("DATABRICKS_HOST");
    DatabricksConfig config = new DatabricksConfig().setHost(host);
    
    switch (authType) {
        case "pat":
            config.setToken(System.getenv("DATABRICKS_TOKEN"));
            break;
        case "oauth_m2m":
            config.setClientId(System.getenv("DATABRICKS_CLIENT_ID"))
                  .setClientSecret(System.getenv("DATABRICKS_CLIENT_SECRET"));
            break;
        case "u2m_browser":
            config.setAuthType("external-browser");
            break;
        case "u2m_custom_oauth":
            config.setAuthType("external-browser")
                  .setClientId(System.getenv("DATABRICKS_U2M_CLIENT_ID"));
            break;
        case "u2m_token_env":
            String token = System.getenv("DATABRICKS_ACCESS_TOKEN");
            if (token == null) token = System.getenv("DATABRICKS_TOKEN");
            config.setToken(token);
            break;
        default:
            throw new IllegalArgumentException("Unknown auth type: " + authType);
    }
    
    return new WorkspaceClient(config);
}
```

---

## U2M Browser Environment Requirements

For U2M browser flows, ensure these environment variables are passed:

```bash
env -i PATH=$PATH HOME=$HOME USER=$USER DISPLAY=$DISPLAY \
  DATABRICKS_HOST=$DATABRICKS_HOST \
  java -jar your-app.jar
```

| Variable | Purpose |
|----------|---------|
| `PATH` | System utilities |
| `HOME` | User home directory |
| `USER` | Current user name |
| `DISPLAY` | X11 display (Linux) |

---

## SDK Workarounds Summary (Java SDK v0.54.0)

| Issue | Workaround |
|-------|------------|
| `external-browser` with custom client_id | Set `setAuthType("external-browser")` AND `setClientId()` |
| U2M token refresh | SDK doesn't auto-refresh; implement manual refresh timer |
| M2M token auto-refresh | Handled automatically by SDK |
| Multiple auth methods conflict | Use `env -i` for isolated testing |

---

## Implementation Learnings

1. **UserAgent is global**: Call `UserAgent.withProduct()` and `UserAgent.withPartner()` once before creating any client
2. **Config is immutable after client creation**: Create new `WorkspaceClient` for different auth
3. **M2M is fire-and-forget**: SDK handles token lifecycle automatically
4. **U2M requires browser**: Ensure `DISPLAY` env var for headless environments
5. **Host normalization**: SDK accepts both `https://host` and `host`, but be explicit
