# JDBC Authentication Patterns

Complete code examples for each authentication type using the **Databricks OSS JDBC Driver** (v3+).

**Driver:** Use `com.databricks:databricks-jdbc:3.1.1` (or later 3.x) from Maven Central. [Databricks JDBC OSS](https://docs.databricks.com/en/integrations/jdbc-oss/).  
**Java 17+:** The OSS driver uses Arrow; add JVM flag: `--add-opens=java.base/java.nio=ALL-UNNAMED` (e.g. via `MAVEN_OPTS` or exec plugin `jvmArguments`).

**U2M (OSS v3):** Three patterns are supported, all using **Auth_Flow=0** (token pass-through) on the JDBC side:
1. **SDK external-browser (built-in app):** Use `DatabricksConfig` with `authType="external-browser"` (no client_id) to get a token, then pass it to JDBC via `Auth_Flow=0, Auth_AccessToken`. Redirect URI: `http://localhost:8020`.
2. **SDK external-browser (custom OAuth app):** Same SDK approach but with custom `clientId` from App connections. Redirect URI: configurable (e.g. `http://localhost:8040/callback`).
3. **Token pass-through:** Pre-obtained token (from CLI, hosted callback, refresh) → JDBC `Auth_Flow=0, Auth_AccessToken`. No browser.

**Note:** The JDBC driver's native `Auth_Flow=2` exists but uses a hardcoded redirect port (8020) and its own built-in OAuth app. It does NOT support custom OAuth apps or custom redirect URIs. For ISV integrations, use the SDK-based approach instead.

---

## PWAF Documentation Links

| Resource | URL |
|----------|-----|
| **PWAF Home** | https://databrickslabs.github.io/partner-architecture/ |
| **Authentication Best Practices** | https://databrickslabs.github.io/partner-architecture/isv-partners/lakehouse-patterns/access-auth/ |
| **OAuth M2M Guide** | https://databrickslabs.github.io/partner-architecture/isv-partners/lakehouse-patterns/access-auth/oauth-m2m |
| **OAuth U2M Guide** | https://databrickslabs.github.io/partner-architecture/isv-partners/lakehouse-patterns/access-auth/oauth-u2m |
| **User-Agent (SQL Drivers)** | https://databrickslabs.github.io/partner-architecture/isv-partners/telemetry-attribution/sql-drivers |

---

## Authentication Decision Guide

```
Which authentication method to use?

Production / automated workloads?
  → OAuth M2M (Auth_Flow=1)  ✅ RECOMMENDED

User-interactive flows (ISV custom app)?
  → SDK external-browser + Auth_Flow=0  ✅ SUPPORTED

Already have an OAuth access token?
  → Auth_Flow=0 (Token pass-through)  ✅ SUPPORTED

Local development/testing only?
  → PAT (AuthMech=3)  ⚠️ LIMITED
```

---

## Authentication Comparison

| Method | PWAF Status | Auto Token Refresh | Browser Required | Use Case |
|--------|-------------|-------------------|------------------|----------|
| PAT | ⚠️ Limited | No | No | Testing only |
| OAuth M2M | ✅ Recommended | Yes (driver handles) | No | Production/automated |
| U2M SDK Browser | ✅ Supported | Yes (SDK cache) | Yes | Interactive (built-in or custom app) |
| U2M Token-Env | ✅ Supported | No | No | Headless/CI |

---

## CLIENT_ID Distinction (CRITICAL)

| Variable | Purpose | Value Source | Use Case |
|----------|---------|--------------|----------|
| `DATABRICKS_CLIENT_ID` | M2M Service Principal | Account Console → Service Principals → UUID | Automated/production |
| `DATABRICKS_U2M_CLIENT_ID` | U2M Custom OAuth App | Account Console → Settings → App connections → Client ID | User-interactive |

**Never mix these.** M2M uses `client_id + client_secret` for server-to-server auth. U2M custom OAuth uses a registered app for user login.

---

## Auth Mapping (JDBC Parameters)

| Auth Method | JDBC Parameters |
|-------------|----------------|
| PAT | `AuthMech=3`, `UID=token`, `PWD=<token>` |
| OAuth M2M | `AuthMech=11`, `Auth_Flow=1`, `Auth_Client_ID=<sp-uuid>`, `Auth_Client_Secret=<secret>` |
| U2M Token Pass-through | `AuthMech=11`, `Auth_Flow=0`, `Auth_AccessToken=<token>` |
| U2M SDK Browser | SDK → token → `AuthMech=11`, `Auth_Flow=0`, `Auth_AccessToken=<sdk-token>` |

---

## Redirect URI Reference

| Scenario | Default URI | Notes |
|----------|-------------|-------|
| SDK Built-in OAuth App | `http://localhost:8020` | SDK default |
| SDK Custom OAuth App | `http://localhost:8040/callback` | Must register in App connections |
| JDBC Auth_Flow=2 | `http://localhost:8020` | Fixed, not configurable |

---

## Common Connection Fields

All authentication types require these base fields:

| Field | Description | Example |
|-------|-------------|---------|
| `serverHostname` | Databricks workspace URL | `myworkspace.cloud.databricks.com` |
| `httpPath` | SQL Warehouse or cluster path | `/sql/1.0/warehouses/abc123` |
| `port` | Connection port | `443` |
| `SSL` | Enable SSL | `1` |
| `UserAgentEntry` | Partner telemetry (required) | `YourCompany_Product/1.0` |

---

## User-Agent (Required per PWAF)

Partner telemetry via `UserAgentEntry` is **mandatory** for all PWAF-validated integrations. Reference: [PWAF SQL Drivers telemetry](https://databrickslabs.github.io/partner-architecture/isv-partners/telemetry-attribution/sql-drivers).

### Format

```
<isv-name>_<product-name>/<product-version>
```

**Examples**:
- `AcmePartner_DataConnector/2.1.0`
- `BigCorp_ETLTool/3.5`
- `MyCompany_AnalyticsPlatform/1.0.0-beta`

### Rules

| Rule | Requirement |
|------|-------------|
| **Separator** | Use underscore (`_`) between ISV name and product name |
| **Version delimiter** | Use forward slash (`/`) before version |
| **Consistency** | Same ISV name across all your products |
| **Programmatic** | Set in code, never rely on customer configuration |
| **Non-empty** | Must always have a value |

### Implementation Checklist

- [ ] `UserAgentEntry` set in every connection
- [ ] Format follows `<isv>_<product>/<version>` pattern
- [ ] Set programmatically (not customer-configured)
- [ ] Consistent ISV name across all products
- [ ] Version included for traceability

### Validation

Verify your User-Agent appears in Databricks:

**Option 1: Query History UI**
- Go to SQL → Query History → check the **Source** column

**Option 2: System Tables**
```sql
SELECT event_time, user_agent, action_name
FROM system.access.audit
WHERE event_time > current_timestamp() - INTERVAL 1 HOUR
  AND lower(user_agent) LIKE '%yourcompany%'
ORDER BY event_time DESC;
```

### Common Mistakes

| Mistake | Problem | Fix |
|---------|---------|-----|
| Using space instead of underscore | Inconsistent attribution | `Company_Product` not `Company Product` |
| Customer configures User-Agent | Unreliable tracking | Set in your code |
| Missing entirely | No partner attribution | Always include `UserAgentEntry` |
| Different UA per product | Split attribution | Use consistent ISV name |

---

## Auth Type 1: Personal Access Token (PAT)

**Use case**: Testing, development, legacy integrations  
**Status**: Limited - not sufficient alone for validation

### JDBC URL Format

```
jdbc:databricks://<host>:443;httpPath=<http-path>;AuthMech=3;UID=token;PWD=<token>;UserAgentEntry=<partner-ua>
```

### Java Code

```java
public static Connection connectWithPAT(
        String host,
        String httpPath,
        String token,
        String userAgent
) throws SQLException {
    String url = "jdbc:databricks://" + host + ":443";
    
    Properties props = new Properties();
    props.put("httpPath", httpPath);
    props.put("SSL", "1");
    
    // PAT Authentication
    props.put("AuthMech", "3");
    props.put("UID", "token");
    props.put("PWD", token);
    
    // Partner Telemetry
    props.put("UserAgentEntry", userAgent);
    
    return DriverManager.getConnection(url, props);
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

### JDBC URL Format

```
jdbc:databricks://<host>:443;httpPath=<http-path>;AuthMech=11;Auth_Flow=1;OAuth2ClientId=<client-id>;OAuth2Secret=<secret>;UserAgentEntry=<partner-ua>
```

### Java Code

```java
public static Connection connectWithOAuthM2M(
        String host,
        String httpPath,
        String clientId,
        String clientSecret,
        String userAgent
) throws SQLException {
    String url = "jdbc:databricks://" + host + ":443";
    
    Properties props = new Properties();
    props.put("httpPath", httpPath);
    props.put("SSL", "1");
    
    // OAuth M2M Authentication
    props.put("AuthMech", "11");
    props.put("Auth_Flow", "1");
    props.put("OAuth2ClientId", clientId);
    props.put("OAuth2Secret", clientSecret);
    
    // Partner Telemetry
    props.put("UserAgentEntry", userAgent);
    
    return DriverManager.getConnection(url, props);
}
```

### UI Fields

| Field | Type | Required | Validation |
|-------|------|----------|------------|
| Client ID | Text | Yes | UUID format |
| Client Secret | Password | Yes | Non-empty |

### Prerequisites

1. Create a Service Principal in Databricks
2. Generate OAuth secret for the Service Principal
3. Grant Service Principal access to SQL Warehouse

---

## Auth Type 3: OAuth U2M (Three Flows)

**Use case**: Desktop apps, interactive user sessions, or pre-obtained token pass-through
**Status**: Supported — browser flows require a display; token-env works in headless/CI

All three U2M flows use **Auth_Flow=0 (token pass-through)** on the JDBC side. The difference is how the token is obtained.

### Flow 3a: SDK External-Browser with Built-in App

Uses the Databricks Java SDK's built-in `databricks-cli` OAuth app. No custom app needed.

**JDBC URL Format** (after obtaining token from SDK):

```
jdbc:databricks://<host>:443;httpPath=<http-path>;AuthMech=11;Auth_Flow=0;Auth_AccessToken=<token>;UserAgentEntry=<partner-ua>
```

**Java Code** (token acquisition + JDBC connection):

```java
import com.databricks.sdk.core.DatabricksConfig;
import java.util.Arrays;
import java.util.Map;

public static String getTokenViaExternalBrowser(String host) {
    String normalizedHost = host.startsWith("https://") ? host : "https://" + host;
    
    DatabricksConfig config = new DatabricksConfig()
            .setHost(normalizedHost)
            .setAuthType("external-browser")
            .setScopes(Arrays.asList("all-apis"))        // Required: prevents NPE in TokenCacheUtils
            .setOAuthRedirectUrl("http://localhost:8020"); // Required: Java SDK defaults to :8080 which is not registered
    
    config.resolve();  // Required: initializes internal HTTP client
    Map<String, String> headers = config.authenticate();  // Opens browser
    
    String authHeader = headers.get("Authorization");
    return authHeader.substring("Bearer ".length());
}

public static Connection connectWithU2MExternalBrowser(
        String host, String httpPath, String userAgent
) throws SQLException {
    String token = getTokenViaExternalBrowser(host);
    
    String url = "jdbc:databricks://" + host + ":443";
    Properties props = new Properties();
    props.put("httpPath", httpPath);
    props.put("SSL", "1");
    props.put("AuthMech", "11");
    props.put("Auth_Flow", "0");
    props.put("Auth_AccessToken", token);
    props.put("UserAgentEntry", userAgent);
    
    return DriverManager.getConnection(url, props);
}
```

**Environment:** Do NOT set `DATABRICKS_CLIENT_ID` or `DATABRICKS_CLIENT_SECRET`. Use `env -i` to isolate.

### Flow 3b: SDK External-Browser with Custom OAuth App

Uses the Databricks Java SDK configured with a custom OAuth app's client_id.

**Java Code** (token acquisition):

```java
public static String getTokenViaCustomOAuthApp(
        String host, String clientId, String clientSecret, String redirectUri
) {
    String normalizedHost = host.startsWith("https://") ? host : "https://" + host;
    
    DatabricksConfig config = new DatabricksConfig()
            .setHost(normalizedHost)
            .setAuthType("external-browser")
            .setClientId(clientId)
            .setScopes(Arrays.asList("all-apis"));  // Required: prevents NPE
    
    if (clientSecret != null && !clientSecret.isBlank()) {
        config.setClientSecret(clientSecret);
    }
    if (redirectUri != null && !redirectUri.isBlank()) {
        config.setOAuthRedirectUrl(redirectUri);  // Must match App connections registration
    }
    
    config.resolve();  // Required: initializes HTTP client
    Map<String, String> headers = config.authenticate();  // Opens browser
    
    return headers.get("Authorization").substring("Bearer ".length());
}
```

Then connect with the same `Auth_Flow=0` JDBC URL as Flow 3a.

**Required env:** `DATABRICKS_U2M_CLIENT_ID` (NOT `DATABRICKS_CLIENT_ID`).
**Optional env:** `DATABRICKS_U2M_CLIENT_SECRET`, `DATABRICKS_REDIRECT_URI`.

### Flow 3c: Token Pass-through (Pre-obtained Token)

No SDK needed. Token comes from environment variable.

```java
public static Connection connectWithTokenPassthrough(
        String host, String httpPath, String accessToken, String userAgent
) throws SQLException {
    String url = "jdbc:databricks://" + host + ":443";
    
    Properties props = new Properties();
    props.put("httpPath", httpPath);
    props.put("SSL", "1");
    props.put("AuthMech", "11");
    props.put("Auth_Flow", "0");
    props.put("Auth_AccessToken", accessToken);
    props.put("UserAgentEntry", userAgent);
    
    return DriverManager.getConnection(url, props);
}
```

### UI Fields (for ISV connector UI)

| Field | Type | Required | Applies to | Validation |
|-------|------|----------|-----------|------------|
| Auth Method | Dropdown | Yes | All | `built-in-browser` / `custom-app-browser` / `token` |
| Client ID | Text | Flow 3b only | custom-app | UUID format, from App connections |
| Client Secret | Password | Flow 3b (if confidential) | custom-app | Non-empty |
| Redirect URI | Text | Flow 3b (optional) | custom-app | Valid URL with port |
| Access Token | Password | Flow 3c only | token | Valid JWT, starts with `ey` |

### SDK Workarounds (Java SDK v0.54.0)

| Workaround | Code | Without it |
|-----------|------|------------|
| Set scopes | `.setScopes(Arrays.asList("all-apis"))` | `NullPointerException` at `TokenCacheUtils` |
| Call resolve | `config.resolve()` | `NullPointerException` at `Consent.<init>` |
| Set redirect URL (built-in app) | `.setOAuthRedirectUrl("http://localhost:8020")` | `"redirect_uri not registered"` error |

### Notes

- Browser flows open the default browser for user login
- SDK caches tokens automatically; subsequent calls reuse cached tokens
- Does NOT work with server-based or cloud-based applications (use token-env for those)
- **Redirect URI** must be registered in the Databricks OAuth app (Settings → App connections)
- Use `DATABRICKS_U2M_CLIENT_ID` for custom apps — NOT the M2M `DATABRICKS_CLIENT_ID`

### Legacy: JDBC Driver-Native Browser (Auth_Flow=2)

The JDBC driver has a native browser flow (`Auth_Flow=2`) but it is **not recommended** for ISV integrations:
- Uses the driver's own built-in OAuth app with a hardcoded redirect port (8020).
- Does NOT support custom OAuth apps or custom redirect URIs.
- For custom OAuth apps, use the SDK-based approach (Flows 3a/3b above) and pass the token via `Auth_Flow=0`.

```
jdbc:databricks://<host>:443;httpPath=<http-path>;AuthMech=11;Auth_Flow=2;TokenCachePassPhrase=<passphrase>;EnableTokenCache=0;UserAgentEntry=<partner-ua>
```

---

## Auth Type 4: OAuth Token Pass-through

**Use case**: When you already have an OAuth token (from IdP, CLI, or external source)  
**Status**: Supported

### JDBC URL Format

```
jdbc:databricks://<host>:443;httpPath=<http-path>;AuthMech=11;Auth_Flow=0;Auth_AccessToken=<token>;UserAgentEntry=<partner-ua>
```

### Java Code

```java
public static Connection connectWithOAuthToken(
        String host,
        String httpPath,
        String accessToken,
        String userAgent
) throws SQLException {
    String url = "jdbc:databricks://" + host + ":443";
    
    Properties props = new Properties();
    props.put("httpPath", httpPath);
    props.put("SSL", "1");
    
    // OAuth Token Pass-through
    props.put("AuthMech", "11");
    props.put("Auth_Flow", "0");
    props.put("Auth_AccessToken", accessToken);
    
    // Partner Telemetry
    props.put("UserAgentEntry", userAgent);
    
    return DriverManager.getConnection(url, props);
}
```

### UI Fields

| Field | Type | Required | Validation |
|-------|------|----------|------------|
| Access Token | Password | Yes | Valid JWT format |

### Notes

- Token expires in ~1 hour
- Caller is responsible for token refresh
- Can be used with tokens from Databricks CLI: `databricks auth token`

---

## Connection Factory Pattern

A unified factory for all auth types. Note: U2M browser flows obtain the token via the SDK
before connecting; the factory always uses Auth_Flow=0 for U2M.

```java
import com.databricks.sdk.core.DatabricksConfig;
import java.util.Arrays;
import java.util.Map;

public class DatabricksConnectionFactory {
    
    public enum AuthType {
        PAT, OAUTH_M2M, U2M_BUILTIN_BROWSER, U2M_CUSTOM_APP_BROWSER, U2M_TOKEN
    }
    
    private final String host;
    private final String httpPath;
    private final String userAgent;
    
    public DatabricksConnectionFactory(String host, String httpPath, String userAgent) {
        this.host = host;
        this.httpPath = httpPath;
        this.userAgent = userAgent;
    }
    
    public Connection connect(AuthType authType, Map<String, String> credentials) 
            throws SQLException {
        
        Properties props = new Properties();
        props.put("httpPath", httpPath);
        props.put("SSL", "1");
        props.put("UserAgentEntry", userAgent);
        
        switch (authType) {
            case PAT:
                props.put("AuthMech", "3");
                props.put("UID", "token");
                props.put("PWD", credentials.get("token"));
                break;
                
            case OAUTH_M2M:
                props.put("AuthMech", "11");
                props.put("Auth_Flow", "1");
                props.put("OAuth2ClientId", credentials.get("clientId"));
                props.put("OAuth2Secret", credentials.get("clientSecret"));
                break;
                
            case U2M_BUILTIN_BROWSER: {
                // SDK external-browser with built-in databricks-cli app
                String token = getTokenViaBuiltinApp(host);
                props.put("AuthMech", "11");
                props.put("Auth_Flow", "0");
                props.put("Auth_AccessToken", token);
                break;
            }
            case U2M_CUSTOM_APP_BROWSER: {
                // SDK external-browser with custom OAuth app
                String token = getTokenViaCustomApp(host,
                    credentials.get("clientId"),
                    credentials.get("clientSecret"),
                    credentials.get("redirectUri"));
                props.put("AuthMech", "11");
                props.put("Auth_Flow", "0");
                props.put("Auth_AccessToken", token);
                break;
            }
            case U2M_TOKEN:
                // Pre-obtained token
                props.put("AuthMech", "11");
                props.put("Auth_Flow", "0");
                props.put("Auth_AccessToken", credentials.get("accessToken"));
                break;
        }
        
        String url = "jdbc:databricks://" + host + ":443";
        return DriverManager.getConnection(url, props);
    }
    
    private static String getTokenViaBuiltinApp(String host) {
        String h = host.startsWith("https://") ? host : "https://" + host;
        DatabricksConfig config = new DatabricksConfig()
                .setHost(h)
                .setAuthType("external-browser")
                .setScopes(Arrays.asList("all-apis"))
                .setOAuthRedirectUrl("http://localhost:8020");
        config.resolve();
        return config.authenticate().get("Authorization").substring("Bearer ".length());
    }
    
    private static String getTokenViaCustomApp(String host, String clientId,
                                                String clientSecret, String redirectUri) {
        String h = host.startsWith("https://") ? host : "https://" + host;
        DatabricksConfig config = new DatabricksConfig()
                .setHost(h)
                .setAuthType("external-browser")
                .setClientId(clientId)
                .setScopes(Arrays.asList("all-apis"));
        if (clientSecret != null && !clientSecret.isBlank()) config.setClientSecret(clientSecret);
        if (redirectUri != null && !redirectUri.isBlank()) config.setOAuthRedirectUrl(redirectUri);
        config.resolve();
        return config.authenticate().get("Authorization").substring("Bearer ".length());
    }
}
```

---

## Authentication Method Comparison

| Method | Production Ready | Secrets Required | Auto-Refresh | Custom OAuth App | Use Case |
|--------|-----------------|------------------|--------------|-----------------|----------|
| PAT | No | Yes (token) | No | N/A | Testing only |
| OAuth M2M | **Yes** | Yes (secret) | Yes (driver) | N/A | Automated/service |
| U2M Built-in Browser | Yes | No | Yes (SDK cache) | No | Interactive dev, demos |
| U2M Custom App Browser | Yes | Optional (secret) | Yes (SDK cache) | **Yes** | ISV desktop apps |
| U2M Token Pass-through | Yes | Yes (token) | No | N/A | Headless/CI, hosted callback |

---

## Troubleshooting

| Error | Cause | Solution |
|-------|-------|----------|
| `Invalid credentials` | Wrong client ID/secret | Verify Service Principal credentials |
| `Access denied` | Missing permissions | Grant SP access to SQL Warehouse |
| `Token expired` | OAuth token TTL exceeded | Re-run browser flow, use refresh_token, or use M2M for long-running jobs |
| `Browser not opening` | U2M in headless env | Use token-env (Auth_Flow=0) or M2M instead |
| `SSL handshake failed` | Certificate issues | Check Java truststore configuration |
| `"OAuth application with client_id not available"` | Using M2M client_id for browser flow | Use `DATABRICKS_U2M_CLIENT_ID` (custom OAuth app) or no client_id (built-in app) |
| `"redirect_uri not registered for OAuth application 'databricks-cli'"` | Java SDK default redirect URI not registered | Set `config.setOAuthRedirectUrl("http://localhost:8020")` |
| `"redirect_uri not registered"` (custom app) | Redirect URI mismatch | Ensure `DATABRICKS_REDIRECT_URI` matches App connections exactly |
| `NullPointerException` at `TokenCacheUtils` | Scopes not set on DatabricksConfig | Add `.setScopes(Arrays.asList("all-apis"))` |
| `NullPointerException` at `Consent.<init>` | HTTP client not initialized | Add `config.resolve()` before `config.authenticate()` |
| `"more than one authorization method configured"` | Multiple auth env vars in environment | Use `env -i` to isolate; only pass required vars |

---

## Environment Variables Reference

| Variable | Description | Used by |
|----------|-------------|---------|
| `DATABRICKS_HOST` | Workspace URL | All |
| `DATABRICKS_HTTP_PATH` | SQL Warehouse path | All JDBC |
| `DATABRICKS_TOKEN` | Personal access token | PAT |
| `DATABRICKS_CLIENT_ID` | Service Principal UUID | OAuth M2M |
| `DATABRICKS_CLIENT_SECRET` | OAuth secret | OAuth M2M |
| `DATABRICKS_U2M_CLIENT_ID` | Custom OAuth app client ID | U2M Custom OAuth |
| `DATABRICKS_U2M_CLIENT_SECRET` | Custom OAuth app secret (optional) | U2M Custom OAuth |
| `DATABRICKS_ACCESS_TOKEN` | Pre-obtained OAuth token | U2M Token-Env |
| `DATABRICKS_REDIRECT_URI` | OAuth redirect URI | U2M Custom OAuth |

---

## Auth Isolation

Use clean environment to test each auth method in isolation:

### PAT Test

```bash
env -i PATH=$PATH HOME=$HOME MAVEN_OPTS="--add-opens=java.base/java.nio=ALL-UNNAMED" \
  DATABRICKS_HOST=$DATABRICKS_HOST \
  DATABRICKS_HTTP_PATH=$DATABRICKS_HTTP_PATH \
  DATABRICKS_TOKEN=$DATABRICKS_TOKEN \
  mvn exec:java -Dexec.mainClass="YourClass"
```

### OAuth M2M Test

```bash
env -i PATH=$PATH HOME=$HOME MAVEN_OPTS="--add-opens=java.base/java.nio=ALL-UNNAMED" \
  DATABRICKS_HOST=$DATABRICKS_HOST \
  DATABRICKS_HTTP_PATH=$DATABRICKS_HTTP_PATH \
  DATABRICKS_CLIENT_ID=$DATABRICKS_CLIENT_ID \
  DATABRICKS_CLIENT_SECRET=$DATABRICKS_CLIENT_SECRET \
  mvn exec:java -Dexec.mainClass="YourClass"
```

### U2M Custom OAuth App Test

```bash
env -i PATH=$PATH HOME=$HOME USER=$USER DISPLAY=$DISPLAY \
  MAVEN_OPTS="--add-opens=java.base/java.nio=ALL-UNNAMED" \
  DATABRICKS_HOST=$DATABRICKS_HOST \
  DATABRICKS_HTTP_PATH=$DATABRICKS_HTTP_PATH \
  DATABRICKS_U2M_CLIENT_ID=$DATABRICKS_U2M_CLIENT_ID \
  mvn exec:java -Dexec.mainClass="YourClass"
```

---

## JDBC URL Parameters Reference

| Parameter | Values | Description |
|-----------|--------|-------------|
| `AuthMech` | `3` (PAT), `11` (OAuth) | Authentication mechanism |
| `Auth_Flow` | `0` (token), `1` (M2M), `2` (browser) | OAuth flow type |
| `Auth_AccessToken` | `<token>` | Pre-obtained access token (Auth_Flow=0) |
| `Auth_Client_ID` | `<uuid>` | Service principal or OAuth app client ID |
| `Auth_Client_Secret` | `<secret>` | OAuth client secret |
| `UID` | `token` | Username for PAT auth |
| `PWD` | `<token>` | Password (token value) for PAT auth |
| `SSL` | `1` | Enable SSL (always 1) |
| `UserAgentEntry` | `Company_Product/1.0.0` | Partner telemetry (required) |

---

## Connection Pooling with HikariCP

```java
import com.zaxxer.hikari.HikariConfig;
import com.zaxxer.hikari.HikariDataSource;

public class JdbcConnectionPool {
    private static HikariDataSource dataSource;

    public static void initialize(String host, String httpPath, 
                                   String clientId, String clientSecret) {
        HikariConfig config = new HikariConfig();
        
        String jdbcUrl = String.format(
            "jdbc:databricks://%s:443;httpPath=%s;" +
            "AuthMech=11;Auth_Flow=1;Auth_Client_ID=%s;Auth_Client_Secret=%s;" +
            "SSL=1;UserAgentEntry=YourCompany_Product/1.0.0",
            host, httpPath, clientId, clientSecret
        );
        
        config.setJdbcUrl(jdbcUrl);
        config.setDriverClassName("com.databricks.client.jdbc.Driver");
        
        // Pool settings
        config.setMaximumPoolSize(10);
        config.setMinimumIdle(2);
        config.setIdleTimeout(300000);      // 5 minutes
        config.setConnectionTimeout(30000); // 30 seconds
        config.setMaxLifetime(1800000);     // 30 minutes
        
        // Validation
        config.setConnectionTestQuery("SELECT 1");
        
        dataSource = new HikariDataSource(config);
    }

    public static Connection getConnection() throws SQLException {
        return dataSource.getConnection();
    }

    public static void shutdown() {
        if (dataSource != null) {
            dataSource.close();
        }
    }
}
```

---

## Error Handling Patterns

```java
import java.sql.SQLException;

public class JdbcErrorHandler {
    
    public static ErrorInfo classifyError(SQLException e) {
        String sqlState = e.getSQLState();
        int errorCode = e.getErrorCode();
        String message = e.getMessage().toLowerCase();
        
        // Authentication errors
        if ("28000".equals(sqlState) || message.contains("unauthorized") || 
            message.contains("invalid credentials")) {
            return new ErrorInfo("AUTHENTICATION_ERROR", false, 
                "Check credentials (token/client_id/client_secret)");
        }
        
        // Permission errors
        if ("42000".equals(sqlState) && message.contains("permission denied")) {
            return new ErrorInfo("PERMISSION_DENIED", false, 
                "Grant user/SP access to resource");
        }
        
        // Resource not found
        if ("42S02".equals(sqlState) || message.contains("not found")) {
            return new ErrorInfo("NOT_FOUND", false, 
                "Check table/schema/catalog names");
        }
        
        // Rate limiting
        if (message.contains("rate limit") || message.contains("429")) {
            return new ErrorInfo("RATE_LIMITED", true, 
                "Retry with exponential backoff");
        }
        
        // Warehouse unavailable
        if (message.contains("warehouse") && 
            (message.contains("not running") || message.contains("starting"))) {
            return new ErrorInfo("WAREHOUSE_UNAVAILABLE", true, 
                "Wait for warehouse startup (~30s)");
        }
        
        // Server errors
        if (message.contains("500") || message.contains("503") || 
            message.contains("internal error")) {
            return new ErrorInfo("SERVER_ERROR", true, "Retry");
        }
        
        // Network/timeout
        if (message.contains("timeout") || message.contains("connection refused")) {
            return new ErrorInfo("NETWORK_ERROR", true, 
                "Check connectivity, increase timeout");
        }
        
        return new ErrorInfo("UNKNOWN_ERROR", false, e.getMessage());
    }
    
    public record ErrorInfo(String category, boolean retryable, String suggestion) {}
}
```

---

## Retry with Exponential Backoff

```java
import java.sql.Connection;
import java.sql.SQLException;
import java.util.concurrent.TimeUnit;
import java.util.function.Supplier;

public class JdbcRetry {
    
    public static <T> T executeWithRetry(Supplier<T> operation, int maxRetries) 
            throws SQLException {
        int attempt = 0;
        SQLException lastException = null;
        
        while (attempt <= maxRetries) {
            try {
                return operation.get();
            } catch (RuntimeException e) {
                if (e.getCause() instanceof SQLException sqlEx) {
                    var errorInfo = JdbcErrorHandler.classifyError(sqlEx);
                    if (!errorInfo.retryable() || attempt >= maxRetries) {
                        throw sqlEx;
                    }
                    lastException = sqlEx;
                    
                    // Exponential backoff with jitter
                    long backoff = (long) Math.pow(2, attempt) * 1000;
                    long jitter = (long) (Math.random() * 1000);
                    try {
                        TimeUnit.MILLISECONDS.sleep(backoff + jitter);
                    } catch (InterruptedException ie) {
                        Thread.currentThread().interrupt();
                        throw sqlEx;
                    }
                    attempt++;
                } else {
                    throw e;
                }
            }
        }
        throw lastException;
    }
}
```

---

## Validation Query

```java
public static void validateConnection(Connection conn) throws SQLException {
    try (var stmt = conn.createStatement();
         var rs = stmt.executeQuery("SELECT 1 AS test")) {
        if (rs.next() && rs.getInt("test") == 1) {
            System.out.println("Connection validated successfully");
        } else {
            throw new SQLException("Validation query returned unexpected result");
        }
    }
}
```

### User-Agent Validation SQL

```sql
SELECT event_time, user_agent, action_name
FROM system.access.audit
WHERE event_time > current_timestamp() - INTERVAL 1 HOUR
  AND lower(user_agent) LIKE '%yourcompany%'
ORDER BY event_time DESC;
```

---

## SQL State Reference

| SQL State | Error Type | Retryable | Action |
|-----------|------------|-----------|--------|
| `08001` | Connection error | Yes | Check host/network |
| `08S01` | Communication link failure | Yes | Retry |
| `28000` | Authentication failed | No | Check credentials |
| `42000` | Syntax error or access violation | No | Fix query/permissions |
| `42S02` | Table not found | No | Check table name |
| `42S22` | Column not found | No | Check column name |
| `HY000` | General error | Depends | Check message |

---

## Maven Dependencies

```xml
<dependencies>
    <dependency>
        <groupId>com.databricks</groupId>
        <artifactId>databricks-jdbc</artifactId>
        <version>3.1.1</version>
    </dependency>
    <!-- For SDK-based U2M flows -->
    <dependency>
        <groupId>com.databricks</groupId>
        <artifactId>databricks-sdk-java</artifactId>
        <version>0.54.0</version>
    </dependency>
    <!-- Connection pooling -->
    <dependency>
        <groupId>com.zaxxer</groupId>
        <artifactId>HikariCP</artifactId>
        <version>5.1.0</version>
    </dependency>
</dependencies>
```

---

## Implementation Learnings

1. **Use Auth_Flow=0 for ISV U2M**: The JDBC driver's Auth_Flow=2 uses a hardcoded redirect and built-in app; use SDK + Auth_Flow=0 for custom OAuth apps
2. **SDK config.resolve() is required**: Call `config.resolve()` before `config.authenticate()` to initialize HTTP client
3. **Set scopes for U2M**: Add `.setScopes(Arrays.asList("all-apis"))` to avoid NullPointerException
4. **Arrow requires JVM flag**: Java 17+ needs `--add-opens=java.base/java.nio=ALL-UNNAMED`
5. **M2M is simpler**: For production, M2M (Auth_Flow=1) is self-contained in the driver with auto-refresh

---

## Key Differences from Databricks SDK for Java

| Aspect | JDBC Driver | Java SDK |
|--------|-------------|----------|
| **Use case** | SQL queries via warehouse | REST APIs (UC, Jobs, Clusters) |
| **Compute** | SQL warehouse required | No warehouse needed |
| **Auth config** | JDBC URL parameters | DatabricksConfig setters |
| **User-Agent** | `UserAgentEntry` property | `UserAgent.withProduct()` / `withPartner()` |
| **M2M refresh** | Driver auto-handles | SDK auto-handles |
| **U2M custom OAuth** | SDK → token → Auth_Flow=0 | `external-browser` + clientId |
| **Java version** | 11+ (17+ needs flag) | 11+ |
