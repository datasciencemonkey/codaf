# Python SQLAlchemy (databricks-sqlalchemy) Authentication Patterns

Comprehensive authentication patterns for the **Databricks SQLAlchemy dialect** (`databricks-sqlalchemy`). Use for SQL access via SQLAlchemy with a SQL Warehouse (same compute as the Python SQL connector).

**Packages:** `pip install databricks-sqlalchemy databricks-sql-connector sqlalchemy databricks-sdk requests`

---

## PWAF Documentation Links

- [Partner Architecture Overview](https://databrickslabs.github.io/partner-architecture/)
- [Access & Authentication](https://databrickslabs.github.io/partner-architecture/isv-partners/lakehouse-patterns/access-auth/)
- [OAuth M2M](https://databrickslabs.github.io/partner-architecture/isv-partners/lakehouse-patterns/access-auth/oauth-m2m)
- [OAuth U2M](https://databrickslabs.github.io/partner-architecture/isv-partners/lakehouse-patterns/access-auth/oauth-u2m)
- [Telemetry Attribution](https://databrickslabs.github.io/partner-architecture/isv-partners/lakehouse-patterns/access-auth/telemetry)

---

## Authentication Decision Guide

```
ISV Integration Authentication Selection:

1. Is this for automated/unattended workloads (CI, jobs, services)?
   → OAuth M2M (Client Credentials) – RECOMMENDED
   
2. Is this for user-interactive flows (web app, desktop app)?
   → OAuth U2M with Custom OAuth App (PKCE) – RECOMMENDED
   
3. Is this for quick testing/development only?
   → PAT (Personal Access Token) – LIMITED USE
   
4. Is the OAuth token obtained externally (mobile app, web frontend)?
   → OAuth U2M Token-Env (pass pre-obtained token)
```

---

## Authentication Comparison

| Auth Type | Use Case | Token Lifetime | Refresh | PWAF Status |
|-----------|----------|---------------|---------|-------------|
| PAT | Testing/development | Configurable (90d default) | Manual regeneration | Limited |
| OAuth M2M | Production, automated | 1 hour | Re-authenticate via SDK | Recommended |
| OAuth U2M PKCE | User-interactive apps | 1 hour | Use refresh_token | Recommended |
| OAuth U2M Token-Env | Headless/CI | 1 hour | External refresh | Supported |

---

## CLIENT_ID Distinction (CRITICAL)

```
┌─────────────────────────────────────────────────────────────────────────────┐
│ DATABRICKS_CLIENT_ID vs DATABRICKS_U2M_CLIENT_ID                            │
├─────────────────────────────────────────────────────────────────────────────┤
│ DATABRICKS_CLIENT_ID:                                                       │
│   - Service Principal UUID for OAuth M2M (machine-to-machine)              │
│   - Created in: Workspace → Settings → Identity and access → Service       │
│     principals                                                              │
│   - Used with: DATABRICKS_CLIENT_SECRET                                    │
│                                                                             │
│ DATABRICKS_U2M_CLIENT_ID:                                                   │
│   - Custom OAuth Application client ID for OAuth U2M (user-to-machine)     │
│   - Created in: Account Console → Settings → App connections               │
│   - Used with: DATABRICKS_U2M_CLIENT_SECRET (if confidential app)          │
│                                                                             │
│ NEVER mix these – they serve completely different authentication flows.    │
└─────────────────────────────────────────────────────────────────────────────┘
```

---

## Token Lifetime Summary

| Token Type | Lifetime | Refresh Strategy |
|------------|----------|-----------------|
| PAT | Configurable (default 90 days) | Manual regeneration via workspace |
| OAuth M2M access_token | 1 hour | Re-call `Config.authenticate()` |
| OAuth U2M access_token | 1 hour | Use refresh_token or re-authenticate |
| OAuth U2M refresh_token | Up to 90 days | Request `offline_access` scope |

---

## Connection URL Format

```
databricks://token:<access_token>@<server_hostname>?http_path=<path>&catalog=<catalog>&schema=<schema>
```

| Component | Description | Example |
|-----------|-------------|---------|
| `server_hostname` | Workspace host without `https://` | `myworkspace.cloud.databricks.com` |
| `http_path` | SQL Warehouse HTTP path | `/sql/1.0/warehouses/abc123` |
| `catalog` | Optional default catalog | `main` |
| `schema` | Optional default schema | `default` |

---

## Redirect URI Reference

| Environment | Typical Redirect URI | Notes |
|-------------|---------------------|-------|
| Local laptop | `http://localhost:8080/callback` | Default for testing |
| Docker container | `http://host.docker.internal:8080/callback` | Bridge to host |
| Cloud-hosted | `https://yourapp.example.com/oauth/callback` | Must use HTTPS |
| Mobile app | `yourapp://oauth/callback` | Custom URL scheme |

**Must be registered** in Account Console → Settings → App connections → your OAuth app → Redirect URIs.

---

## Environment Variables Reference

**Common (all auth types):**
```bash
DATABRICKS_HOST          # Workspace URL (e.g., https://myworkspace.cloud.databricks.com)
DATABRICKS_HTTP_PATH     # SQL Warehouse HTTP path (e.g., /sql/1.0/warehouses/<id>)
DATABRICKS_CATALOG       # Optional: Default catalog (default: main)
DATABRICKS_SCHEMA        # Optional: Default schema (default: default)
```

**PAT:**
```bash
DATABRICKS_TOKEN         # Personal access token (starts with dapi...)
```

**OAuth M2M:**
```bash
DATABRICKS_CLIENT_ID     # Service Principal UUID
DATABRICKS_CLIENT_SECRET # OAuth secret for the service principal
```

**OAuth U2M Custom OAuth App:**
```bash
DATABRICKS_U2M_CLIENT_ID      # Custom OAuth app client ID
DATABRICKS_REDIRECT_URI       # Optional: Redirect URI (default: http://localhost:8080/callback)
DATABRICKS_U2M_CLIENT_SECRET  # Optional: Required if OAuth app is confidential
```

**OAuth U2M Token-Env:**
```bash
DATABRICKS_ACCESS_TOKEN  # Pre-obtained OAuth access token
```

**Multi-Auth Selector:**
```bash
APP_AUTH_TYPE            # pat | oauth_m2m | oauth_u2m
```

---

## Host Normalization

SQLAlchemy URL requires bare hostname (no `https://`):

```python
def normalize_host(host: str) -> str:
    return host.replace("https://", "").replace("http://", "").split("/")[0]
```

---

## User-Agent (Required for PWAF)

Format: `<isv-name>_<product-name>/<product-version>`

```python
USER_AGENT = "YourCompany_YourProduct/1.0.0"
engine = create_engine(url, connect_args={"user_agent_entry": USER_AGENT})
```

**Important:** Use `user_agent_entry` (not `_user_agent_entry` which is deprecated).

---

## Auth Type 1: Personal Access Token (PAT)

**Use case:** Testing, development.

```python
import os
from sqlalchemy import create_engine, text

USER_AGENT = "YourCompany_YourProduct/1.0.0"

host = os.environ["DATABRICKS_HOST"].replace("https://", "").split("/")[0]
http_path = os.environ["DATABRICKS_HTTP_PATH"]
token = os.environ["DATABRICKS_TOKEN"]
catalog = os.environ.get("DATABRICKS_CATALOG", "main")
schema = os.environ.get("DATABRICKS_SCHEMA", "default")

url = f"databricks://token:{token}@{host}?http_path={http_path}&catalog={catalog}&schema={schema}"
engine = create_engine(url, connect_args={"user_agent_entry": USER_AGENT})

with engine.connect() as conn:
    result = conn.execute(text("SELECT current_user()"))
    print(result.fetchall())
```

---

## Auth Type 2: OAuth M2M (Client Credentials)

**Use case:** Production, automated workloads.

```python
import os
from databricks.sdk.config import Config
from sqlalchemy import create_engine, text

USER_AGENT = "YourCompany_YourProduct/1.0.0"

# Get OAuth M2M token via SDK
host_url = os.environ["DATABRICKS_HOST"]
if not host_url.startswith("https://"):
    host_url = f"https://{host_url}"

config = Config(
    host=host_url,
    client_id=os.environ["DATABRICKS_CLIENT_ID"],
    client_secret=os.environ["DATABRICKS_CLIENT_SECRET"],
    auth_type="oauth-m2m",  # Required: prevents default credential resolution
)

# authenticate() returns headers dict, NOT an object with .token
headers = config.authenticate()
access_token = headers.get("Authorization", "").replace("Bearer ", "").strip()

# Build SQLAlchemy URL
host = os.environ["DATABRICKS_HOST"].replace("https://", "").split("/")[0]
http_path = os.environ["DATABRICKS_HTTP_PATH"]
url = f"databricks://token:{access_token}@{host}?http_path={http_path}&catalog=main&schema=default"

engine = create_engine(url, connect_args={"user_agent_entry": USER_AGENT})

with engine.connect() as conn:
    result = conn.execute(text("SELECT current_user()"))
    print(result.fetchall())
```

---

## Auth Type 3: OAuth U2M Custom OAuth App (PKCE)

**Use case:** User-interactive ISV applications.

```python
import os
import base64
import hashlib
import secrets
import string
import urllib.parse
from http.server import HTTPServer, BaseHTTPRequestHandler
from threading import Thread
from urllib.parse import parse_qs, urlparse
import requests
import webbrowser
from sqlalchemy import create_engine, text

USER_AGENT = "YourCompany_YourProduct/1.0.0"
DEFAULT_REDIRECT_URI = "http://localhost:8080/callback"

def _pkce_verifier_and_challenge():
    allowed = string.ascii_letters + string.digits + "-._~"
    code_verifier = "".join(secrets.choice(allowed) for _ in range(64))
    digest = hashlib.sha256(code_verifier.encode()).digest()
    code_challenge = base64.urlsafe_b64encode(digest).decode().rstrip("=")
    return code_verifier, code_challenge

def run_u2m_flow(host: str, client_id: str, redirect_uri: str = None, client_secret: str = None) -> dict:
    redirect_uri = redirect_uri or DEFAULT_REDIRECT_URI
    host = host.rstrip("/")
    if not host.startswith("https://"):
        host = "https://" + host
    
    code_verifier, code_challenge = _pkce_verifier_and_challenge()
    state = secrets.token_urlsafe(32)
    
    auth_url = f"{host}/oidc/v1/authorize?" + urllib.parse.urlencode({
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "scope": "all-apis",
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
        "state": state,
    })
    
    code_holder = []
    parsed = urlparse(redirect_uri)
    port = parsed.port or 8080
    
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            q = parse_qs(urlparse(self.path).query)
            code_holder.append(q.get("code", [None])[0])
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"Authentication successful. Close this window.")
        def log_message(self, *args): pass
    
    server = HTTPServer(("localhost", port), Handler)
    thread = Thread(target=server.handle_request, daemon=True)
    thread.start()
    webbrowser.open(auth_url)
    thread.join(timeout=120)
    
    if not code_holder or not code_holder[0]:
        raise RuntimeError("No authorization code received")
    
    data = {
        "grant_type": "authorization_code",
        "code": code_holder[0],
        "redirect_uri": redirect_uri,
        "client_id": client_id,
        "code_verifier": code_verifier,
    }
    if client_secret:
        data["client_secret"] = client_secret
    
    resp = requests.post(f"{host}/oidc/v1/token", data=data)
    resp.raise_for_status()
    return resp.json()

# Usage
tokens = run_u2m_flow(
    host=os.environ["DATABRICKS_HOST"],
    client_id=os.environ["DATABRICKS_U2M_CLIENT_ID"],  # Use U2M client ID
)
access_token = tokens["access_token"]

host = os.environ["DATABRICKS_HOST"].replace("https://", "").split("/")[0]
http_path = os.environ["DATABRICKS_HTTP_PATH"]
url = f"databricks://token:{access_token}@{host}?http_path={http_path}"
engine = create_engine(url, connect_args={"user_agent_entry": USER_AGENT})
```

---

## Auth Type 4: OAuth U2M Token-Env (Pre-obtained Token)

**Use case:** Headless environments, CI/CD, token from external flow.

```python
import os
from sqlalchemy import create_engine, text

USER_AGENT = "YourCompany_YourProduct/1.0.0"

host = os.environ["DATABRICKS_HOST"].replace("https://", "").split("/")[0]
http_path = os.environ["DATABRICKS_HTTP_PATH"]
access_token = os.environ["DATABRICKS_ACCESS_TOKEN"]

url = f"databricks://token:{access_token}@{host}?http_path={http_path}"
engine = create_engine(url, connect_args={"user_agent_entry": USER_AGENT})

with engine.connect() as conn:
    result = conn.execute(text("SELECT current_user()"))
    print(result.fetchall())
```

---

## Auth Isolation Testing

Run each auth type in an isolated environment to prevent credential conflicts:

```bash
# PAT only
env -i PATH="$PATH" HOME="$HOME" \
  DATABRICKS_HOST="https://myworkspace.cloud.databricks.com" \
  DATABRICKS_HTTP_PATH="/sql/1.0/warehouses/abc123" \
  DATABRICKS_TOKEN="dapi..." \
  python your_script.py

# OAuth M2M only
env -i PATH="$PATH" HOME="$HOME" \
  DATABRICKS_HOST="https://myworkspace.cloud.databricks.com" \
  DATABRICKS_HTTP_PATH="/sql/1.0/warehouses/abc123" \
  DATABRICKS_CLIENT_ID="<sp-uuid>" \
  DATABRICKS_CLIENT_SECRET="<secret>" \
  python your_script.py

# OAuth U2M (needs DISPLAY for browser)
env -i PATH="$PATH" HOME="$HOME" DISPLAY="$DISPLAY" USER="$USER" \
  DATABRICKS_HOST="https://myworkspace.cloud.databricks.com" \
  DATABRICKS_HTTP_PATH="/sql/1.0/warehouses/abc123" \
  DATABRICKS_U2M_CLIENT_ID="<client-id>" \
  python your_script.py
```

---

## Multi-Auth Pattern

Select auth type at runtime with a single codebase:

```python
import os
from databricks.sdk.config import Config
from sqlalchemy import create_engine, text

USER_AGENT = "YourCompany_YourProduct/1.0.0"

def get_engine():
    # Use APP_AUTH_TYPE to avoid conflict with SDK's internal auth_type parameter
    auth_type = os.environ.get("APP_AUTH_TYPE", "oauth_m2m").strip().lower()
    
    host = os.environ.get("DATABRICKS_HOST", "").strip()
    http_path = os.environ.get("DATABRICKS_HTTP_PATH", "").strip()
    server_hostname = host.replace("https://", "").split("/")[0]
    
    if auth_type == "pat":
        token = os.environ.get("DATABRICKS_TOKEN", "")
    elif auth_type == "oauth_m2m":
        config = Config(
            host=host if host.startswith("https://") else f"https://{host}",
            client_id=os.environ.get("DATABRICKS_CLIENT_ID", ""),
            client_secret=os.environ.get("DATABRICKS_CLIENT_SECRET", ""),
            auth_type="oauth-m2m",
        )
        headers = config.authenticate()
        token = headers.get("Authorization", "").replace("Bearer ", "").strip()
    elif auth_type == "oauth_u2m":
        # Run PKCE flow with DATABRICKS_U2M_CLIENT_ID
        token = run_u2m_flow(
            host=host,
            client_id=os.environ.get("DATABRICKS_U2M_CLIENT_ID", ""),
        )["access_token"]
    else:
        raise ValueError(f"Unknown auth type: {auth_type}")
    
    url = f"databricks://token:{token}@{server_hostname}?http_path={http_path}"
    return create_engine(url, connect_args={"user_agent_entry": USER_AGENT})
```

---

## Error Handling Patterns

### Error Classification

```python
def classify_error(error: Exception) -> tuple[str, str, bool]:
    """Classify error into (category, remediation, retryable)."""
    error_str = str(error).lower()
    
    if "401" in error_str or "unauthorized" in error_str:
        return ("auth", "Check credentials: verify token is valid and not expired.", False)
    
    if "403" in error_str or "permission_denied" in error_str:
        return ("permission", "Grant CAN_USE on warehouse, USE_CATALOG, USE_SCHEMA, SELECT on table.", False)
    
    if "404" in error_str or "not found" in error_str:
        return ("not_found", "Verify DATABRICKS_HOST and DATABRICKS_HTTP_PATH.", False)
    
    if "analysisexception" in error_str or "syntax error" in error_str:
        return ("syntax", "Review query for typos and invalid SQL.", False)
    
    if "429" in error_str or "rate limit" in error_str:
        return ("rate_limit", "Implement exponential backoff retry.", True)
    
    if "503" in error_str or "temporarily_unavailable" in error_str:
        return ("warehouse", "Warehouse starting. Wait and retry.", True)
    
    if "connection" in error_str and ("refused" in error_str or "timeout" in error_str):
        return ("network", "Check network connectivity.", True)
    
    return ("unknown", "Check error message.", False)
```

---

## Validation Query

```python
def validate_connection(engine):
    with engine.connect() as conn:
        result = conn.execute(text("""
            SELECT 
                current_user() AS user,
                current_catalog() AS catalog,
                current_schema() AS schema,
                current_timestamp() AS timestamp
        """))
        return dict(result.fetchone()._mapping)
```

---

## Troubleshooting

| Error | Cause | Solution |
|-------|-------|----------|
| `Can't load plugin: sqlalchemy.dialects:databricks` | Missing dialect package | `pip install databricks-sqlalchemy` |
| `'dict' object has no attribute 'token'` | Using `config.authenticate().token` | `authenticate()` returns headers dict; use `.get("Authorization", "").replace("Bearer ", "")` |
| `Parameter '_user_agent_entry' is deprecated` | Using old parameter name | Use `user_agent_entry` in `connect_args` |
| `OAuth application with client_id not available in account` | Using M2M client_id for U2M | Use `DATABRICKS_U2M_CLIENT_ID` for custom OAuth apps |
| `More than one authorization method configured` | PAT and M2M env vars both set | Run with isolated env (only vars for one auth type) |
| `401 Unauthorized` | Invalid or expired token | Regenerate PAT or re-authenticate for OAuth |
| `403 Permission Denied` | Missing access | Grant CAN_USE on warehouse, USE_CATALOG, USE_SCHEMA, SELECT on table |

---

## Implementation Learnings

1. **SDK Config Returns Headers Dict**: `Config.authenticate()` returns `{"Authorization": "Bearer <token>"}`, not an object with `.token`. Extract with `.get("Authorization", "").replace("Bearer ", "")`.

2. **Explicit auth_type for M2M**: Always set `auth_type="oauth-m2m"` in Config to prevent SDK from using default credential resolution.

3. **Use APP_AUTH_TYPE**: For multi-auth patterns, use `APP_AUTH_TYPE` instead of `DATABRICKS_AUTH_TYPE` to avoid conflict with SDK's internal `auth_type` parameter.

4. **CLIENT_ID Variables**: Use `DATABRICKS_CLIENT_ID` for service principals (M2M) and `DATABRICKS_U2M_CLIENT_ID` for custom OAuth apps (U2M). Never mix these.

5. **Host Normalization**: SQLAlchemy URL requires bare hostname. Always strip `https://` from host.

6. **Auth Isolation**: SDK picks up credentials from environment. Run tests with `env -i` to ensure clean environment.

7. **user_agent_entry Parameter**: Use `user_agent_entry` (not `_user_agent_entry`) in `connect_args`.

---

## Reference

- **Telemetry:** [telemetry-attribution.md](telemetry-attribution.md) – User-Agent format and validation.
- **Python SQL connector (raw):** [python-sql-connector-authentication.md](python-sql-connector-authentication.md) – Same auth types without SQLAlchemy.
