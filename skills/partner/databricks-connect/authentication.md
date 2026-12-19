# Python Databricks Connect Authentication Patterns

PWAF-compliant authentication patterns for **Databricks Connect** (`databricks-connect`), enabling remote Spark execution from external applications. Reference: [PWAF Databricks Connect telemetry](https://databrickslabs.github.io/partner-architecture/isv-partners/telemetry-attribution/databricks-connect).

**Package:** `pip install databricks-connect`

**Critical for OAuth M2M:** Use `from databricks.sdk.config import Config` and pass **`auth_type="oauth-m2m"`** when using client_id/client_secret so the SDK does not try default credential resolution.

## Overview

Databricks Connect allows you to run Spark code on Databricks clusters from your local IDE or application, using the cluster's compute resources while developing locally.

## Package

| Package | Use Case | Install |
|---------|----------|---------|
| `databricks-connect` | Remote Spark execution | `pip install databricks-connect` |

**Requirements**: Python 3.10+ and matching Databricks Runtime version

**Version compatibility:** Use a `databricks-connect` version that matches (is compatible with) the **Databricks Runtime (DBR)** on your compute. Mismatched versions can cause connection failures or API errors. For classic clusters, DBR must match (e.g. DBR 18 → `databricks-connect==18.0.*`). Do not install PySpark separately; databricks-connect supplies the matching Spark stack.

**Compute options (recommended order):**
1. **Serverless (recommended)** – No cluster to manage. Set `serverless_compute_id="auto"` in Config or env `DATABRICKS_SERVERLESS_COMPUTE_ID=auto`. Requires serverless compute enabled in the workspace. See [Tutorial: Run Python code on serverless compute](https://docs.databricks.com/aws/en/dev-tools/databricks-connect/python/tutorial-serverless).
2. **Classic compute** – Customer-specified cluster. Set `cluster_id` in Config or env `DATABRICKS_CLUSTER_ID` (or derive from `CLASSIC_COMPUTE_HTTP_PATH`).

---

## Common Configuration

### Cluster Requirements

- Cluster must be running
- Shared access mode or assigned access mode
- Databricks Runtime 13.0+

### Environment Variables

| Variable | Description | Example |
|----------|-------------|---------|
| `DATABRICKS_HOST` | Workspace URL | `https://myworkspace.cloud.databricks.com` |
| `DATABRICKS_CLUSTER_ID` | Cluster ID (classic) | `0123-456789-abcdef` |
| `CLASSIC_COMPUTE_HTTP_PATH` | Classic cluster HTTP path | `sql/protocolv1/o/<workspace_id>/<cluster_id>`; cluster_id = last segment |
| `DATABRICKS_SERVERLESS_COMPUTE_ID` | Serverless compute | `auto` (recommended) |
| `SPARK_REMOTE` | Connection string (internal) | `sc://host:443/;token=...;x-databricks-cluster-id=...` |

**Rule:** Use **either** serverless **or** classic per session. Do not set both `DATABRICKS_SERVERLESS_COMPUTE_ID` and `DATABRICKS_CLUSTER_ID`/`CLASSIC_COMPUTE_HTTP_PATH` in the same env (Config will error: "Can't set both cluster id and serverless_compute_id").

---

## User-Agent (Required per PWAF)

### Configuration

Use `.userAgent()` on the `DatabricksSession.builder` to set the partner User-Agent identifier. This is the [PWAF-recommended approach](https://databrickslabs.github.io/partner-architecture/isv-partners/telemetry-attribution/databricks-connect) for Databricks Connect (both Python and Scala).

```python
from databricks.connect import DatabricksSession
from databricks.sdk.core import Config

config = Config(
    host="https://<host>",
    cluster_id="<cluster-id>",
    token="<token>",
)

spark = (
    DatabricksSession.builder
        .sdkConfig(config)
        .userAgent("<isv-name_product-name>/<product-version>")
        .getOrCreate()
)
```

**Note:** The older `product=` / `product_version=` on `Config` also works internally, but `.userAgent()` on the session builder is the official PWAF pattern and should be preferred.

### Validation

```sql
SELECT event_time, user_agent, action_name
FROM system.access.audit
WHERE event_time > current_timestamp() - INTERVAL 1 HOUR
  AND lower(user_agent) LIKE '%yourproduct%'
ORDER BY event_time DESC;
```

---

## Auth Type 1: Personal Access Token (PAT)

**Use case**: Testing, development  
**Status**: Limited - not sufficient alone for validation

### Configuration File

Create `~/.databrickscfg`:

```ini
[DEFAULT]
host = https://myworkspace.cloud.databricks.com
token = dapi...
cluster_id = 0123-456789-abcdef
```

### Python Code

```python
from databricks.connect import DatabricksSession

# Using default profile from ~/.databrickscfg
spark = DatabricksSession.builder.getOrCreate()

# Or explicit configuration
spark = DatabricksSession.builder \
    .host("https://myworkspace.cloud.databricks.com") \
    .token("dapi...") \
    .clusterId("0123-456789-abcdef") \
    .getOrCreate()

# Run Spark operations
df = spark.sql("SELECT 1 as test")
df.show()
```

### With SDK Config (for User-Agent)

```python
from databricks.connect import DatabricksSession
from databricks.sdk.config import Config

config = Config(
    host="https://myworkspace.cloud.databricks.com",
    token="dapi...",
    cluster_id="0123-456789-abcdef",
)

spark = (
    DatabricksSession.builder
        .sdkConfig(config)
        .userAgent("YourCompany_YourProduct/1.0.0")
        .getOrCreate()
)
```

### Environment Variables

```bash
export DATABRICKS_HOST="https://myworkspace.cloud.databricks.com"
export DATABRICKS_TOKEN="dapi..."
export DATABRICKS_CLUSTER_ID="0123-456789-abcdef"
```

```python
from databricks.connect import DatabricksSession

# Auto-discovers from environment
spark = DatabricksSession.builder.getOrCreate()
```

### UI Fields

| Field | Type | Required | Validation |
|-------|------|----------|------------|
| Token | Password | Yes | Non-empty, starts with `dapi` |
| Cluster ID | Text | Yes | Format: `xxxx-xxxxxx-xxxxxx` |

---

## Auth Type 2: OAuth M2M (Service Principal)

**Use case**: Automated jobs, CI/CD pipelines  
**Status**: Recommended for production

### Configuration File

```ini
[DEFAULT]
host = https://myworkspace.cloud.databricks.com
client_id = <service-principal-uuid>
client_secret = <oauth-secret>
cluster_id = 0123-456789-abcdef
```

### Python Code

```python
from databricks.connect import DatabricksSession
from databricks.sdk.config import Config

config = Config(
    host="https://myworkspace.cloud.databricks.com",
    client_id="<service-principal-uuid>",
    client_secret="<oauth-secret>",
    cluster_id="0123-456789-abcdef",
    auth_type="oauth-m2m",   # Required: avoids default credential resolution
)

spark = (
    DatabricksSession.builder
        .sdkConfig(config)
        .userAgent("YourCompany_YourProduct/1.0.0")
        .getOrCreate()
)

# Run Spark operations
df = spark.read.table("main.default.my_table")
df.show()
```

### Environment Variables

```bash
export DATABRICKS_HOST="https://myworkspace.cloud.databricks.com"
export DATABRICKS_CLIENT_ID="<service-principal-uuid>"
export DATABRICKS_CLIENT_SECRET="<oauth-secret>"
export DATABRICKS_CLUSTER_ID="0123-456789-abcdef"
```

### UI Fields

| Field | Type | Required | Validation |
|-------|------|----------|------------|
| Client ID | Text | Yes | UUID format |
| Client Secret | Password | Yes | Non-empty |
| Cluster ID | Text | Yes | Valid cluster ID |

### Prerequisites

1. Create a Service Principal in Databricks
2. Generate OAuth secret for the Service Principal
3. Grant Service Principal access to the cluster
4. Ensure cluster has appropriate access mode

---

## Auth Type 3: OAuth U2M (User sign-in)

**Use case**: Interactive development, user-context Spark jobs  
**Status**: Supported (external-browser, localhost, or token-env)

U2M with Databricks Connect: **obtain an access token first**, then pass it to `Config(host=..., token=access_token, ...)`. Do not pass M2M `client_id`/`client_secret` for the browser flow (M2M client_id is not valid for browser OAuth). Support the same three flows as REST/SQL U2M: **external-browser**, **localhost**, **token-env**.

### Flow 1: external-browser (no custom OAuth app)

Uses the Databricks SDK built-in OAuth app. Script temporarily unsets `DATABRICKS_CLIENT_ID` and `DATABRICKS_CLIENT_SECRET` so the SDK does not use your M2M app, then calls `Config(host=..., auth_type="external-browser")` to get a token; use that token with `Config(host=..., token=token, cluster_id=...|serverless_compute_id=...)` for Connect.

```python
from databricks.connect import DatabricksSession
from databricks.sdk.config import Config

# 1) Obtain token via SDK external-browser (unset CLIENT_ID/CLIENT_SECRET first)
saved = {}
for key in ("DATABRICKS_CLIENT_ID", "DATABRICKS_CLIENT_SECRET", "DATABRICKS_TOKEN"):
    if key in os.environ:
        saved[key] = os.environ.pop(key)
try:
    cfg = Config(host=host, auth_type="external-browser")
    provider = cfg.authenticate()
    headers = provider() if callable(provider) else provider
    token = (headers.get("Authorization") or "").replace("Bearer ", "").strip()
finally:
    for k, v in saved.items():
        os.environ[k] = v

# 2) Build Connect session with the token (serverless or classic)
config = Config(
    host=host,
    token=token,
    serverless_compute_id="auto",  # or cluster_id=cluster_id for classic
)
spark = (
    DatabricksSession.builder
        .sdkConfig(config)
        .userAgent("YourCompany_YourProduct/1.0.0")
        .getOrCreate()
)
```

**Required:** `DATABRICKS_HOST`. **Compute:** `DATABRICKS_SERVERLESS_COMPUTE_ID=auto` or `CLASSIC_COMPUTE_HTTP_PATH` / `DATABRICKS_CLUSTER_ID`. Limitation: requires a browser (interactive).

### Flow 2: localhost (custom OAuth app)

Admin creates an OAuth app with redirect URI `http://localhost:8080/callback`. Run PKCE flow (open browser → user signs in → redirect → exchange code for access_token). Use that access_token with `Config(host=..., token=access_token, ...)` as above.

**Required:** `DATABRICKS_HOST`, `DATABRICKS_CLIENT_ID` (the **OAuth app** client_id, not the M2M service principal). Optional: `DATABRICKS_REDIRECT_URI`, `DATABRICKS_CLIENT_SECRET` if app is confidential.

### Flow 3: token-env (pre-obtained token)

Read `DATABRICKS_ACCESS_TOKEN` or `DATABRICKS_TOKEN` from the environment. No browser. Use with `Config(host=..., token=token, ...)` for Connect.

**Required:** `DATABRICKS_HOST`, `DATABRICKS_ACCESS_TOKEN` or `DATABRICKS_TOKEN`.

### Environment variables (U2M)

| Variable | Description | When |
|----------|-------------|------|
| `DATABRICKS_HOST` | Workspace URL | All flows |
| `DATABRICKS_U2M_METHOD` | `external-browser` \| `localhost` \| `token-env` | Optional; default: external-browser if no CLIENT_ID, else localhost |
| `DATABRICKS_ACCESS_TOKEN` or `DATABRICKS_TOKEN` | Pre-obtained access token | token-env only |
| `DATABRICKS_CLIENT_ID` | OAuth **application** client ID (custom app) | localhost only (do not use for external-browser) |
| `DATABRICKS_CLIENT_SECRET` | OAuth app secret | localhost, if app is confidential |
| `DATABRICKS_REDIRECT_URI` | Redirect URI | localhost; default `http://localhost:8080/callback` |
| `CLASSIC_COMPUTE_HTTP_PATH` | Classic cluster path (e.g. `sql/protocolv1/o/<workspace_id>/<cluster_id>`) | Classic compute; cluster_id can be derived from last segment |
| `DATABRICKS_SERVERLESS_COMPUTE_ID` | Set to `auto` for serverless | Serverless compute |

### UI Fields (U2M)

| Field | Type | Required | Validation |
|-------|------|----------|------------|
| Host | Text | Yes | Workspace URL |
| Cluster ID / HTTP path | Text | For classic | Valid cluster or path |
| Access token | Password | token-env | Non-empty |
| Client ID (OAuth app) | Text | localhost | UUID (custom app, not M2M) |

---

## Auth Type 4: Azure Managed Identity

**Use case**: Azure-hosted applications  
**Status**: Recommended for Azure workloads

### Python Code

```python
from databricks.connect import DatabricksSession
from databricks.sdk.config import Config

config = Config(
    host="https://adb-xxx.azuredatabricks.net",
    azure_use_msi=True,
    # azure_client_id="<user-assigned-identity-id>",  # Optional
    cluster_id="0123-456789-abcdef",
)

spark = (
    DatabricksSession.builder
        .sdkConfig(config)
        .userAgent("YourCompany_YourProduct/1.0.0")
        .getOrCreate()
)
```

### Environment Variables

```bash
export DATABRICKS_HOST="https://adb-xxx.azuredatabricks.net"
export ARM_USE_MSI=true
export DATABRICKS_CLUSTER_ID="0123-456789-abcdef"
```

### UI Fields

| Field | Type | Required | Validation |
|-------|------|----------|------------|
| Use Managed Identity | Checkbox | Yes | - |
| Client ID | Text | No | UUID (user-assigned only) |
| Cluster ID | Text | Yes | Valid cluster ID |

---

## Serverless Compute

Databricks Connect also supports serverless compute (no cluster required):

```python
from databricks.connect import DatabricksSession
from databricks.sdk.config import Config

config = Config(
    host="https://myworkspace.cloud.databricks.com",
    token="dapi...",
    # No cluster_id - uses serverless
    serverless_compute_id="auto",
)

spark = (
    DatabricksSession.builder
        .sdkConfig(config)
        .userAgent("YourCompany_YourProduct/1.0.0")
        .getOrCreate()
)
```

---

## Connection Factory Pattern

```python
from enum import Enum
from typing import Optional, Dict, Any
from databricks.connect import DatabricksSession
from databricks.sdk.config import Config

class AuthType(Enum):
    PAT = "pat"
    OAUTH_M2M = "oauth_m2m"
    AZURE_MSI = "azure_msi"
    PROFILE = "profile"

class DatabricksConnectFactory:
    def __init__(
        self,
        host: str,
        cluster_id: str,
        user_agent: str = "YourCompany_YourProduct/1.0.0"
    ):
        self.host = host
        self.cluster_id = cluster_id
        self.user_agent = user_agent
    
    def get_session(
        self,
        auth_type: AuthType,
        credentials: Dict[str, Any]
    ) -> DatabricksSession:
        """Get a DatabricksSession with specified authentication."""
        
        config_args = {
            "host": self.host,
            "cluster_id": self.cluster_id,
        }
        
        if auth_type == AuthType.PAT:
            config_args["token"] = credentials["token"]
        
        elif auth_type == AuthType.OAUTH_M2M:
            config_args["client_id"] = credentials["client_id"]
            config_args["client_secret"] = credentials["client_secret"]
        
        elif auth_type == AuthType.AZURE_MSI:
            config_args["azure_use_msi"] = True
            if "client_id" in credentials:
                config_args["azure_client_id"] = credentials["client_id"]
        
        elif auth_type == AuthType.PROFILE:
            config_args["profile"] = credentials.get("profile", "DEFAULT")
        
        config = Config(**config_args)
        return (
            DatabricksSession.builder
                .sdkConfig(config)
                .userAgent(self.user_agent)
                .getOrCreate()
        )


# Usage
factory = DatabricksConnectFactory(
    host="https://myworkspace.cloud.databricks.com",
    cluster_id="0123-456789-abcdef",
    user_agent="YourCompany_YourProduct/1.0.0"
)

# PAT
spark = factory.get_session(AuthType.PAT, {"token": "dapi..."})

# OAuth M2M
spark = factory.get_session(AuthType.OAUTH_M2M, {
    "client_id": "<uuid>",
    "client_secret": "<secret>"
})

# Use Spark
df = spark.sql("SELECT * FROM main.default.my_table")
df.show()
```

---

## Scala Support

Databricks Connect also supports Scala:

### build.sbt

```scala
libraryDependencies += "com.databricks" % "databricks-connect" % "14.3.1"
```

### Scala Code

```scala
import com.databricks.connect.DatabricksSession

val spark = DatabricksSession.builder()
  .host("https://myworkspace.cloud.databricks.com")
  .token("dapi...")
  .clusterId("0123-456789-abcdef")
  .userAgent("YourCompany_YourProduct/1.0.0")
  .getOrCreate()

val df = spark.sql("SELECT 1 as test")
df.show()
```

---

## Authentication Method Comparison

| Method | Production Ready | Secrets Required | Auto-Refresh | Use Case |
|--------|-----------------|------------------|--------------|----------|
| PAT | No | Yes (token) | No | Testing only |
| OAuth M2M | **Yes** | Yes (secret) | Yes | Automated/CI/CD |
| OAuth U2M | Yes | No | Yes | Interactive dev |
| Azure MSI | **Yes** | No | Yes | Azure workloads |

---

## Troubleshooting

| Error | Cause | Solution |
|-------|-------|----------|
| `Cluster not found` | Invalid cluster ID | Verify cluster ID or CLASSIC_COMPUTE_HTTP_PATH (cluster_id = last path segment) |
| `Cluster not running` | Cluster stopped | Start the cluster |
| `Access denied` | Missing permissions | Grant cluster access |
| `Version mismatch` | DBR version mismatch | Match databricks-connect version to DBR |
| `Connection timeout` | Network issues | Check firewall/VPN settings |
| `Can't set both cluster id and serverless_compute_id` | Both compute types set in env | Use only one: set either DATABRICKS_SERVERLESS_COMPUTE_ID=auto or DATABRICKS_CLUSTER_ID/CLASSIC_COMPUTE_HTTP_PATH |
| `more than one authorization method configured` | PAT and M2M (or U2M) vars set together | Run with clean env: only the vars for one auth type (unset DATABRICKS_TOKEN when testing U2M external-browser; unset CLIENT_ID/CLIENT_SECRET for external-browser) |
| `OAuth application with client_id: '...' not available` | M2M service principal client_id used for browser U2M | For external-browser U2M do not pass client_id (SDK uses built-in app). For localhost U2M use a separate OAuth custom app with redirect URI, not the M2M client_id. |
| `Serverless mode is not yet supported in this version of Databricks Connect` | Connect version does not support serverless | Use classic compute (DATABRICKS_CLUSTER_ID or CLASSIC_COMPUTE_HTTP_PATH) until Connect supports serverless. |

---

## Version Compatibility

| Databricks Runtime | databricks-connect Version |
|--------------------|---------------------------|
| 14.3 LTS | `14.3.*` |
| 13.3 LTS | `13.3.*` |
| 15.x | `15.*` |

Install matching version:

```bash
pip install databricks-connect==14.3.1
```

---

## Best Practices

1. **Use LTS Runtimes**: Long-term support versions are more stable
2. **Match Versions**: Ensure databricks-connect matches cluster DBR
3. **Use OAuth M2M for Production**: More secure than PAT
4. **Set User-Agent**: Always use `.userAgent()` on the session builder for telemetry
5. **Handle Cluster Start**: Check if cluster is running before connecting
6. **Use Connection Pooling**: Reuse DatabricksSession when possible
