# Python Databricks Connect Authentication Patterns

Complete authentication patterns for Python integrations with Databricks using **Databricks Connect** (`databricks-connect`) for Spark workloads.

## Package

| Package | Use Case | Install | Notes |
|---------|----------|---------|-------|
| `databricks-connect` | Spark DataFrames, ML, ETL | `pip install "databricks-connect==18.0.*"` | Version must match DBR |

**Important:** Do NOT install PySpark separately; `databricks-connect` includes the matching version.

---

## Common Configuration

### Host Normalization

```python
import os

def _host_url():
    host = os.environ.get("DATABRICKS_HOST", "").strip()
    if not host:
        raise ValueError("Set DATABRICKS_HOST")
    return host if host.startswith("https://") else f"https://{host}"
```

### Compute Options

```python
def get_compute_config():
    serverless = os.environ.get("DATABRICKS_SERVERLESS_COMPUTE_ID", "").strip()
    if serverless:
        return {"serverless_compute_id": serverless or "auto"}
    
    cluster_id = os.environ.get("DATABRICKS_CLUSTER_ID", "").strip()
    if cluster_id:
        return {"cluster_id": cluster_id}
    
    # Derive from HTTP path
    path = os.environ.get("CLASSIC_COMPUTE_HTTP_PATH", "").strip()
    if path and "/" in path:
        return {"cluster_id": path.rsplit("/", 1)[-1]}
    
    raise ValueError("Set DATABRICKS_SERVERLESS_COMPUTE_ID or DATABRICKS_CLUSTER_ID")
```

---

## User-Agent Best Practices (Required)

### Format

```
<isv-name>_<product-name>/<product-version>
```

### Implementation

```python
from databricks.connect import DatabricksSession
from databricks.sdk.config import Config

USER_AGENT = "YourCompany_YourProduct/1.0.0"

config = Config(host=host, token=token, serverless_compute_id="auto")
spark = DatabricksSession.builder.sdkConfig(config).userAgent(USER_AGENT).getOrCreate()
```

**Important:** Use `.userAgent()` on the session builder. This is the correct method for Databricks Connect (not `product=` on Config).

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
**Status**: ⚠️ Limited – not sufficient alone for PWAF validation

### Configuration (environment variables)

| Variable | Required | Description | Where to find |
|----------|----------|-------------|---------------|
| `DATABRICKS_HOST` | Yes | Workspace URL | Workspace URL bar |
| `DATABRICKS_TOKEN` | Yes | Personal access token (starts with `dapi`) | Settings → Developer → Access tokens |
| `DATABRICKS_SERVERLESS_COMPUTE_ID` | Serverless | Set to `auto` | N/A |
| `DATABRICKS_CLUSTER_ID` | Classic | Cluster ID | Compute → Cluster details |

### Connection

```python
from databricks.connect import DatabricksSession
from databricks.sdk.config import Config

USER_AGENT = "YourCompany_YourProduct/1.0.0"

def get_spark_session_pat():
    host = _host_url()
    token = os.environ.get("DATABRICKS_TOKEN", "").strip()
    if not token:
        raise ValueError("Set DATABRICKS_TOKEN")
    
    config = Config(
        host=host,
        token=token,
        serverless_compute_id=os.environ.get("DATABRICKS_SERVERLESS_COMPUTE_ID", "auto"),
    )
    return DatabricksSession.builder.sdkConfig(config).userAgent(USER_AGENT).getOrCreate()
```

### Query Pattern

```python
spark = get_spark_session_pat()
df = spark.table("samples.nyctaxi.trips")
print(f"Row count: {df.count()}")
spark.stop()
```

---

## Auth Type 2: OAuth M2M (Client Credentials)

**Use case**: Automated jobs, service-to-service, production
**Status**: ✅ Recommended for production

### How it works

The SDK handles the OAuth client credentials flow automatically:
1. POSTs to `https://<host>/oidc/v1/token` with `grant_type=client_credentials`
2. Receives and caches `access_token`
3. Refreshes automatically before expiry

### Configuration (environment variables)

| Variable | Required | Description | Where to find |
|----------|----------|-------------|---------------|
| `DATABRICKS_HOST` | Yes | Workspace URL | Workspace URL bar |
| `DATABRICKS_CLIENT_ID` | Yes | Service principal UUID | Settings → Service principals |
| `DATABRICKS_CLIENT_SECRET` | Yes | OAuth secret | Same → OAuth secrets |
| `DATABRICKS_SERVERLESS_COMPUTE_ID` | Serverless | Set to `auto` | N/A |

### Connection

```python
from databricks.connect import DatabricksSession
from databricks.sdk.config import Config

USER_AGENT = "YourCompany_YourProduct/1.0.0"

def get_spark_session_m2m():
    host = _host_url()
    client_id = os.environ.get("DATABRICKS_CLIENT_ID", "").strip()
    client_secret = os.environ.get("DATABRICKS_CLIENT_SECRET", "").strip()
    
    if not client_id or not client_secret:
        raise ValueError("Set DATABRICKS_CLIENT_ID and DATABRICKS_CLIENT_SECRET")
    
    config = Config(
        host=host,
        client_id=client_id,
        client_secret=client_secret,
        auth_type="oauth-m2m",
        serverless_compute_id=os.environ.get("DATABRICKS_SERVERLESS_COMPUTE_ID", "auto"),
    )
    return DatabricksSession.builder.sdkConfig(config).userAgent(USER_AGENT).getOrCreate()
```

---

## Auth Type 3: OAuth U2M Custom OAuth App (Recommended for ISVs)

**Use case**: Interactive tools, desktop apps, user sign-in flows
**Status**: ✅ Recommended for ISVs

### Why Custom OAuth App for ISVs?

- **Custom branding** in consent screen (your company name)
- **Audit trail** shows your app name in Databricks logs
- **Scoped permissions** (not full account access)
- **Configurable redirect URIs** for your deployment

### Configuration (environment variables)

| Variable | Required | Description | Where to find |
|----------|----------|-------------|---------------|
| `DATABRICKS_HOST` | Yes | Workspace URL | Workspace URL bar |
| `DATABRICKS_U2M_CLIENT_ID` | Yes | Custom OAuth app client ID | Account Console → App connections |
| `DATABRICKS_U2M_CLIENT_SECRET` | If confidential | Custom OAuth app secret | Same |
| `DATABRICKS_REDIRECT_URI` | No | Redirect URI (default: `http://localhost:8080/callback`) | Must match registration |

> **Why `DATABRICKS_U2M_CLIENT_ID` not `DATABRICKS_CLIENT_ID`?**
> `DATABRICKS_CLIENT_ID` is reserved for the M2M service principal UUID. Using it for U2M custom OAuth app flows causes the SDK to see both M2M credentials and a PAT from `~/.databrickscfg` simultaneously, which triggers `"more than one authorization method configured"`.
>
> | Auth Type | Client ID var | Secret var | What SDK does if both set with PAT in profile |
> |-----------|---------------|------------|----------------------------------------------|
> | M2M | `DATABRICKS_CLIENT_ID` | `DATABRICKS_CLIENT_SECRET` | Conflict: `"more than one authorization method configured"` |
> | U2M Custom App | `DATABRICKS_U2M_CLIENT_ID` | `DATABRICKS_U2M_CLIENT_SECRET` | Safe — SDK ignores U2M vars; PKCE token used directly |
> | PAT | — | `DATABRICKS_TOKEN` | Token auth |

### PKCE Helper

```python
import base64
import hashlib
import secrets
import string
import urllib.parse
from http.server import HTTPServer, BaseHTTPRequestHandler
from threading import Thread
from urllib.parse import parse_qs, urlparse
import requests

DEFAULT_REDIRECT_URI = "http://localhost:8080/callback"

def _pkce_verifier_and_challenge():
    allowed = string.ascii_letters + string.digits + "-._~"
    verifier = "".join(secrets.choice(allowed) for _ in range(64))
    digest = hashlib.sha256(verifier.encode()).digest()
    challenge = base64.urlsafe_b64encode(digest).decode().rstrip("=")
    return verifier, challenge

def run_pkce_flow(host, client_id, redirect_uri=None, client_secret=None, scope="all-apis"):
    redirect_uri = redirect_uri or DEFAULT_REDIRECT_URI
    host = host.rstrip("/")
    if not host.startswith("https://"):
        host = "https://" + host
    
    verifier, challenge = _pkce_verifier_and_challenge()
    state = secrets.token_urlsafe(32)
    
    auth_url = f"{host}/oidc/v1/authorize?" + urllib.parse.urlencode({
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "scope": scope,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "state": state,
    })
    
    code_holder = []
    parsed = urlparse(redirect_uri)
    port = parsed.port or 8080
    path = parsed.path or "/callback"
    
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            req_path = urlparse(self.path).path
            if req_path == path:
                q = parse_qs(urlparse(self.path).query)
                code_holder.append(q.get("code", [None])[0])
                self.send_response(200)
                self.send_header("Content-type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write(b"<html><body><h1>Authentication Successful!</h1></body></html>")
            else:
                self.send_response(404)
                self.end_headers()
        def log_message(self, *args): pass
    
    server = HTTPServer(("localhost", port), Handler)
    thread = Thread(target=server.handle_request, daemon=True)
    thread.start()
    
    import webbrowser
    webbrowser.open(auth_url)
    thread.join(timeout=120)
    
    if not code_holder or not code_holder[0]:
        raise RuntimeError("No authorization code received")
    
    data = {
        "grant_type": "authorization_code",
        "code": code_holder[0],
        "redirect_uri": redirect_uri,
        "client_id": client_id,
        "code_verifier": verifier,
    }
    if client_secret:
        data["client_secret"] = client_secret
    
    resp = requests.post(f"{host}/oidc/v1/token", data=data,
                        headers={"Content-Type": "application/x-www-form-urlencoded"})
    resp.raise_for_status()
    return resp.json()
```

### Connection with Custom OAuth App

```python
from databricks.connect import DatabricksSession
from databricks.sdk.config import Config

USER_AGENT = "YourCompany_YourProduct/1.0.0"

def get_spark_session_u2m_custom():
    host = os.environ.get("DATABRICKS_HOST", "").strip()
    client_id = os.environ.get("DATABRICKS_U2M_CLIENT_ID", "").strip()
    redirect_uri = os.environ.get("DATABRICKS_REDIRECT_URI", "").strip() or DEFAULT_REDIRECT_URI
    client_secret = os.environ.get("DATABRICKS_U2M_CLIENT_SECRET", "").strip() or None

    if not host or not client_id:
        raise ValueError("Set DATABRICKS_HOST and DATABRICKS_U2M_CLIENT_ID")
    
    tokens = run_pkce_flow(host, client_id, redirect_uri, client_secret)
    access_token = tokens.get("access_token")
    
    host_url = host if host.startswith("https://") else f"https://{host}"
    config = Config(
        host=host_url,
        token=access_token,
        serverless_compute_id=os.environ.get("DATABRICKS_SERVERLESS_COMPUTE_ID", "auto"),
    )
    return DatabricksSession.builder.sdkConfig(config).userAgent(USER_AGENT).getOrCreate()
```

---

## Auth Type 4: OAuth U2M (Built-in OAuth App)

**Use case**: Quick testing only
**Status**: ⚠️ Not recommended for ISVs (use Custom OAuth App instead)

### Configuration

| Variable | Required | Description |
|----------|----------|-------------|
| `DATABRICKS_HOST` | Yes | Workspace URL |

**Auth isolation:** Do NOT set `DATABRICKS_CLIENT_ID` for this flow.

### Connection

```python
from databricks.connect import DatabricksSession
from databricks.sdk.config import Config

USER_AGENT = "YourCompany_YourProduct/1.0.0"

def get_spark_session_external_browser():
    host = _host_url()
    
    # Remove any M2M credentials to use built-in app
    saved = {}
    for key in ("DATABRICKS_CLIENT_ID", "DATABRICKS_CLIENT_SECRET", "DATABRICKS_TOKEN"):
        if key in os.environ:
            saved[key] = os.environ.pop(key)
    
    try:
        cfg = Config(host=host, auth_type="external-browser")
        provider = cfg.authenticate()
        headers = provider() if callable(provider) else provider
        token = headers.get("Authorization", "").replace("Bearer ", "").strip()
        
        config = Config(
            host=host,
            token=token,
            serverless_compute_id=os.environ.get("DATABRICKS_SERVERLESS_COMPUTE_ID", "auto"),
        )
        return DatabricksSession.builder.sdkConfig(config).userAgent(USER_AGENT).getOrCreate()
    finally:
        for key, value in saved.items():
            os.environ[key] = value
```

---

## Auth Type 5: OAuth Token Pass-through (U2M Token-Env)

**Use case**: Pre-obtained tokens from hosted OAuth flows or CI/CD
**Status**: ✅ Supported

### Configuration

| Variable | Required | Description |
|----------|----------|-------------|
| `DATABRICKS_HOST` | Yes | Workspace URL |
| `DATABRICKS_ACCESS_TOKEN` | Yes | Pre-obtained OAuth access token |

### Connection

```python
from databricks.connect import DatabricksSession
from databricks.sdk.config import Config

USER_AGENT = "YourCompany_YourProduct/1.0.0"

def get_spark_session_token_env():
    host = _host_url()
    token = os.environ.get("DATABRICKS_ACCESS_TOKEN", "").strip() or \
            os.environ.get("DATABRICKS_TOKEN", "").strip()
    
    if not token:
        raise ValueError("Set DATABRICKS_ACCESS_TOKEN or DATABRICKS_TOKEN")
    
    config = Config(
        host=host,
        token=token,
        serverless_compute_id=os.environ.get("DATABRICKS_SERVERLESS_COMPUTE_ID", "auto"),
    )
    return DatabricksSession.builder.sdkConfig(config).userAgent(USER_AGENT).getOrCreate()
```

---

## Session Factory Pattern

```python
from databricks.connect import DatabricksSession
from databricks.sdk.config import Config

class AuthType:
    PAT = "pat"
    OAUTH_M2M = "oauth_m2m"
    OAUTH_U2M = "oauth_u2m"
    TOKEN_ENV = "token_env"

class DatabricksSessionFactory:
    def __init__(self, user_agent="YourCompany_YourProduct/1.0.0"):
        self.user_agent = user_agent
    
    def create_session(self, auth_type, **kwargs):
        host = _host_url()
        compute_kw = {"serverless_compute_id": os.environ.get("DATABRICKS_SERVERLESS_COMPUTE_ID", "auto")}
        
        if auth_type == AuthType.PAT:
            config = Config(host=host, token=kwargs.get("token"), **compute_kw)
        
        elif auth_type == AuthType.OAUTH_M2M:
            config = Config(
                host=host,
                client_id=kwargs.get("client_id"),
                client_secret=kwargs.get("client_secret"),
                auth_type="oauth-m2m",
                **compute_kw
            )
        
        elif auth_type == AuthType.OAUTH_U2M:
            tokens = run_pkce_flow(host, kwargs.get("client_id"), kwargs.get("redirect_uri"))
            config = Config(host=host, token=tokens.get("access_token"), **compute_kw)
        
        elif auth_type == AuthType.TOKEN_ENV:
            config = Config(host=host, token=kwargs.get("token"), **compute_kw)
        
        else:
            raise ValueError(f"Unknown auth type: {auth_type}")
        
        return DatabricksSession.builder.sdkConfig(config).userAgent(self.user_agent).getOrCreate()
```

---

## Authentication Method Comparison

| Method | PWAF Status | Secrets Required | Auto-Refresh | Browser | Use Case |
|--------|-------------|------------------|--------------|---------|----------|
| PAT | ⚠️ Limited | Yes (token) | No | No | Testing only |
| OAuth M2M | ✅ Recommended | Yes (secret) | **Yes** (SDK) | No | Automated/service |
| U2M Custom OAuth | ✅ Recommended | Yes (secret) | No | **Yes** | ISV interactive |
| U2M Token-Env | ✅ Supported | Yes (token) | No | No | Pre-obtained tokens |
| U2M Built-in | ⚠️ Not for ISVs | No | **Yes** (SDK) | **Yes** | Quick testing only |

---

## Troubleshooting

| Error | Cause | Solution |
|-------|-------|----------|
| `No compute found` | Missing compute config | Set `DATABRICKS_SERVERLESS_COMPUTE_ID=auto` |
| `401 Unauthorized` | Invalid credentials | Check token or OAuth secrets |
| `403 Forbidden` | Missing permissions | Grant SP access to compute |
| `Version mismatch` | Package doesn't match DBR | Install matching version |
| `external-browser` fails | M2M client_id set | Unset `DATABRICKS_CLIENT_ID` |
| `Connection refused` | Cluster not running | Start cluster or use serverless |

---

## Environment Variables Reference

| Variable | Auth Types | Description |
|----------|-----------|-------------|
| `DATABRICKS_HOST` | All | Workspace URL |
| `DATABRICKS_SERVERLESS_COMPUTE_ID` | All | Serverless compute ID (set to `auto`) |
| `DATABRICKS_CLUSTER_ID` | All | Classic cluster ID |
| `DATABRICKS_TOKEN` | PAT, Token-Env | Personal access token or OAuth token |
| `DATABRICKS_CLIENT_ID` | M2M only | M2M service principal UUID — **do not use for U2M** |
| `DATABRICKS_CLIENT_SECRET` | M2M only | M2M service principal OAuth secret |
| `DATABRICKS_U2M_CLIENT_ID` | U2M Custom | Custom OAuth app client ID from App connections |
| `DATABRICKS_U2M_CLIENT_SECRET` | U2M Custom (confidential) | Custom OAuth app secret |
| `DATABRICKS_REDIRECT_URI` | U2M Custom | Redirect URI (default: `http://localhost:8080/callback`) |
| `DATABRICKS_ACCESS_TOKEN` | Token-Env | Pre-obtained OAuth access token |
| `APP_AUTH_TYPE` | All | App-level auth selector: `pat`, `oauth_m2m`, `u2m_custom_oauth_app` |

---

## Config Parameters Reference

### databricks.sdk.config.Config Options

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `host` | str | Yes | Workspace URL (include `https://`) |
| `token` | str | PAT, U2M | Personal access token or OAuth token |
| `client_id` | str | M2M | Service principal UUID |
| `client_secret` | str | M2M | Service principal OAuth secret |
| `auth_type` | str | M2M | Set to `"oauth-m2m"` for M2M flow |
| `serverless_compute_id` | str | Serverless | Set to `"auto"` |
| `cluster_id` | str | Classic | Cluster ID |

### DatabricksSession.builder Methods

| Method | Description |
|--------|-------------|
| `.sdkConfig(config)` | Pass SDK Config object |
| `.userAgent(entry)` | **Required for PWAF** |
| `.getOrCreate()` | Create or get session |

---

## Redirect URI Reference

| Scenario | Default URI | Notes |
|----------|-------------|-------|
| Custom OAuth app | `http://localhost:8080/callback` | Python default |
| Configured | `DATABRICKS_REDIRECT_URI` | Must match App connections |
| SDK external-browser | Dynamic port | SDK picks available port |

---

## Auth Isolation

Use `env -i` to test each auth type with a clean environment:

```bash
# PAT
env -i PATH=$PATH HOME=$HOME \
  DATABRICKS_HOST=$DATABRICKS_HOST \
  DATABRICKS_TOKEN=$DATABRICKS_TOKEN \
  DATABRICKS_SERVERLESS_COMPUTE_ID=auto \
  python script.py

# M2M
env -i PATH=$PATH HOME=$HOME \
  DATABRICKS_HOST=$DATABRICKS_HOST \
  DATABRICKS_CLIENT_ID=$DATABRICKS_CLIENT_ID \
  DATABRICKS_CLIENT_SECRET=$DATABRICKS_CLIENT_SECRET \
  DATABRICKS_SERVERLESS_COMPUTE_ID=auto \
  python script.py

# U2M Custom OAuth
env -i PATH=$PATH HOME=$HOME \
  DATABRICKS_HOST=$DATABRICKS_HOST \
  DATABRICKS_U2M_CLIENT_ID=$DATABRICKS_U2M_CLIENT_ID \
  DATABRICKS_U2M_CLIENT_SECRET=$DATABRICKS_U2M_CLIENT_SECRET \
  DATABRICKS_SERVERLESS_COMPUTE_ID=auto \
  python script.py
```

---

## Error Handling Pattern

```python
def classify_error(error):
    msg = str(error).lower()
    
    if "401" in msg or "unauthorized" in msg:
        return {"type": "AUTH_ERROR", "retryable": False, "action": "Check credentials"}
    if "403" in msg or "forbidden" in msg:
        return {"type": "PERMISSION_DENIED", "retryable": False, "action": "Grant access"}
    if "429" in msg or "rate limit" in msg:
        return {"type": "RATE_LIMITED", "retryable": True, "action": "Backoff and retry"}
    if "503" in msg or "unavailable" in msg:
        return {"type": "UNAVAILABLE", "retryable": True, "action": "Wait and retry"}
    if "connection" in msg or "network" in msg:
        return {"type": "NETWORK_ERROR", "retryable": True, "action": "Check connectivity"}
    return {"type": "UNKNOWN", "retryable": False, "action": "Check error details"}
```

---

## Retry Pattern

```python
import time

def execute_with_retry(func, max_retries=3):
    backoff = 1.0
    for attempt in range(max_retries + 1):
        try:
            return func()
        except Exception as e:
            info = classify_error(e)
            if not info.get("retryable") or attempt >= max_retries:
                raise
            print(f"Retry {attempt + 1}/{max_retries} in {backoff}s")
            time.sleep(backoff)
            backoff = min(backoff * 2, 30.0)
```
