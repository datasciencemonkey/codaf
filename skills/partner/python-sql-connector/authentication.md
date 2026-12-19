# Python SQL Connector (databricks-sql-connector) Authentication Patterns

Authentication patterns for the **Databricks SQL Connector for Python** (`databricks-sql-connector`). Use for SQL queries and data access via a SQL Warehouse.

**Package:** `pip install databricks-sql-connector databricks-sdk`

---

## PWAF Documentation Links

| Resource | URL |
|----------|-----|
| **PWAF Home** | https://databrickslabs.github.io/partner-architecture/ |
| **OAuth M2M Guide** | https://databrickslabs.github.io/partner-architecture/isv-partners/lakehouse-patterns/access-auth/oauth-m2m |
| **OAuth U2M Guide** | https://databrickslabs.github.io/partner-architecture/isv-partners/lakehouse-patterns/access-auth/oauth-u2m |
| **SQL Connector Telemetry** | https://databrickslabs.github.io/partner-architecture/isv-partners/telemetry-attribution/sql-drivers |

---

## Authentication Decision Guide

```
Production/Automated → OAuth M2M (service principal)
User-Interactive    → OAuth U2M (custom OAuth app with PKCE)
Testing/Development → PAT (limited)
Headless/CI         → U2M Token-Env (pre-obtained token)
```

---

## Authentication Comparison

| Method | PWAF Status | Auto Token Refresh | Browser Required | Use Case |
|--------|-------------|-------------------|------------------|----------|
| PAT | ⚠️ Limited | No | No | Testing only |
| OAuth M2M | ✅ Recommended | Yes (via SDK Config) | No | Production/automated |
| U2M Custom OAuth | ✅ Recommended (ISV) | No | Yes | Interactive (custom app) |
| U2M Token-Env | ✅ Supported | No | No | Headless/CI |

---

## CLIENT_ID Distinction (CRITICAL)

| Variable | Purpose | Where to Find |
|----------|---------|---------------|
| `DATABRICKS_CLIENT_ID` | Service Principal UUID for **M2M** | Workspace → Settings → Identity and access → Service principals |
| `DATABRICKS_U2M_CLIENT_ID` | Custom OAuth App client ID for **U2M** | Account Console → Settings → App connections |

**Never mix these** - they serve different authentication flows.

---

## Token Lifetime Summary

| Auth Type | Access Token | Refresh Token | Auto-Refresh |
|-----------|-------------|---------------|--------------|
| PAT | Configurable (default 90 days) | N/A | No |
| OAuth M2M | 1 hour | N/A (uses client credentials) | Yes (SDK Config) |
| OAuth U2M | 1 hour | Up to 90 days | No (manual) |

---

## Connection Parameters Reference

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `server_hostname` | str | Yes | Workspace hostname (no `https://`) |
| `http_path` | str | Yes | SQL warehouse HTTP path |
| `access_token` | str | PAT, U2M | Token for authentication |
| `credentials_provider` | callable | OAuth M2M | Callable that returns callable that returns headers |
| `user_agent_entry` | str | Recommended | ISV partner telemetry string |

---

## Redirect URI Reference

| Environment | Recommended URI |
|-------------|-----------------|
| Local development | `http://localhost:8080/callback` |
| Docker/container | `http://host.docker.internal:8080/callback` |
| Production web app | `https://your-app.com/oauth/callback` |

---

## Environment Variables Reference

| Variable | Required For | Description |
|----------|-------------|-------------|
| `DATABRICKS_HOST` | All | Workspace URL (e.g., `https://myworkspace.cloud.databricks.com`) |
| `DATABRICKS_HTTP_PATH` | All | SQL warehouse HTTP path (e.g., `/sql/1.0/warehouses/abc123`) |
| `DATABRICKS_TOKEN` | PAT | Personal access token |
| `DATABRICKS_CLIENT_ID` | OAuth M2M | Service principal UUID |
| `DATABRICKS_CLIENT_SECRET` | OAuth M2M | Service principal OAuth secret |
| `DATABRICKS_U2M_CLIENT_ID` | U2M Custom OAuth | Custom OAuth app client ID |
| `DATABRICKS_U2M_CLIENT_SECRET` | U2M Custom OAuth (optional) | Custom OAuth app client secret |
| `DATABRICKS_REDIRECT_URI` | U2M Custom OAuth (optional) | Custom redirect URI |
| `DATABRICKS_ACCESS_TOKEN` | U2M Token-Env | Pre-obtained OAuth access token |
| `APP_AUTH_TYPE` | Multi-auth | Auth type selector: `pat`, `oauth_m2m`, `oauth_u2m` |

---

## Host Normalization

The connector's `server_hostname` expects a **bare hostname** (no `https://`):

```python
def server_hostname(host: str) -> str:
    host = host.replace("https://", "").replace("http://", "")
    if "/" in host:
        host = host.split("/")[0]
    return host
```

---

## User-Agent (Required)

Format: `<ISV-Name>_<Product-Name>/<Version>`

```python
from databricks import sql

conn = sql.connect(
    server_hostname="myworkspace.cloud.databricks.com",
    http_path="/sql/1.0/warehouses/abc123",
    access_token="...",
    user_agent_entry="YourCompany_YourProduct/1.0.0",
)
```

---

## Auth Type 1: Personal Access Token (PAT)

**Use case:** Testing, development only.

```python
import os
from databricks import sql

host = os.environ.get("DATABRICKS_HOST", "").strip()
http_path = os.environ.get("DATABRICKS_HTTP_PATH", "").strip()
token = os.environ.get("DATABRICKS_TOKEN", "").strip()

server = host.replace("https://", "").split("/")[0]

conn = sql.connect(
    server_hostname=server,
    http_path=http_path,
    access_token=token,
    user_agent_entry="YourCompany_YourProduct/1.0.0",
)
cursor = conn.cursor()
cursor.execute("SELECT current_user(), current_catalog()")
print(cursor.fetchall())
cursor.close()
conn.close()
```

---

## Auth Type 2: OAuth M2M (Client Credentials)

**Use case:** Production, automated jobs.

```python
import os
from databricks import sql
from databricks.sdk.config import Config

host = os.environ.get("DATABRICKS_HOST", "").strip()
http_path = os.environ.get("DATABRICKS_HTTP_PATH", "").strip()
host_url = host if host.startswith("https://") else f"https://{host}"
server = host_url.replace("https://", "").split("/")[0]

config = Config(
    host=host_url,
    client_id=os.environ.get("DATABRICKS_CLIENT_ID", "").strip(),
    client_secret=os.environ.get("DATABRICKS_CLIENT_SECRET", "").strip(),
    auth_type="oauth-m2m",  # Required: prevents default credential resolution
)

# CRITICAL: credentials_provider must be callable that returns callable that returns headers
def credentials_provider():
    return lambda: config.authenticate()

conn = sql.connect(
    server_hostname=server,
    http_path=http_path,
    credentials_provider=credentials_provider,
    user_agent_entry="YourCompany_YourProduct/1.0.0",
)
```

**Key points:**
- Always pass `auth_type="oauth-m2m"` to Config
- `credentials_provider` signature: `Callable[[], Callable[[], Dict[str, str]]]`
- Use `lambda: config.authenticate` (not `config.authenticate()`)

---

## Auth Type 3: OAuth U2M (Custom OAuth App)

**Use case:** User-interactive sign-in with custom OAuth app.

```python
import os
from databricks import sql
from databricks_python_sql_pkce_helper import run_u2m_flow

host = os.environ.get("DATABRICKS_HOST", "").strip()
http_path = os.environ.get("DATABRICKS_HTTP_PATH", "").strip()
client_id = os.environ.get("DATABRICKS_U2M_CLIENT_ID", "").strip()
redirect_uri = os.environ.get("DATABRICKS_REDIRECT_URI", "http://localhost:8080/callback")

tokens = run_u2m_flow(host, client_id, redirect_uri)
access_token = tokens["access_token"]

server = host.replace("https://", "").split("/")[0]

conn = sql.connect(
    server_hostname=server,
    http_path=http_path,
    access_token=access_token,
    user_agent_entry="YourCompany_YourProduct/1.0.0",
)
```

**Setup:** Create OAuth app in Account Console → Settings → App connections. Register redirect URI.

---

## Auth Type 4: OAuth U2M (Token-Env)

**Use case:** Headless/CI with pre-obtained token.

```python
import os
from databricks import sql

host = os.environ.get("DATABRICKS_HOST", "").strip()
http_path = os.environ.get("DATABRICKS_HTTP_PATH", "").strip()
access_token = os.environ.get("DATABRICKS_ACCESS_TOKEN", "").strip()

server = host.replace("https://", "").split("/")[0]

conn = sql.connect(
    server_hostname=server,
    http_path=http_path,
    access_token=access_token,
    user_agent_entry="YourCompany_YourProduct/1.0.0",
)
```

---

## Auth Isolation

Run tests with a **clean environment** using `env -i`:

```bash
# PAT test
env -i PATH=$PATH HOME=$HOME \
  DATABRICKS_HOST=$DATABRICKS_HOST \
  DATABRICKS_HTTP_PATH=$DATABRICKS_HTTP_PATH \
  DATABRICKS_TOKEN=$DATABRICKS_TOKEN \
  python your_script.py

# M2M test
env -i PATH=$PATH HOME=$HOME \
  DATABRICKS_HOST=$DATABRICKS_HOST \
  DATABRICKS_HTTP_PATH=$DATABRICKS_HTTP_PATH \
  DATABRICKS_CLIENT_ID=$DATABRICKS_CLIENT_ID \
  DATABRICKS_CLIENT_SECRET=$DATABRICKS_CLIENT_SECRET \
  python your_script.py

# U2M test (needs DISPLAY, USER for browser)
env -i PATH=$PATH HOME=$HOME USER=$USER DISPLAY=$DISPLAY \
  DATABRICKS_HOST=$DATABRICKS_HOST \
  DATABRICKS_HTTP_PATH=$DATABRICKS_HTTP_PATH \
  DATABRICKS_U2M_CLIENT_ID=$DATABRICKS_U2M_CLIENT_ID \
  python your_script.py
```

---

## Multi-Auth Pattern

Use `APP_AUTH_TYPE` (not `DATABRICKS_AUTH_TYPE`) for runtime auth selection:

```python
import os
from databricks import sql
from databricks.sdk.config import Config

auth_type = os.environ.get("APP_AUTH_TYPE", "oauth_m2m").lower()
host = os.environ.get("DATABRICKS_HOST", "").strip()
http_path = os.environ.get("DATABRICKS_HTTP_PATH", "").strip()
server = host.replace("https://", "").split("/")[0]

if auth_type == "pat":
    conn = sql.connect(
        server_hostname=server,
        http_path=http_path,
        access_token=os.environ.get("DATABRICKS_TOKEN", ""),
        user_agent_entry="YourCompany_YourProduct/1.0.0",
    )
elif auth_type in ("oauth_m2m", "m2m"):
    host_url = host if host.startswith("https://") else f"https://{host}"
    config = Config(
        host=host_url,
        client_id=os.environ.get("DATABRICKS_CLIENT_ID", ""),
        client_secret=os.environ.get("DATABRICKS_CLIENT_SECRET", ""),
        auth_type="oauth-m2m",
    )
    def credentials_provider():
        return lambda: config.authenticate()
    conn = sql.connect(
        server_hostname=server,
        http_path=http_path,
        credentials_provider=credentials_provider,
        user_agent_entry="YourCompany_YourProduct/1.0.0",
    )
```

---

## Error Handling Patterns

### Error Classification

```python
def is_retryable(error: Exception) -> bool:
    """Determine if an error is retryable."""
    error_str = str(error).lower()
    
    # Non-retryable
    non_retryable = ["401", "403", "analysisexception", "parseexception", 
                     "table_or_view_not_found", "invalid_client"]
    for pattern in non_retryable:
        if pattern in error_str:
            return False
    
    # Retryable
    retryable = ["429", "503", "temporarily_unavailable", "connection reset"]
    for pattern in retryable:
        if pattern in error_str:
            return True
    
    return False
```

### Retry with Exponential Backoff

```python
import time
import random

def retry_query(cursor, query: str, max_retries: int = 3):
    """Execute query with exponential backoff."""
    backoff = 2.0
    for attempt in range(max_retries + 1):
        try:
            cursor.execute(query)
            return cursor.fetchall()
        except Exception as e:
            if not is_retryable(e) or attempt >= max_retries:
                raise
            jitter = backoff * 0.25 * random.random()
            time.sleep(backoff + jitter)
            backoff = min(backoff * 2, 60.0)
```

---

## Validation Query

Verify User-Agent telemetry:

```sql
SELECT event_time, user_agent, action_name
FROM system.access.audit
WHERE event_time > current_timestamp() - INTERVAL 1 HOUR
  AND lower(user_agent) LIKE '%yourcompany%'
ORDER BY event_time DESC
LIMIT 10;
```

---

## Troubleshooting

### credentials_provider Errors

| Error | Cause | Solution |
|-------|-------|----------|
| `'dict' object is not callable` | credentials_provider passed incorrectly | Use `lambda: config.authenticate` |
| `Cannot configure default credentials` | M2M Config without auth_type | Pass `auth_type="oauth-m2m"` to Config |
| `More than one authorization method` | Multiple auth env vars set | Run with clean env (`env -i`) |

### Authentication Errors

| Error | Cause | Solution |
|-------|-------|----------|
| `401 Unauthorized` | Invalid credentials | Check token/secret validity |
| `invalid_client` | Wrong client ID | Verify CLIENT_ID matches registered app |
| `invalid_grant` | Auth code expired/reused | Restart OAuth flow |

### Permission Errors

| Error | Cause | Solution |
|-------|-------|----------|
| `403 PERMISSION_DENIED` | Missing access | Grant CAN_USE on warehouse |
| `TABLE_OR_VIEW_NOT_FOUND` | Missing table permission | Grant SELECT on table |

### Warehouse Errors

| Error | Cause | Solution |
|-------|-------|----------|
| `503 Service Unavailable` | Warehouse starting | Retry with backoff |
| `TEMPORARILY_UNAVAILABLE` | Warehouse busy | Retry with backoff |

---

## Implementation Learnings

1. **credentials_provider signature:** Must be `Callable[[], Callable[[], Dict[str, str]]]` - use `lambda: config.authenticate` pattern.

2. **auth_type for M2M:** Always pass `auth_type="oauth-m2m"` to SDK Config to prevent default credential resolution.

3. **CLIENT_ID distinction:** Use `DATABRICKS_CLIENT_ID` for M2M (service principal UUID), `DATABRICKS_U2M_CLIENT_ID` for U2M (custom OAuth app).

4. **APP_AUTH_TYPE:** Use for app-level auth selector to avoid conflicts with SDK's internal `auth_type` parameter.

5. **Host normalization:** Always strip `https://` before passing to `server_hostname`.

6. **User-Agent:** Use `user_agent_entry` (no underscore) for connector versions 2.9+. The legacy `_user_agent_entry` is deprecated.

---

## Key Differences from Databricks SDK for Python

| Aspect | Python SQL Connector | Databricks SDK for Python |
|--------|---------------------|--------------------------|
| **Purpose** | SQL queries via warehouse | REST APIs (UC, Jobs, Clusters) |
| **SQL Warehouse** | Required (`http_path`) | Not needed |
| **Auth Config** | `sql.connect()` parameters | `Config()` object |
| **User-Agent** | `user_agent_entry` (per-connection, v2.9+) | `useragent.with_partner()` (global) |
| **M2M Token Refresh** | Via SDK Config's credentials_provider | Automatic |
