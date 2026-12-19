# Python SDK (databricks-sdk) Authentication Patterns

PWAF-compliant authentication patterns for the **Databricks Python SDK** (`databricks-sdk`). Use for workspace management, Jobs, Unity Catalog, and REST-style API access. Reference: [PWAF SDKs telemetry](https://databrickslabs.github.io/partner-architecture/isv-partners/telemetry-attribution/sdks).

**Package:** `pip install databricks-sdk` (0.20.0+)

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
  → U2M Custom OAuth App (PKCE)  ✅ SUPPORTED

Already have an OAuth access token?
  → U2M Token-Env  ✅ SUPPORTED

Local development/testing only?
  → PAT (Personal Access Token)  ⚠️ LIMITED

Azure workloads?
  → Azure Managed Identity  ✅ SUPPORTED
```

---

## Authentication Comparison

| Method | PWAF Status | Auto Token Refresh | Browser Required | Use Case |
|--------|-------------|-------------------|------------------|----------|
| PAT | ⚠️ Limited | No | No | Testing only |
| OAuth M2M | ✅ Recommended | Yes (SDK handles) | No | Production/automated |
| U2M Custom OAuth | ✅ Supported | No | Yes | Interactive (custom app) |
| U2M Token-Env | ✅ Supported | No | No | Headless/CI |
| Azure MSI | ✅ Supported | Yes | No | Azure workloads |

---

## CLIENT_ID Distinction (CRITICAL)

| Variable | Purpose | Value Source | Use Case |
|----------|---------|--------------|----------|
| `DATABRICKS_CLIENT_ID` | M2M Service Principal | Workspace → Identity and access → Service principals → UUID | Automated/production |
| `DATABRICKS_U2M_CLIENT_ID` | U2M Custom OAuth App | Account Console → Settings → App connections → Client ID | User-interactive |

**Never mix these.** M2M uses service principal credentials for server-to-server auth. U2M custom OAuth uses a registered app for user login.

---

## Token Lifetime Summary

| Token Type | Typical TTL | Refresh Mechanism |
|------------|-------------|-------------------|
| PAT | 90 days (configurable) | Manual regeneration |
| M2M access_token | 1 hour | SDK auto-refreshes |
| U2M access_token | 1 hour | Manual re-auth or refresh_token |

---

## Critical: Config and auth_type

- **Config import:** Use `from databricks.sdk.config import Config` (not `from databricks.sdk import Config`).
- **OAuth M2M:** When using client_id/client_secret, always pass **`auth_type="oauth-m2m"`** to `Config(...)`. Otherwise the SDK may try default credential resolution and raise "cannot configure default credentials".
- **Auth isolation:** Do not set both `DATABRICKS_TOKEN` and `DATABRICKS_CLIENT_ID`/`DATABRICKS_CLIENT_SECRET` in the same process; the SDK errors with "more than one authorization method configured". Run with a clean env per auth type.

---

## User-Agent (required per PWAF)

Per [PWAF SDKs telemetry](https://databrickslabs.github.io/partner-architecture/isv-partners/telemetry-attribution/sdks), use `useragent.with_partner()` and `useragent.with_product()` for partner telemetry registration. These are **global** registrations applied to all subsequent SDK requests. Call once before creating `WorkspaceClient`.

```python
from databricks.sdk import WorkspaceClient, useragent

# Register partner and product telemetry (global, call once)
useragent.with_partner("<isv-name>")
useragent.with_product("<product-name>", "<product-version>")

client = WorkspaceClient(
    host="https://<host>",
    token="<token>",
)
```

- `with_partner()` identifies the ISV or integration owner
- `with_product()` specifies the product name and version (version must follow SemVer)
- The SDK auto-appends `databricks-sdk-py/<version>` alongside your entries

**Alternative (on WorkspaceClient):**

```python
client = WorkspaceClient(
    host="https://<host>",
    token="<token>",
    product="YourCompany_YourProduct",
    product_version="1.0.0"
)
```

---

## Auth Type 1: Personal Access Token (PAT)

**Use case:** Testing, development. **Status:** Limited – not sufficient alone for validation.

```python
from databricks.sdk import WorkspaceClient

client = WorkspaceClient(
    host="https://<host>",
    token="<personal-access-token>",
)

# Validate connection
me = client.current_user.me()
print(f"Authenticated as: {me.user_name}")
```

**Required env vars:** `DATABRICKS_HOST`, `DATABRICKS_TOKEN`.

---

## Auth Type 2: OAuth M2M (Client Credentials)

**Use case:** Automated jobs, service-to-service, production. **Status:** Recommended for production.

```python
from databricks.sdk import WorkspaceClient
from databricks.sdk.config import Config

config = Config(
    host="https://<host>",
    client_id="<service-principal-uuid>",
    client_secret="<oauth-secret>",
    auth_type="oauth-m2m",   # CRITICAL: Required for M2M
)
client = WorkspaceClient(config=config)

# SDK automatically handles token refresh
tables = list(client.tables.list("samples", "nyctaxi"))
print(f"Found {len(tables)} tables")
```

**How it works:**
1. SDK POSTs to `https://<host>/oidc/v1/token` with `grant_type=client_credentials`
2. Receives `access_token` (~1hr TTL)
3. Attaches token as `Authorization: Bearer <token>` on every REST call
4. Automatically refreshes before expiry

**Required env vars:** `DATABRICKS_HOST`, `DATABRICKS_CLIENT_ID`, `DATABRICKS_CLIENT_SECRET`.

---

## Auth Type 3: OAuth U2M (User-to-Machine)

**Use case:** Interactive user sign-in. **Status:** App-implemented browser flow.

### U2M with Custom OAuth App (PKCE)

```python
import os
import base64
import hashlib
import secrets
import string
import webbrowser
from http.server import HTTPServer, BaseHTTPRequestHandler
from urllib.parse import parse_qs, urlparse, urlencode
import requests
from databricks.sdk import WorkspaceClient

def run_u2m_flow(host: str, client_id: str, redirect_uri: str = "http://localhost:8080/callback"):
    """OAuth 2.0 authorization code flow with PKCE."""
    if not host.startswith("https://"):
        host = f"https://{host}"
    
    # Generate PKCE verifier and challenge
    allowed = string.ascii_letters + string.digits + "-._~"
    code_verifier = "".join(secrets.choice(allowed) for _ in range(64))
    digest = hashlib.sha256(code_verifier.encode()).digest()
    code_challenge = base64.urlsafe_b64encode(digest).decode().rstrip("=")
    
    auth_url = f"{host}/oidc/v1/authorize?" + urlencode({
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "scope": "all-apis",
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
        "state": secrets.token_urlsafe(32),
    })
    
    code_holder = []
    port = urlparse(redirect_uri).port or 8080
    
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            code_holder.append(parse_qs(urlparse(self.path).query).get("code", [None])[0])
            self.send_response(200)
            self.send_header("Content-type", "text/html")
            self.end_headers()
            self.wfile.write(b"<p>Authentication successful. Close this window.</p>")
        def log_message(self, *args): pass
    
    server = HTTPServer(("localhost", port), Handler)
    webbrowser.open(auth_url)
    server.handle_request()
    
    if not code_holder[0]:
        raise RuntimeError("No authorization code received")
    
    resp = requests.post(f"{host}/oidc/v1/token", data={
        "grant_type": "authorization_code",
        "code": code_holder[0],
        "redirect_uri": redirect_uri,
        "client_id": client_id,
        "code_verifier": code_verifier,
    })
    resp.raise_for_status()
    return resp.json()["access_token"]

# Usage
host = os.environ["DATABRICKS_HOST"]
client_id = os.environ["DATABRICKS_U2M_CLIENT_ID"]
access_token = run_u2m_flow(host, client_id)

client = WorkspaceClient(
    host=host if host.startswith("https://") else f"https://{host}",
    token=access_token,
    product="YourProduct",
    product_version="1.0.0"
)
```

**Required env vars:** `DATABRICKS_HOST`, `DATABRICKS_U2M_CLIENT_ID`, optionally `DATABRICKS_REDIRECT_URI`.

### U2M Token Pass-through

```python
import os
from databricks.sdk import WorkspaceClient

# Pre-obtained token (from another auth flow)
access_token = os.environ.get("DATABRICKS_ACCESS_TOKEN")

client = WorkspaceClient(
    host="https://<host>",
    token=access_token,
)
```

---

## Auth Type 4: Azure Managed Identity

```python
from databricks.sdk import WorkspaceClient

client = WorkspaceClient(
    host="https://<host>",
    azure_use_msi=True,
    azure_client_id="<managed-identity-client-id>",  # Optional for user-assigned
    product="YourProduct",
    product_version="1.0.0"
)
```

---

## Config Parameters Reference

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `host` | str | Yes | Workspace URL (include `https://`) |
| `token` | str | PAT only | Personal access token |
| `client_id` | str | OAuth M2M | Service principal UUID |
| `client_secret` | str | OAuth M2M | Service principal OAuth secret |
| `auth_type` | str | OAuth M2M | Set to `"oauth-m2m"` for M2M |
| `azure_use_msi` | bool | Azure only | Enable Azure Managed Identity |
| `azure_client_id` | str | Azure MSI | Client ID for user-assigned MSI |
| `product` | str | Telemetry | Product name for User-Agent |
| `product_version` | str | Telemetry | Product version for User-Agent |

---

## Redirect URI Reference

| Scenario | Default URI | Notes |
|----------|-------------|-------|
| Custom OAuth App (Python) | `http://localhost:8080/callback` | Default for PKCE helper |
| SDK external-browser | `http://localhost:8020` | SDK default |
| Port conflict | `http://localhost:8040/callback` | Use alternative port |

---

## Environment Variables Reference

| Variable | Description | Used by |
|----------|-------------|---------|
| `DATABRICKS_HOST` | Workspace URL | All |
| `DATABRICKS_TOKEN` | Personal access token | PAT, U2M token-env |
| `DATABRICKS_ACCESS_TOKEN` | Pre-obtained OAuth token | U2M token-env (preferred) |
| `DATABRICKS_CLIENT_ID` | Service Principal UUID | OAuth M2M |
| `DATABRICKS_CLIENT_SECRET` | OAuth secret | OAuth M2M |
| `DATABRICKS_U2M_CLIENT_ID` | Custom OAuth app client ID | U2M custom OAuth app |
| `DATABRICKS_U2M_CLIENT_SECRET` | Custom OAuth app secret | U2M (if confidential) |
| `DATABRICKS_REDIRECT_URI` | OAuth redirect URI | U2M custom OAuth app |
| `DATABRICKS_CONFIG_PROFILE` | Profile from ~/.databrickscfg | SDK auto-discovery |
| `APP_AUTH_TYPE` | App-level auth selector | Multi-auth examples |

---

## Auth Isolation

Use `env -i` to test each auth method in isolation:

### PAT Test

```bash
env -i PATH=$PATH HOME=$HOME \
  DATABRICKS_HOST=$DATABRICKS_HOST \
  DATABRICKS_TOKEN=$DATABRICKS_TOKEN \
  python your_script.py
```

### OAuth M2M Test

```bash
env -i PATH=$PATH HOME=$HOME \
  DATABRICKS_HOST=$DATABRICKS_HOST \
  DATABRICKS_CLIENT_ID=$DATABRICKS_CLIENT_ID \
  DATABRICKS_CLIENT_SECRET=$DATABRICKS_CLIENT_SECRET \
  python your_script.py
```

### U2M Custom OAuth App Test

```bash
env -i PATH=$PATH HOME=$HOME USER=$USER DISPLAY=$DISPLAY \
  DATABRICKS_HOST=$DATABRICKS_HOST \
  DATABRICKS_U2M_CLIENT_ID=$DATABRICKS_U2M_CLIENT_ID \
  python your_script.py
```

---

## Multi-Auth Pattern

```python
import os
from databricks.sdk import WorkspaceClient, useragent
from databricks.sdk.config import Config

useragent.with_partner("YourCompany")
useragent.with_product("YourProduct", "1.0.0")

def create_client(auth_type: str = None) -> WorkspaceClient:
    auth_type = auth_type or os.environ.get("APP_AUTH_TYPE", "oauth_m2m")
    host = os.environ.get("DATABRICKS_HOST", "").strip()
    if not host.startswith("https://"):
        host = f"https://{host}"
    
    if auth_type == "pat":
        return WorkspaceClient(host=host, token=os.environ.get("DATABRICKS_TOKEN", ""))
    
    if auth_type == "oauth_m2m":
        config = Config(
            host=host,
            client_id=os.environ.get("DATABRICKS_CLIENT_ID", ""),
            client_secret=os.environ.get("DATABRICKS_CLIENT_SECRET", ""),
            auth_type="oauth-m2m",
        )
        return WorkspaceClient(config=config)
    
    if auth_type == "u2m_token_env":
        return WorkspaceClient(host=host, token=os.environ.get("DATABRICKS_ACCESS_TOKEN", ""))
    
    raise ValueError(f"Unknown auth_type: {auth_type}")
```

---

## Error Handling Patterns

```python
from databricks.sdk.core import DatabricksError

def classify_error(e: Exception) -> tuple:
    """Classify error: (category, retryable, message)"""
    if isinstance(e, DatabricksError):
        status = getattr(e, 'status_code', 0)
        if status == 401:
            return ("AUTHENTICATION_ERROR", False, "Check credentials")
        if status == 403:
            return ("PERMISSION_DENIED", False, "Check permissions")
        if status == 404:
            return ("NOT_FOUND", False, "Resource doesn't exist")
        if status == 429:
            return ("RATE_LIMITED", True, "Retry with backoff")
        if status >= 500:
            return ("SERVER_ERROR", True, "Retry")
    
    msg = str(e).lower()
    if "more than one authorization method" in msg:
        return ("AUTH_CONFLICT", False, "Use env -i")
    if "cannot configure default credentials" in msg:
        return ("CONFIG_ERROR", False, "Pass auth_type='oauth-m2m'")
    
    return ("UNKNOWN_ERROR", False, str(e))
```

---

## Retry Pattern

```python
import time
import random

def retry_with_backoff(operation, max_retries=3):
    for attempt in range(max_retries + 1):
        try:
            return operation()
        except Exception as e:
            category, retryable, _ = classify_error(e)
            if not retryable or attempt >= max_retries:
                raise
            backoff = (2 ** attempt) + random.uniform(0, 1)
            time.sleep(backoff)
```

---

## Validation Pattern

```python
def validate_connection(client: WorkspaceClient) -> bool:
    """Validate SDK connection."""
    try:
        me = client.current_user.me()
        print(f"Connected as: {me.user_name}")
        return True
    except Exception as e:
        print(f"Validation failed: {e}")
        return False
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

## Host Normalization

```python
def normalize_host(host: str) -> str:
    host = host.strip()
    if not host.startswith("https://") and not host.startswith("http://"):
        host = f"https://{host}"
    return host.rstrip("/")
```

---

## Troubleshooting

| Error | Cause | Solution |
|-------|-------|----------|
| `more than one authorization method configured` | Both PAT and M2M env vars set | Use `env -i` for clean environment |
| `cannot configure default credentials` | M2M Config without auth_type | Pass `auth_type="oauth-m2m"` to Config |
| `OAuth application with client_id not available` | Using M2M client_id for U2M | Use `DATABRICKS_U2M_CLIENT_ID` for U2M |
| `redirect_uri not registered` | URI mismatch | Verify exact match in App connections |
| Connection timeout | Network issues | Check connectivity to workspace |

---

## Implementation Learnings

1. **Config import:** Use `from databricks.sdk.config import Config`
2. **auth_type is critical for M2M:** Always pass `auth_type="oauth-m2m"`
3. **UserAgent is global:** Call `useragent.with_partner()` once before creating any client
4. **M2M auto-refreshes:** SDK handles token lifecycle automatically
5. **U2M requires manual refresh:** Implement refresh timer for long-running apps
6. **Host normalization:** SDK accepts both `https://host` and `host`, but be explicit

---

## SDK vs SQL Connectors

| Aspect | Python SDK | databricks-sql-connector |
|--------|------------|--------------------------|
| **Use case** | REST APIs (UC, Jobs, Clusters) | SQL queries via warehouse |
| **SQL Warehouse** | Not required | Required |
| **Package** | `databricks-sdk` | `databricks-sql-connector` |
| **User-Agent** | `useragent.with_partner()` | Connection parameter |
| **M2M auth** | `Config(auth_type="oauth-m2m")` | `OAuthM2MAuthProvider` |
