# Node.js Authentication Patterns

Complete authentication patterns for Node.js integrations with Databricks using the **Databricks SQL Driver for Node.js** (`@databricks/sql`).

---

## Quick Reference (read this first — file is long)

This file covers 4 connection patterns. Key facts:

| Pattern | Auth type string | Required env vars | Driver option |
|---------|-----------------|-------------------|---------------|
| PAT | `"pat"` | `DATABRICKS_HOST`, `DATABRICKS_TOKEN` | `token: <token>` |
| OAuth M2M | `"oauth_m2m"` | `DATABRICKS_HOST`, `DATABRICKS_CLIENT_ID`, `DATABRICKS_CLIENT_SECRET` | `authType: ClientCredentials`, `clientId`, `clientSecret` |
| U2M Custom OAuth App | `"u2m_custom_oauth_app"` | `DATABRICKS_HOST`, `DATABRICKS_U2M_CLIENT_ID` | Manual PKCE → `token: <access_token>` |
| U2M Token-Env | `"u2m_token_env"` | `DATABRICKS_HOST`, `DATABRICKS_ACCESS_TOKEN` | `token: <token>` |

**Critical reminders:**
- `DATABRICKS_CLIENT_ID` = M2M service principal UUID. **Never use for U2M custom OAuth app flows** — use `DATABRICKS_U2M_CLIENT_ID` instead.
- Never set `DATABRICKS_AUTH_TYPE` in the environment — the Node.js driver reads it internally. Use `APP_AUTH_TYPE` as your app-level selector.
- Redirect URI default: `http://localhost:8080/callback` — must match what is registered in Databricks App connections.
- Driver connection string: `<host>:443`, `httpPath` is the SQL warehouse HTTP path, `authType: 'token'` for PAT/U2M token flows.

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

## Package

| Package | Use Case | Install | Min Version |
|---------|----------|---------|-------------|
| `@databricks/sql` | SQL queries, data access | `npm install @databricks/sql` | 1.5.0+ (M2M), 1.3.0+ (U2M) |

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
```

---

## Authentication Comparison

| Method | PWAF Status | Auto Token Refresh | Browser Required | Use Case |
|--------|-------------|-------------------|------------------|----------|
| PAT | ⚠️ Limited | No | No | Testing only |
| OAuth M2M | ✅ Recommended | Yes (driver handles) | No | Production/automated |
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

## Token Lifetime Summary

| Token Type | Typical TTL | Refresh Mechanism |
|------------|-------------|-------------------|
| PAT | 90 days (configurable) | Manual regeneration |
| M2M access_token | 1 hour | Driver auto-refreshes |
| U2M access_token | 1 hour | Manual re-auth or refresh_token |

---

## Common Connection Fields

| Field | Description | Example |
|-------|-------------|---------|
| `host` | Databricks workspace hostname (**no scheme**) | `myworkspace.cloud.databricks.com` |
| `path` | SQL Warehouse HTTP path | `/sql/1.0/warehouses/abc123` |

### Host normalization

The `host` field must be the bare hostname without `https://` or trailing path. If your config stores a full URL, strip the scheme:

```javascript
function serverHostname(host) {
  return host.replace('https://', '').replace('http://', '').split('/')[0];
}
```

---

## User-Agent Best Practices (Required)

### Format

```
<isv-name>_<product-name>/<product-version>
```

### Implementation

```javascript
const { DBSQLClient } = require('@databricks/sql');

const client = new DBSQLClient();
const connection = await client.connect({
    host: serverHostname(process.env.DATABRICKS_HOST),
    path: process.env.DATABRICKS_HTTP_PATH,
    token: process.env.DATABRICKS_TOKEN,
    userAgentEntry: 'YourCompany_YourProduct/1.0.0'  // Required for PWAF
});
```

`userAgentEntry` is appended to the HTTP User-Agent header. Required for all partner integrations (PWAF telemetry attribution). This is a coded value (not user-configurable).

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
**Status**: Limited – not sufficient alone for PWAF validation
**Driver version**: Any

### Configuration (environment variables)

| Variable | Required | Description | Where to find |
|----------|----------|-------------|---------------|
| `DATABRICKS_HOST` | Yes | Workspace URL (`https://host` or bare hostname) | Workspace URL bar |
| `DATABRICKS_HTTP_PATH` | Yes | SQL Warehouse HTTP path | SQL Warehouses → Connection details |
| `DATABRICKS_TOKEN` | Yes | Personal access token (starts with `dapi`) | Settings → Developer → Access tokens |

### Connection

```javascript
const { DBSQLClient } = require('@databricks/sql');

async function connectWithPAT() {
    const host = (process.env.DATABRICKS_HOST || '').trim();
    const httpPath = (process.env.DATABRICKS_HTTP_PATH || '').trim();
    const token = (process.env.DATABRICKS_TOKEN || '').trim();

    if (!host || !httpPath || !token) {
        throw new Error('Set DATABRICKS_HOST, DATABRICKS_HTTP_PATH, DATABRICKS_TOKEN');
    }

    const client = new DBSQLClient();
    const connection = await client.connect({
        host: serverHostname(host),
        path: httpPath,
        token: token,
        userAgentEntry: 'YourCompany_YourProduct/1.0.0'
    });

    return { client, connection };
}
```

### Query pattern

```javascript
const { client, connection } = await connectWithPAT();
const session = await connection.openSession();

const queryOperation = await session.executeStatement(
    'DESCRIBE TABLE samples.nyctaxi.trips',
    { runAsync: true, maxRows: 10000 }  // runAsync recommended; maxRows enables direct results
);

const rows = await queryOperation.fetchAll();
await queryOperation.close();

// DESCRIBE returns objects: { col_name, data_type, comment }
// comment can be null for columns without descriptions.
for (const row of rows) {
    console.log(`${row.col_name} | ${row.data_type} | ${row.comment || 'NULL'}`);
}

await session.close();
await client.close();
```

### UI Fields

| Field | Type | Required | Validation |
|-------|------|----------|------------|
| Token | Password | Yes | Non-empty, starts with `dapi` |

---

## Auth Type 2: OAuth M2M (Client Credentials)

**Use case**: Automated jobs, service-to-service, production
**Status**: Recommended for production
**Driver version**: 1.5.0+

### How it works (driver-native)

The driver's built-in OAuth M2M support handles the full client-credentials flow internally:

1. POSTs to `https://<host>/oidc/v1/token` with `grant_type=client_credentials`.
2. Receives `access_token` (and expiry).
3. Attaches the token as a Bearer header on every Thrift request.
4. Refreshes automatically before expiry.

You just provide `authType` + `oauthClientId` + `oauthClientSecret`; the driver does the rest. **No need for a custom token provider, axios, or manual REST calls.**

### Configuration (environment variables)

| Variable | Required | Description | Where to find |
|----------|----------|-------------|---------------|
| `DATABRICKS_HOST` | Yes | Workspace URL | Workspace URL bar |
| `DATABRICKS_HTTP_PATH` | Yes | SQL Warehouse HTTP path | SQL Warehouses → Connection details |
| `DATABRICKS_CLIENT_ID` | Yes | Service principal UUID | Settings → Identity and access → Service principals |
| `DATABRICKS_CLIENT_SECRET` | Yes | OAuth secret for the SP | Same Service principals UI → OAuth secrets |

**Auth isolation:** Do not set `DATABRICKS_TOKEN` in the same environment when testing M2M.

**Redirect URL:** Not applicable. M2M uses client credentials (server-to-server); there is no browser flow and no redirect URL.

### Connection (driver-native M2M – preferred)

```javascript
const { DBSQLClient } = require('@databricks/sql');

async function connectWithOAuthM2M() {
    const host = (process.env.DATABRICKS_HOST || '').trim();
    const httpPath = (process.env.DATABRICKS_HTTP_PATH || '').trim();
    const clientId = (process.env.DATABRICKS_CLIENT_ID || '').trim();
    const clientSecret = (process.env.DATABRICKS_CLIENT_SECRET || '').trim();

    if (!host || !httpPath || !clientId || !clientSecret) {
        throw new Error(
            'Set DATABRICKS_HOST, DATABRICKS_HTTP_PATH, DATABRICKS_CLIENT_ID, DATABRICKS_CLIENT_SECRET'
        );
    }

    const client = new DBSQLClient();

    // authType 'databricks-oauth' + oauthClientId + oauthClientSecret
    // → driver uses M2M (client credentials) flow with auto-refresh.
    const connection = await client.connect({
        host: serverHostname(host),
        path: httpPath,
        authType: 'databricks-oauth',
        oauthClientId: clientId,
        oauthClientSecret: clientSecret,
        userAgentEntry: 'YourCompany_YourProduct/1.0.0'
    });

    return { client, connection };
}
```

### Connection (custom token provider – alternative)

Use this only when you need custom token management (e.g. caching across multiple connections, audit logging, or pre-obtained tokens from a different OAuth server).

```javascript
const { DBSQLClient } = require('@databricks/sql');
const axios = require('axios');

class OAuthM2MProvider {
    constructor(host, clientId, clientSecret) {
        this.host = serverHostname(host);
        this.clientId = clientId;
        this.clientSecret = clientSecret;
        this.token = null;
        this.tokenExpiry = null;
    }

    async getToken() {
        if (this.token && this.tokenExpiry && Date.now() < this.tokenExpiry - 300000) {
            return this.token;
        }
        const tokenUrl = `https://${this.host}/oidc/v1/token`;
        const response = await axios.post(tokenUrl,
            new URLSearchParams({ grant_type: 'client_credentials', scope: 'all-apis' }),
            {
                auth: { username: this.clientId, password: this.clientSecret },
                headers: { 'Content-Type': 'application/x-www-form-urlencoded' }
            }
        );
        this.token = response.data.access_token;
        this.tokenExpiry = Date.now() + (response.data.expires_in * 1000);
        return this.token;
    }
}

// Usage with custom provider
const provider = new OAuthM2MProvider(host, clientId, clientSecret);
const client = new DBSQLClient();
const connection = await client.connect({
    host: serverHostname(host),
    path: httpPath,
    token: await provider.getToken(),  // pre-fetched token
    userAgentEntry: 'YourCompany_YourProduct/1.0.0'
});
```

### UI Fields

| Field | Type | Required | Validation |
|-------|------|----------|------------|
| Client ID | Text | Yes | UUID format |
| Client Secret | Password | Yes | Non-empty |

---

## Auth Type 3: OAuth U2M Custom OAuth App (Recommended for ISVs)

**Use case**: Interactive tools, desktop apps, user sign-in flows
**Status**: ✅ Recommended for ISVs
**Driver version**: Any (uses token pass-through)

### Why Custom OAuth App for ISVs?

For ISV integrations, use a **custom registered OAuth app** instead of the driver's built-in OAuth app:

- **Custom branding** in consent screen (your company name)
- **Audit trail** shows your app name in Databricks logs
- **Scoped permissions** (not full account access)
- **Configurable redirect URIs** for your deployment

### How it works (PKCE flow)

1. Generate PKCE code_verifier and code_challenge.
2. Start local HTTP server on configured port (default: 8040).
3. Open browser to Databricks OIDC authorize endpoint.
4. User authenticates; Databricks redirects with authorization code.
5. Exchange code + code_verifier for access token.
6. Use token with driver's `token` option.

### Configuration (environment variables)

| Variable | Required | Description | Where to find |
|----------|----------|-------------|---------------|
| `DATABRICKS_HOST` | Yes | Workspace URL | Workspace URL bar |
| `DATABRICKS_HTTP_PATH` | Yes | SQL Warehouse HTTP path | SQL Warehouses → Connection details |
| `DATABRICKS_U2M_CLIENT_ID` | Yes | Custom OAuth app client ID | Account Console → Settings → App connections |
| `DATABRICKS_U2M_CLIENT_SECRET` | Yes | Custom OAuth app secret | Same as above |
| `DATABRICKS_REDIRECT_URI` | No | Redirect URI (default: `http://localhost:8040/callback`) | Must match registered URI |

### PKCE Helper Implementation

```javascript
const crypto = require('crypto');
const http = require('http');
const { URL, URLSearchParams } = require('url');
const open = require('open');

const DEFAULT_REDIRECT_URI = 'http://localhost:8040/callback';

function normalizeHost(host) {
  host = host.trim().replace(/\/+$/, '');
  if (!host.startsWith('https://')) host = 'https://' + host;
  return host;
}

async function runPKCEFlow(host, clientId, clientSecret, redirectUri = '', scope = 'all-apis') {
  if (!redirectUri) redirectUri = DEFAULT_REDIRECT_URI;
  host = normalizeHost(host);
  
  // Generate PKCE verifier and challenge
  const verifier = crypto.randomBytes(48).toString('base64url');
  const challenge = crypto.createHash('sha256').update(verifier).digest('base64url');
  const state = crypto.randomBytes(24).toString('base64url');
  
  const redirectUrl = new URL(redirectUri);
  const port = redirectUrl.port || '8040';
  const callbackPath = redirectUrl.pathname || '/callback';
  
  const authParams = new URLSearchParams({
    response_type: 'code',
    client_id: clientId,
    redirect_uri: redirectUri,
    scope: scope,
    code_challenge: challenge,
    code_challenge_method: 'S256',
    state: state,
  });
  const authUrl = `${host}/oidc/v1/authorize?${authParams.toString()}`;
  
  return new Promise((resolve, reject) => {
    const timeout = setTimeout(() => reject(new Error('Auth timeout')), 2 * 60 * 1000);
    
    const server = http.createServer(async (req, res) => {
      const reqUrl = new URL(req.url, `http://${req.headers.host}`);
      if (reqUrl.pathname !== callbackPath) { res.writeHead(404); res.end(); return; }
      
      const code = reqUrl.searchParams.get('code');
      if (!code) { clearTimeout(timeout); server.close(); reject(new Error('No code')); return; }
      
      res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8' });
      res.end('<html><body><h1>Authentication Successful!</h1><p>Close this tab.</p></body></html>');
      clearTimeout(timeout);
      server.close();
      
      // Exchange code for token
      const fetch = (await import('node-fetch')).default;
      const params = new URLSearchParams({
        grant_type: 'authorization_code', code, redirect_uri: redirectUri,
        client_id: clientId, code_verifier: verifier,
      });
      if (clientSecret) params.set('client_secret', clientSecret);
      
      const resp = await fetch(`${host}/oidc/v1/token`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
        body: params.toString(),
      });
      const data = await resp.json();
      if (!data.access_token) reject(new Error(`Token error: ${JSON.stringify(data)}`));
      else resolve(data.access_token);
    });
    
    server.listen(parseInt(port), () => {
      console.log(`Waiting for authentication...`);
      open(authUrl).catch(() => console.log(`Open: ${authUrl}`));
    });
  });
}
```

### Connection with Custom OAuth App

```javascript
const { DBSQLClient } = require('@databricks/sql');

async function connectWithU2MCustomOAuth() {
  const host = process.env.DATABRICKS_HOST;
  const httpPath = process.env.DATABRICKS_HTTP_PATH;
  const clientId = process.env.DATABRICKS_U2M_CLIENT_ID;
  const clientSecret = process.env.DATABRICKS_U2M_CLIENT_SECRET;
  const redirectUri = process.env.DATABRICKS_REDIRECT_URI || DEFAULT_REDIRECT_URI;

  const token = await runPKCEFlow(host, clientId, clientSecret, redirectUri);

  const client = new DBSQLClient();
  const connection = await client.connect({
    host: serverHostname(host),
    path: httpPath,
    token: token,
    userAgentEntry: 'YourCompany_YourProduct/1.0.0'
  });
  return { client, connection };
}
```

**Dependencies:** `npm install open node-fetch`

**Setup:** Create OAuth app in Account Console → Settings → App connections. Add redirect URI `http://localhost:8040/callback`.

---

## Auth Type 4: OAuth U2M (Built-in OAuth App)

**Use case**: Quick testing only
**Status**: ⚠️ Not recommended for ISVs (use Custom OAuth App instead)
**Driver version**: 1.3.0+

### How it works (driver-native)

The driver's built-in U2M uses Databricks' generic OAuth app. **Not recommended for ISVs** because:
- Generic app name in audit logs
- No custom branding
- No scoped permissions

### Configuration (environment variables)

| Variable | Required | Description | Where to find |
|----------|----------|-------------|---------------|
| `DATABRICKS_HOST` | Yes | Workspace URL | Workspace URL bar |
| `DATABRICKS_HTTP_PATH` | Yes | SQL Warehouse HTTP path | SQL Warehouses → Connection details |

**Auth isolation:** Do **NOT** set `DATABRICKS_CLIENT_ID`, `DATABRICKS_CLIENT_SECRET`, or `DATABRICKS_TOKEN` for this flow.

### Configuration (environment variables)

| Variable | Required | Description | Where to find |
|----------|----------|-------------|---------------|
| `DATABRICKS_HOST` | Yes | Workspace URL | Workspace URL bar |
| `DATABRICKS_HTTP_PATH` | Yes | SQL Warehouse HTTP path | SQL Warehouses → Connection details |

**Auth isolation:** Do **NOT** set `DATABRICKS_CLIENT_ID`, `DATABRICKS_CLIENT_SECRET`, or `DATABRICKS_TOKEN` for this flow. The driver uses Databricks' built-in OAuth application. An M2M service principal `client_id` is **not** valid for U2M and will cause authentication errors.

**Redirect URL:** The driver handles the redirect automatically. It starts a local HTTP server on a dynamic localhost port and sets `redirect_uri` in the authorize request. The redirect URL is **NOT** user-configurable — the driver picks an available port. You will see `Listening for OAuth authorization callback at localhost:<port>` in the console.

**Prerequisite:** A browser must be available (the script is run in a GUI environment). In headless environments (CI, SSH), use M2M or PAT instead.

### Connection

```javascript
const { DBSQLClient } = require('@databricks/sql');

async function connectWithOAuthU2M() {
    const host = (process.env.DATABRICKS_HOST || '').trim();
    const httpPath = (process.env.DATABRICKS_HTTP_PATH || '').trim();

    if (!host || !httpPath) {
        throw new Error('Set DATABRICKS_HOST and DATABRICKS_HTTP_PATH');
    }

    const client = new DBSQLClient();

    // authType 'databricks-oauth' WITHOUT oauthClientId/oauthClientSecret
    // → driver uses U2M (authorization code + PKCE) flow with browser sign-in.
    const connection = await client.connect({
        host: serverHostname(host),
        path: httpPath,
        authType: 'databricks-oauth',
        userAgentEntry: 'YourCompany_YourProduct/1.0.0'
    });

    return { client, connection };
}
```

### Key difference: M2M vs U2M

Both use `authType: 'databricks-oauth'`, but:

| | M2M | U2M |
|---|-----|-----|
| `oauthClientId` | Set (SP UUID) | **Not set** |
| `oauthClientSecret` | Set (SP secret) | **Not set** |
| Flow | Client credentials (server-to-server) | Authorization code + PKCE (browser) |
| Browser | Not needed | Required |
| Identity | Service principal | Signed-in user |

### UI Fields

| Field | Type | Required | Validation |
|-------|------|----------|------------|
| *None* | — | — | Browser must be available |

---

## Auth Type 5: OAuth Token Pass-through (U2M Token-Env)

**Use case**: When you already have an OAuth token (e.g., from a hosted callback, refresh exchange, or backend token service)
**Status**: ✅ Supported

### How it works

1. Your application obtains an OAuth access token via an external mechanism (hosted OAuth flow, backend service, etc.)
2. The token is passed to the driver via the `token` option
3. The driver uses this token for authentication without any additional OAuth flow

### Configuration (environment variables)

| Variable | Required | Description |
|----------|----------|-------------|
| `DATABRICKS_HOST` | Yes | Workspace URL |
| `DATABRICKS_HTTP_PATH` | Yes | SQL Warehouse HTTP path |
| `DATABRICKS_ACCESS_TOKEN` | Yes | Pre-obtained OAuth access token |

### Connection

```javascript
const { DBSQLClient } = require('@databricks/sql');

async function connectWithTokenEnv() {
    const host = process.env.DATABRICKS_HOST;
    const httpPath = process.env.DATABRICKS_HTTP_PATH;
    const accessToken = process.env.DATABRICKS_ACCESS_TOKEN || process.env.DATABRICKS_TOKEN;

    if (!host || !httpPath || !accessToken) {
        throw new Error('Set DATABRICKS_HOST, DATABRICKS_HTTP_PATH, DATABRICKS_ACCESS_TOKEN');
    }

    const client = new DBSQLClient();
    const connection = await client.connect({
        host: serverHostname(host),
        path: httpPath,
        token: accessToken,  // Pre-obtained OAuth access token
        userAgentEntry: 'YourCompany_YourProduct/1.0.0'
    });
    return { client, connection };
}
```

**Note:** Token pass-through is useful for:
- **Hosted OAuth callbacks**: Web applications that complete OAuth flow server-side
- **Backend token services**: Centralized token management systems
- **CI/CD pipelines**: Tokens obtained via secure vault or secrets manager

### UI Fields

| Field | Type | Required | Validation |
|-------|------|----------|------------|
| Access Token | Password | Yes | Valid JWT (Bearer token) |

---

## Connection Factory Pattern

```javascript
const { DBSQLClient } = require('@databricks/sql');

const AuthType = {
  PAT: 'pat',
  OAUTH_M2M: 'oauth_m2m',
  U2M_CUSTOM_OAUTH: 'u2m_custom_oauth_app',
  U2M_TOKEN_ENV: 'u2m_token_env'
};

class DatabricksConnectionFactory {
    constructor(host, path, userAgent) {
        this.host = host;
        this.path = path;
        this.userAgent = userAgent;
    }

    async connect(authType, credentials = {}) {
        const client = new DBSQLClient();
        const options = {
          host: serverHostname(this.host),
          path: this.path,
          userAgentEntry: this.userAgent
        };

        switch (authType) {
            case AuthType.PAT:
                options.token = credentials.token;
                break;
            case AuthType.OAUTH_M2M:
                options.authType = 'databricks-oauth';
                options.oauthClientId = credentials.clientId;
                options.oauthClientSecret = credentials.clientSecret;
                break;
            case AuthType.U2M_CUSTOM_OAUTH:
                // Use PKCE flow to get token, then pass to driver
                const token = await runPKCEFlow(
                  this.host,
                  credentials.clientId,
                  credentials.clientSecret,
                  credentials.redirectUri || 'http://localhost:8040/callback'
                );
                options.token = token;
                break;
            case AuthType.U2M_TOKEN_ENV:
                options.token = credentials.accessToken;
                break;
            default:
                throw new Error(`Unknown auth type: ${authType}`);
        }

        const connection = await client.connect(options);
        return { client, connection };
    }
}
```

---

## Session and Query Best Practices

```javascript
// Open session (establishes Thrift session with the SQL Warehouse)
const session = await connection.openSession();

// Execute with recommended options
const queryOperation = await session.executeStatement(query, {
    runAsync: true,    // Don't block the server thread (recommended)
    maxRows: 10000,    // Enable direct results (server returns data inline)
});

// Fetch results
const rows = await queryOperation.fetchAll();  // All rows into array (watch memory on large results)
// OR: use fetchChunk() for streaming large datasets

// Cleanup (always close to release server resources)
await queryOperation.close();
await session.close();
await client.close();
```

---

## Authentication Method Comparison

| Method | PWAF Status | Secrets Required | Auto-Refresh | Browser | Use Case |
|--------|-------------|------------------|--------------|---------|----------|
| PAT | ⚠️ Limited | Yes (token) | No | No | Testing only |
| OAuth M2M | ✅ Recommended | Yes (secret) | **Yes** (driver) | No | Automated/service |
| U2M Custom OAuth | ✅ Recommended | Yes (secret) | No | **Yes** | ISV interactive |
| U2M Token-Env | ✅ Supported | Yes (token) | No | No | Pre-obtained tokens |
| U2M Built-in | ⚠️ Not for ISVs | No | **Yes** (driver) | **Yes** | Quick testing only |

---

## Troubleshooting

| Error | Cause | Solution |
|-------|-------|----------|
| `ECONNREFUSED` | Network/host issues | Verify host URL and firewall |
| `401 Unauthorized` | Invalid/expired token | Check credentials |
| `403 Forbidden` | Missing permissions | Grant SP access to SQL Warehouse |
| `InvalidPath` | Wrong HTTP path | Verify warehouse path (format: `/sql/1.0/warehouses/<id>`) |
| `SSL Error` | Certificate issues | Check Node.js CA certificates |
| Driver info logs (`Created DBSQLClient`, `initializing thrift client`) | Normal default logging | Not an error; suppress with custom logger if desired |
| `Listening for OAuth authorization callback at localhost:XXXX` | U2M browser flow | Normal; driver started local server for redirect |
| M2M `client_id` used for U2M | Wrong OAuth app | Don't pass `oauthClientId`/`oauthClientSecret` for U2M |

---

## Environment Variables Reference

| Variable | Auth Types | Description |
|----------|-----------|-------------|
| `DATABRICKS_HOST` | All | Workspace URL (with or without `https://`; script strips scheme) |
| `DATABRICKS_HTTP_PATH` | All | SQL Warehouse HTTP path |
| `DATABRICKS_TOKEN` | PAT | Personal access token |
| `DATABRICKS_CLIENT_ID` | M2M | Service Principal UUID |
| `DATABRICKS_CLIENT_SECRET` | M2M | OAuth secret |
| `DATABRICKS_U2M_CLIENT_ID` | U2M Custom OAuth | Custom OAuth app client ID |
| `DATABRICKS_U2M_CLIENT_SECRET` | U2M Custom OAuth | Custom OAuth app secret |
| `DATABRICKS_REDIRECT_URI` | U2M Custom OAuth | Redirect URI (default: `http://localhost:8040/callback`) |
| `DATABRICKS_ACCESS_TOKEN` | U2M Token-Env | Pre-obtained OAuth access token |
| `APP_AUTH_TYPE` | Multi-auth | Auth type selector: `pat`, `oauth_m2m`, `u2m_custom_oauth_app`, `u2m_token_env` |

**Note:** Use `APP_AUTH_TYPE` (not `DATABRICKS_AUTH_TYPE`) to avoid conflicts with driver internals.

---

## Error Handling Pattern

```javascript
function classifyError(error) {
  const msg = error.message || String(error);
  const code = error.statusCode || error.status;
  
  if (code === 401 || /invalid_client|401/i.test(msg))
    return { type: 'AUTH_ERROR', retryable: false, action: 'Check credentials' };
  if (code === 403 || /permission denied|403/i.test(msg))
    return { type: 'PERMISSION_DENIED', retryable: false, action: 'Grant CAN_USE on warehouse' };
  if (/table.*not found|schema.*not found/i.test(msg))
    return { type: 'NOT_FOUND', retryable: false, action: 'Check table name' };
  if (/syntax error|AnalysisException/i.test(msg))
    return { type: 'SQL_ERROR', retryable: false, action: 'Fix SQL syntax' };
  if (code === 429 || /rate limit|429/i.test(msg))
    return { type: 'RATE_LIMITED', retryable: true, action: 'Backoff and retry' };
  if (code === 503 || /service unavailable|503/i.test(msg))
    return { type: 'UNAVAILABLE', retryable: true, action: 'Wait for warehouse startup' };
  if (/ECONNREFUSED|ENOTFOUND|network/i.test(msg))
    return { type: 'NETWORK_ERROR', retryable: true, action: 'Check connectivity' };
  return { type: 'UNKNOWN', retryable: false, action: 'Check error details' };
}
```

---

## Retry Pattern

```javascript
async function queryWithRetry(session, query, maxRetries = 3) {
  let backoff = 1000;
  for (let attempt = 0; attempt <= maxRetries; attempt++) {
    try {
      const op = await session.executeStatement(query, { runAsync: true, maxRows: 10000 });
      const rows = await op.fetchAll();
      await op.close();
      return rows;
    } catch (error) {
      const { retryable } = classifyError(error);
      if (!retryable || attempt >= maxRetries) throw error;
      console.log(`Retry ${attempt + 1}/${maxRetries} in ${backoff}ms`);
      await new Promise(r => setTimeout(r, backoff));
      backoff = Math.min(backoff * 2, 30000);
    }
  }
}
```

---

## Driver Options Reference

| Option | Type | Required | Description |
|--------|------|----------|-------------|
| `host` | string | Yes | Bare hostname (no `https://`) |
| `path` | string | Yes | SQL Warehouse HTTP path |
| `token` | string | PAT/Token-Env | Access token |
| `authType` | string | OAuth | `databricks-oauth` (M2M) or `custom` |
| `oauthClientId` | string | OAuth M2M | Service principal UUID |
| `oauthClientSecret` | string | OAuth M2M | Service principal secret |
| `userAgentEntry` | string | PWAF | Partner telemetry (format: `Company_Product/1.0.0`) |

---

## Redirect URI Reference

| Scenario | Default URI | Notes |
|----------|-------------|-------|
| Custom OAuth App | `http://localhost:8020/callback` | Default for PKCE helper |
| Port conflict | `http://localhost:8040/callback` | Alternative port |

**Registering Custom Redirect URIs:**
1. Databricks Account Console → Settings → App connections
2. Select your OAuth app → Edit
3. Add redirect URI under "Redirect URIs"
4. Set `DATABRICKS_REDIRECT_URI` environment variable to match

---

## Auth Isolation

Use `env -i` to ensure each authentication method is tested in isolation:

### PAT Test

```bash
env -i PATH=$PATH HOME=$HOME \
  DATABRICKS_HOST=$DATABRICKS_HOST \
  DATABRICKS_HTTP_PATH=$DATABRICKS_HTTP_PATH \
  DATABRICKS_TOKEN=$DATABRICKS_TOKEN \
  node your_script.js
```

### OAuth M2M Test

```bash
env -i PATH=$PATH HOME=$HOME \
  DATABRICKS_HOST=$DATABRICKS_HOST \
  DATABRICKS_HTTP_PATH=$DATABRICKS_HTTP_PATH \
  DATABRICKS_CLIENT_ID=$DATABRICKS_CLIENT_ID \
  DATABRICKS_CLIENT_SECRET=$DATABRICKS_CLIENT_SECRET \
  node your_script.js
```

### U2M Custom OAuth App Test

```bash
env -i PATH=$PATH HOME=$HOME USER=$USER DISPLAY=$DISPLAY \
  DATABRICKS_HOST=$DATABRICKS_HOST \
  DATABRICKS_HTTP_PATH=$DATABRICKS_HTTP_PATH \
  DATABRICKS_U2M_CLIENT_ID=$DATABRICKS_U2M_CLIENT_ID \
  node your_script.js
```

### U2M Token-Env Test

```bash
env -i PATH=$PATH HOME=$HOME \
  DATABRICKS_HOST=$DATABRICKS_HOST \
  DATABRICKS_HTTP_PATH=$DATABRICKS_HTTP_PATH \
  DATABRICKS_ACCESS_TOKEN=$DATABRICKS_ACCESS_TOKEN \
  node your_script.js
```

---

## Validation Query

```javascript
async function validateConnection(session) {
  const operation = await session.executeStatement('SELECT 1 AS test', {
    runAsync: true,
    maxRows: 1
  });
  const result = await operation.fetchAll();
  await operation.close();
  
  if (result.length === 1 && result[0].test === 1) {
    console.log('Connection validated successfully');
    return true;
  }
  throw new Error('Validation query returned unexpected result');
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

## Connection Pool Pattern

```javascript
class SessionPool {
  constructor(client, connectionOptions, poolSize = 5) {
    this.client = client;
    this.connectionOptions = connectionOptions;
    this.poolSize = poolSize;
    this.sessions = [];
    this.available = [];
    this.waiting = [];
    this.connection = null;
  }

  async initialize() {
    this.connection = await this.client.connect(this.connectionOptions);
    for (let i = 0; i < this.poolSize; i++) {
      const session = await this.connection.openSession();
      this.sessions.push(session);
      this.available.push(session);
    }
  }

  async acquire() {
    if (this.available.length > 0) {
      return this.available.pop();
    }
    return new Promise(resolve => this.waiting.push(resolve));
  }

  release(session) {
    if (this.waiting.length > 0) {
      const resolve = this.waiting.shift();
      resolve(session);
    } else {
      this.available.push(session);
    }
  }

  async close() {
    for (const session of this.sessions) {
      await session.close();
    }
    if (this.connection) {
      await this.connection.close();
    }
  }
}
```

---

## U2M Token Refresh Pattern

```javascript
class TokenRefreshManager {
  constructor(authenticator, refreshIntervalMs = 45 * 60 * 1000) {
    this.authenticator = authenticator;
    this.refreshInterval = refreshIntervalMs;
    this.currentToken = null;
    this.timer = null;
  }

  async start() {
    await this.refresh();
    this.timer = setInterval(() => this.refresh(), this.refreshInterval);
  }

  async refresh() {
    try {
      this.currentToken = await this.authenticator();
      console.log('Token refreshed successfully');
    } catch (error) {
      console.error('Token refresh failed:', error.message);
      throw error;
    }
  }

  getToken() {
    return this.currentToken;
  }

  stop() {
    if (this.timer) {
      clearInterval(this.timer);
      this.timer = null;
    }
  }
}
```

---

## Key Differences from Other Language Drivers

| Aspect | Node.js SQL Driver | Java JDBC | Go SQL Driver |
|--------|-------------------|-----------|---------------|
| **Package** | `@databricks/sql` | `databricks-jdbc` | `databricks-sql-go` |
| **Host format** | Bare hostname | Bare hostname | Bare hostname |
| **M2M auth** | `authType: 'databricks-oauth'` | `Auth_Flow=1` | `WithClientCredentials()` |
| **User-Agent** | `userAgentEntry` | `UserAgentEntry` | `WithUserAgentEntry()` |
| **Session model** | `connection.openSession()` | JDBC Connection | `database/sql` |
| **Async** | Native promises | Sync/blocking | Goroutines |
