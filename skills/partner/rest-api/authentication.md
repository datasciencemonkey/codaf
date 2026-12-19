# REST API Authentication Patterns

Complete authentication patterns for direct HTTP/REST API integrations with Databricks. These patterns work with any programming language.

## Overview

The Databricks REST API is the foundation for all integrations. SDKs, CLIs, and drivers are built on top of these APIs.

**Base URL**: `https://<workspace-host>/api/2.0/` (or `/api/2.1/` for newer APIs)

---

## Common Headers

| Header | Description | Required |
|--------|-------------|----------|
| `Authorization` | Bearer token (PAT or OAuth) | Yes |
| `User-Agent` | Partner telemetry | Yes (for partners) |
| `Content-Type` | `application/json` for POST/PUT | For requests with body |

---

## User-Agent Best Practices (Required)

### Format

```
<isv-name>_<product-name>/<product-version>
```

### Example Header

```
User-Agent: YourCompany_YourProduct/1.0.0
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

### cURL

```bash
curl -X GET "https://<host>/api/2.0/clusters/list" \
  -H "Authorization: Bearer dapi..." \
  -H "User-Agent: YourCompany_YourProduct/1.0.0"
```

### Python (requests)

```python
import requests

def call_api_with_pat(host, token, endpoint, user_agent, method="GET", data=None):
    url = f"https://{host}/api/2.0/{endpoint}"
    
    headers = {
        "Authorization": f"Bearer {token}",
        "User-Agent": user_agent,
        "Content-Type": "application/json"
    }
    
    if method == "GET":
        response = requests.get(url, headers=headers)
    elif method == "POST":
        response = requests.post(url, headers=headers, json=data)
    
    response.raise_for_status()
    return response.json()

# Usage
result = call_api_with_pat(
    host="myworkspace.cloud.databricks.com",
    token="dapi...",
    endpoint="clusters/list",
    user_agent="YourCompany_YourProduct/1.0.0"
)
print(result)
```

### Java (HttpClient)

```java
import java.net.http.*;
import java.net.URI;

public class DatabricksAPI {
    private final String host;
    private final String token;
    private final String userAgent;
    private final HttpClient client;
    
    public DatabricksAPI(String host, String token, String userAgent) {
        this.host = host;
        this.token = token;
        this.userAgent = userAgent;
        this.client = HttpClient.newHttpClient();
    }
    
    public String callAPI(String endpoint) throws Exception {
        HttpRequest request = HttpRequest.newBuilder()
            .uri(URI.create("https://" + host + "/api/2.0/" + endpoint))
            .header("Authorization", "Bearer " + token)
            .header("User-Agent", userAgent)
            .GET()
            .build();
        
        HttpResponse<String> response = client.send(
            request, 
            HttpResponse.BodyHandlers.ofString()
        );
        
        if (response.statusCode() >= 400) {
            throw new RuntimeException("API error: " + response.statusCode());
        }
        
        return response.body();
    }
}
```

### Node.js (fetch)

```javascript
async function callAPIWithPAT(host, token, endpoint, userAgent) {
    const response = await fetch(`https://${host}/api/2.0/${endpoint}`, {
        method: 'GET',
        headers: {
            'Authorization': `Bearer ${token}`,
            'User-Agent': userAgent
        }
    });
    
    if (!response.ok) {
        throw new Error(`API error: ${response.status}`);
    }
    
    return response.json();
}

// Usage
const result = await callAPIWithPAT(
    'myworkspace.cloud.databricks.com',
    'dapi...',
    'clusters/list',
    'YourCompany_YourProduct/1.0.0'
);
```

### UI Fields

| Field | Type | Required | Validation |
|-------|------|----------|------------|
| Token | Password | Yes | Non-empty, starts with `dapi` |

---

## Auth Type 2: OAuth M2M (Client Credentials)

**Use case**: Automated jobs, service-to-service, production  
**Status**: Recommended for production

### Step 1: Get OAuth Token

```bash
# Token endpoint
curl -X POST "https://<host>/oidc/v1/token" \
  -u "<client-id>:<client-secret>" \
  -d "grant_type=client_credentials" \
  -d "scope=all-apis"
```

**Response:**
```json
{
  "access_token": "eyJ...",
  "token_type": "Bearer",
  "expires_in": 3600
}
```

### Step 2: Call API with OAuth Token

```bash
curl -X GET "https://<host>/api/2.0/clusters/list" \
  -H "Authorization: Bearer eyJ..." \
  -H "User-Agent: YourCompany_YourProduct/1.0.0"
```

### Python Implementation

```python
import requests
from datetime import datetime, timedelta

class OAuthM2MClient:
    def __init__(self, host, client_id, client_secret, user_agent):
        self.host = host
        self.client_id = client_id
        self.client_secret = client_secret
        self.user_agent = user_agent
        self.token = None
        self.token_expiry = None
    
    def get_token(self):
        """Get or refresh OAuth token."""
        # Return cached token if valid
        if self.token and self.token_expiry:
            if datetime.now() < self.token_expiry - timedelta(minutes=5):
                return self.token
        
        # Request new token
        token_url = f"https://{self.host}/oidc/v1/token"
        
        response = requests.post(
            token_url,
            auth=(self.client_id, self.client_secret),
            data={
                "grant_type": "client_credentials",
                "scope": "all-apis"
            }
        )
        response.raise_for_status()
        
        data = response.json()
        self.token = data["access_token"]
        self.token_expiry = datetime.now() + timedelta(seconds=data["expires_in"])
        
        return self.token
    
    def call_api(self, endpoint, method="GET", data=None):
        """Call Databricks API with OAuth token."""
        url = f"https://{self.host}/api/2.0/{endpoint}"
        token = self.get_token()
        
        headers = {
            "Authorization": f"Bearer {token}",
            "User-Agent": self.user_agent,
            "Content-Type": "application/json"
        }
        
        if method == "GET":
            response = requests.get(url, headers=headers)
        elif method == "POST":
            response = requests.post(url, headers=headers, json=data)
        elif method == "PUT":
            response = requests.put(url, headers=headers, json=data)
        elif method == "DELETE":
            response = requests.delete(url, headers=headers)
        
        response.raise_for_status()
        return response.json() if response.text else None

# Usage
client = OAuthM2MClient(
    host="myworkspace.cloud.databricks.com",
    client_id="<service-principal-uuid>",
    client_secret="<oauth-secret>",
    user_agent="YourCompany_YourProduct/1.0.0"
)

# List clusters
clusters = client.call_api("clusters/list")

# Create a job
job = client.call_api("jobs/create", method="POST", data={
    "name": "My Job",
    "tasks": [...]
})
```

### Java Implementation

```java
import java.net.http.*;
import java.net.URI;
import java.time.Instant;
import java.util.Base64;
import com.google.gson.*;

public class OAuthM2MClient {
    private final String host;
    private final String clientId;
    private final String clientSecret;
    private final String userAgent;
    private final HttpClient client;
    private String token;
    private Instant tokenExpiry;
    
    public OAuthM2MClient(String host, String clientId, String clientSecret, String userAgent) {
        this.host = host;
        this.clientId = clientId;
        this.clientSecret = clientSecret;
        this.userAgent = userAgent;
        this.client = HttpClient.newHttpClient();
    }
    
    private String getToken() throws Exception {
        // Return cached token if valid
        if (token != null && tokenExpiry != null) {
            if (Instant.now().isBefore(tokenExpiry.minusSeconds(300))) {
                return token;
            }
        }
        
        // Request new token
        String auth = Base64.getEncoder().encodeToString(
            (clientId + ":" + clientSecret).getBytes()
        );
        
        HttpRequest request = HttpRequest.newBuilder()
            .uri(URI.create("https://" + host + "/oidc/v1/token"))
            .header("Authorization", "Basic " + auth)
            .header("Content-Type", "application/x-www-form-urlencoded")
            .POST(HttpRequest.BodyPublishers.ofString(
                "grant_type=client_credentials&scope=all-apis"
            ))
            .build();
        
        HttpResponse<String> response = client.send(
            request, 
            HttpResponse.BodyHandlers.ofString()
        );
        
        JsonObject json = JsonParser.parseString(response.body()).getAsJsonObject();
        token = json.get("access_token").getAsString();
        int expiresIn = json.get("expires_in").getAsInt();
        tokenExpiry = Instant.now().plusSeconds(expiresIn);
        
        return token;
    }
    
    public String callAPI(String endpoint) throws Exception {
        HttpRequest request = HttpRequest.newBuilder()
            .uri(URI.create("https://" + host + "/api/2.0/" + endpoint))
            .header("Authorization", "Bearer " + getToken())
            .header("User-Agent", userAgent)
            .GET()
            .build();
        
        HttpResponse<String> response = client.send(
            request, 
            HttpResponse.BodyHandlers.ofString()
        );
        
        return response.body();
    }
}
```

### UI Fields

| Field | Type | Required | Validation |
|-------|------|----------|------------|
| Client ID | Text | Yes | UUID format |
| Client Secret | Password | Yes | Non-empty |

---

## Auth Type 3: OAuth U2M (User-to-Machine) — Three Flows

**Use case**: Interactive user sign-in for desktop apps, or pre-obtained token pass-through.
**Status**: Supported — browser flows require a display; token-env works in headless/CI.

The token can come from three flows, each with a dedicated example script. Once obtained, use
the access_token as `Authorization: Bearer <token>` on every REST request.

See [skills/u2m/SKILL.md](../skills/u2m/SKILL.md) for full flow details and configuration.

### Flow 3a: SDK External-Browser (Built-in App)

Uses the Databricks SDK's built-in `databricks-cli` OAuth app. No custom app needed.

**Example script:** `rest_api_u2m_external_browser_example.py`

```python
from databricks.sdk import WorkspaceClient
from databricks.sdk.config import Config

config = Config(host="https://myworkspace.cloud.databricks.com", auth_type="external-browser")
headers = config.authenticate()
token = headers["Authorization"].split(" ")[1]

import requests

def call_api(host, token, endpoint, user_agent):
    url = f"https://{host}/api/2.0/{endpoint}"
    headers = {
        "Authorization": f"Bearer {token}",
        "User-Agent": user_agent,
    }
    response = requests.get(url, headers=headers)
    response.raise_for_status()
    return response.json()

result = call_api("myworkspace.cloud.databricks.com", token, "clusters/list",
                  "YourCompany_YourProduct/1.0.0")
```

**Environment:** Do NOT set `DATABRICKS_CLIENT_ID` or `DATABRICKS_CLIENT_SECRET`. Unset them
in code if they may be present. SDK caches tokens in `~/.databricks/token-cache.json`.

### Flow 3b: Custom OAuth App (PKCE + Redirect URI)

Uses your registered OAuth app (Settings → Developer / App connections) with PKCE.

**Example script:** `rest_api_u2m_custom_oauth_app_example.py`

```python
import hashlib, base64, secrets, webbrowser, requests
from http.server import HTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlencode, parse_qs, urlparse

host = "myworkspace.cloud.databricks.com"
client_id = "<your-u2m-client-id>"       # DATABRICKS_U2M_CLIENT_ID
redirect_uri = "http://localhost:8080/callback"  # DATABRICKS_REDIRECT_URI

# Step 1: Generate PKCE pair
code_verifier = secrets.token_urlsafe(64)
code_challenge = base64.urlsafe_b64encode(
    hashlib.sha256(code_verifier.encode()).digest()
).rstrip(b"=").decode()
state = secrets.token_urlsafe(16)

# Step 2: Open browser to authorize URL
auth_url = f"https://{host}/oidc/v1/authorize?" + urlencode({
    "response_type": "code", "client_id": client_id,
    "redirect_uri": redirect_uri, "scope": "all-apis",
    "code_challenge": code_challenge, "code_challenge_method": "S256",
    "state": state,
})
webbrowser.open(auth_url)

# Step 3: Start local server to receive callback
auth_code = None
class CallbackHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        nonlocal auth_code
        qs = parse_qs(urlparse(self.path).query)
        auth_code = qs.get("code", [None])[0]
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"Authentication successful. Close this window.")
    def log_message(self, format, *args):
        pass

server = HTTPServer(("localhost", 8080), CallbackHandler)
server.timeout = 120  # CRITICAL: without this, handle_request() blocks forever

from threading import Thread
thread = Thread(target=server.handle_request, daemon=True)
thread.start()
thread.join(timeout=125)
try:
    server.server_close()  # Use server_close(), NOT server.shutdown() (hangs with handle_request)
except Exception:
    pass

# Step 4: Exchange code for token
token_resp = requests.post(f"https://{host}/oidc/v1/token", data={
    "grant_type": "authorization_code", "code": auth_code,
    "redirect_uri": redirect_uri, "client_id": client_id,
    "code_verifier": code_verifier,
})
token_resp.raise_for_status()
access_token = token_resp.json()["access_token"]
```

**Environment:** Uses `DATABRICKS_U2M_CLIENT_ID` / `DATABRICKS_U2M_CLIENT_SECRET` (not
`DATABRICKS_CLIENT_ID`) to avoid conflicts with M2M credentials.

### Flow 3c: Token Pass-through (Pre-obtained Token)

Token from CLI, hosted callback, refresh_token exchange, or prior browser flow.

**Example script:** `rest_api_u2m_token_env_example.py`

```python
import os, requests

token = os.environ.get("DATABRICKS_ACCESS_TOKEN") or os.environ["DATABRICKS_TOKEN"]
host = os.environ["DATABRICKS_HOST"]

response = requests.get(
    f"https://{host}/api/2.0/clusters/list",
    headers={
        "Authorization": f"Bearer {token}",
        "User-Agent": "YourCompany_YourProduct/1.0.0",
    },
)
response.raise_for_status()
print(response.json())
```

### cURL (any token source)

```bash
# Get token from Databricks CLI
TOKEN=$(databricks auth token --host https://<host>)

# Use token
curl -X GET "https://<host>/api/2.0/clusters/list" \
  -H "Authorization: Bearer $TOKEN" \
  -H "User-Agent: YourCompany_YourProduct/1.0.0"
```

### UI Fields (for ISV connector UI)

| Field | Type | Required | Applies to | Validation |
|-------|------|----------|-----------|------------|
| Auth Method | Dropdown | Yes | All | `built-in-browser` / `custom-app-browser` / `token` |
| Client ID | Text | Flow 3b only | custom-app | UUID format, from App connections |
| Client Secret | Password | Flow 3b (if confidential) | custom-app | Non-empty |
| Redirect URI | Text | Flow 3b (optional) | custom-app | Valid URL; default `http://localhost:8080/callback` |
| Access Token | Password | Flow 3c only | token | Valid JWT, starts with `ey` |

---

## Common API Endpoints

| API | Endpoint | Method |
|-----|----------|--------|
| List Clusters | `/api/2.0/clusters/list` | GET |
| List Warehouses | `/api/2.0/sql/warehouses` | GET |
| Execute SQL | `/api/2.0/sql/statements` | POST |
| List Jobs | `/api/2.1/jobs/list` | GET |
| Run Job | `/api/2.1/jobs/run-now` | POST |
| Unity Catalog Tables | `/api/2.1/unity-catalog/tables` | GET |
| Get UC table by full name | `GET /api/2.1/unity-catalog/tables/<catalog>.<schema>.<table>` | GET |
| Current User | `/api/2.0/preview/scim/v2/Me` | GET |

**Recommended validation tests:** (1) Get UC table by full name – no warehouse required. (2) Statement Execution API – `POST /api/2.0/sql/statements` with `warehouse_id` and SQL. Use these two to validate PAT, M2M, and U2M flows.

---

## SQL Statement Execution API

For executing SQL queries via REST API:

```python
def execute_sql(client, warehouse_id, statement):
    """Execute SQL via Statement Execution API."""
    
    # Submit statement
    response = client.call_api("sql/statements", method="POST", data={
        "warehouse_id": warehouse_id,
        "statement": statement,
        "wait_timeout": "30s"
    })
    
    statement_id = response["statement_id"]
    status = response["status"]["state"]
    
    # Poll for completion if needed
    while status in ["PENDING", "RUNNING"]:
        response = client.call_api(f"sql/statements/{statement_id}")
        status = response["status"]["state"]
    
    if status == "SUCCEEDED":
        return response["result"]
    else:
        raise Exception(f"Statement failed: {response['status']}")

# Usage
result = execute_sql(
    client,
    warehouse_id="abc123",
    statement="SELECT * FROM main.default.my_table LIMIT 10"
)
```

---

## Error Handling

### HTTP Status Codes

| Code | Meaning | Action |
|------|---------|--------|
| 200 | Success | Process response |
| 400 | Bad Request | Check request body/params |
| 401 | Unauthorized | Token invalid/expired |
| 403 | Forbidden | Missing permissions |
| 404 | Not Found | Check endpoint/resource ID |
| 429 | Rate Limited | Implement backoff/retry |
| 500 | Server Error | Retry with backoff |

### Retry Logic

```python
import time
from functools import wraps

def retry_with_backoff(max_retries=3, base_delay=1):
    def decorator(func):
        @wraps(func)
        def wrapper(*args, **kwargs):
            for attempt in range(max_retries):
                try:
                    return func(*args, **kwargs)
                except requests.HTTPError as e:
                    if e.response.status_code == 429:
                        delay = base_delay * (2 ** attempt)
                        time.sleep(delay)
                    elif e.response.status_code >= 500:
                        delay = base_delay * (2 ** attempt)
                        time.sleep(delay)
                    else:
                        raise
            return func(*args, **kwargs)
        return wrapper
    return decorator

@retry_with_backoff(max_retries=3)
def call_api(client, endpoint):
    return client.call_api(endpoint)
```

---

## Authentication Method Comparison

| Method | Production Ready | Secrets Required | Auto-Refresh | Custom OAuth App | Use Case |
|--------|-----------------|------------------|--------------|-----------------|----------|
| PAT | No | Yes (token) | No | N/A | Testing only |
| OAuth M2M | **Yes** | Yes (secret) | Manual | N/A | Automated/service |
| U2M Built-in Browser | Yes | No | Yes (SDK cache) | No | Interactive dev, demos |
| U2M Custom App Browser | Yes | Optional (secret) | Yes (SDK cache) | **Yes** | ISV desktop apps |
| U2M Token Pass-through | Yes | Yes (token) | No | N/A | Headless/CI, hosted callback |

---

## Troubleshooting

| Error | Cause | Solution |
|-------|-------|----------|
| `401 Unauthorized` | Invalid/expired token | Refresh token or check credentials; OAuth tokens expire in ~1 hour |
| `403 Forbidden` | Missing permissions | Grant access to resource |
| `404 Not Found` | Wrong endpoint | Check API version and path |
| `429 Too Many Requests` | Rate limited | Implement exponential backoff |
| `SSL Error` | Certificate issues | Verify CA certificates |
| `"OAuth application with client_id not available"` | Using M2M service principal client_id for U2M browser flow | Use `DATABRICKS_U2M_CLIENT_ID` (custom OAuth app from App connections) or no client_id (SDK built-in app) |
| `"redirect_uri not registered"` | Redirect URI mismatch with registered URI in App connections | Ensure `DATABRICKS_REDIRECT_URI` matches exactly; for Java SDK built-in app use `http://localhost:8020` |
| `"more than one authorization method configured"` | Multiple auth env vars present (e.g. DATABRICKS_TOKEN + CLIENT_ID) | Use `env -i` to isolate; only pass required vars for the chosen auth type |
| SDK returns no token (external-browser) | `DATABRICKS_CLIENT_ID` leaking into environment | Unset M2M env vars before calling SDK with `auth_type="external-browser"` |
| Custom-oauth-app script hangs after opening browser | `HTTPServer.handle_request()` blocks forever without a socket timeout | Set `server.timeout = 120` on the HTTPServer instance before calling `handle_request()` |
| HTTPServer shutdown hangs after `handle_request()` | `server.shutdown()` waits for `serve_forever()` which wasn't used | Use `server.server_close()` instead of `server.shutdown()` to close the socket |
| `OSError: [Errno 48] Address already in use` on redirect port | Previous run left the port bound (e.g. after a hang) | Kill the process: `lsof -ti:<port> \| xargs kill -9`, then retry |
