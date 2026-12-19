# PWAF Integration Validation Checklist

Use this checklist to ensure your integration meets [PWAF (Partner Well-Architected Framework)](https://databrickslabs.github.io/partner-architecture/) requirements.

---

## Using these rules to build working E2E examples

You can create end-to-end examples that follow best practices using only the rules and skills in this package.

1. **Configuration** – Use the env var names in each rule (e.g. `DATABRICKS_HOST`, `DATABRICKS_HTTP_PATH`, `DATABRICKS_TOKEN`, `DATABRICKS_CLIENT_ID`, `DATABRICKS_CLIENT_SECRET`). Each rule lists required vars per auth type.
2. **Host normalization** – For SQL connector and SQLAlchemy, derive `server_hostname` from `DATABRICKS_HOST` by stripping scheme and path: `host.replace("https://", "").split("/")[0]`.
3. **Validation step** – Each example should perform a minimal check to verify auth and permissions:
   - **Python SDK:** Any API call (e.g. `client.current_user.me()` or list clusters).
   - **Python SQL connector / SQLAlchemy:** Run a simple query (e.g. `SELECT 1` or `DESCRIBE TABLE catalog.schema.table`).
   - **REST API:** (1) GET `/api/2.1/unity-catalog/tables/<catalog>.<schema>.<table>` (no warehouse); (2) POST `/api/2.0/sql/statements` with `warehouse_id` and a statement (e.g. `SELECT 1`).
   - **Databricks Connect:** Build session then e.g. `spark.table("catalog.schema.table").count()` or `spark.sql("SELECT 1").collect()`.
   - **JDBC:** Open connection and execute `SELECT 1` (or similar).
4. **Test runner** – One script per auth type (or one script with `APP_AUTH_TYPE` or `DATABRICKS_AUTH_TYPE`). Run each with a **clean env**: `env -i PATH=... HOME=... DATABRICKS_HOST=... <auth-specific vars> python script.py`. Do not set both PAT and M2M vars in the same run. See [skills/testing/SKILL.md](../skills/testing/SKILL.md) for runner patterns and language-specific examples.
5. **U2M flows** – For external-browser, do not pass M2M credentials (unset `DATABRICKS_CLIENT_ID`/`DATABRICKS_CLIENT_SECRET` in code before calling SDK). For custom-oauth-app, use the authorize URL, token URL, and code exchange described in the U2M skill; use `DATABRICKS_U2M_CLIENT_ID`/`DATABRICKS_U2M_CLIENT_SECRET`.

---

## Pre-Validation Checklist

### Authentication ✓

- [ ] **OAuth M2M supported** - Service Principal with client credentials
- [ ] **OAuth U2M supported** - Three flows: (1) SDK external-browser with built-in app (simplest; no custom app), (2) SDK external-browser with custom OAuth app (for ISV integrations with configurable redirect URI), (3) token pass-through (pre-obtained token; headless/CI). All use `Auth_Flow=0` on the JDBC side.
- [ ] **Redirect URL optional** - For custom OAuth apps: expose as an optional parameter with default `http://localhost:8080/callback`. For built-in app: `http://localhost:8020` (set explicitly in Java SDK). Not used for PAT or M2M.
- [ ] **Token Federation considered** - Workload Identity Federation for secretless auth
- [ ] **PAT is optional only** - Not the primary authentication method
- [ ] **PKCE enabled** - For U2M flows (added protection)
- [ ] **Token refresh implemented** - Handle expired tokens gracefully
- [ ] **Tokens never logged** - Ensure redaction in logs
- [ ] **Least-privilege scopes** - Request minimum necessary permissions

### Telemetry ✓

- [ ] **User-Agent configured** - Format: `<isv-name>_<product-name>/<version>`
- [ ] **Set programmatically** - Not relying on customer configuration
- [ ] **Consistent across products** - Same ISV name for all your products
- [ ] **Verified in Query History** - Confirmed User-Agent appears correctly
- [ ] **Verified in system.access.audit** - Attribution working in system tables

### Unity Catalog ✓

- [ ] **Three-level namespace** - Using `<catalog>.<schema>.<table>` format
- [ ] **UC interfaces used** - APIs, drivers, connectors (not direct cloud storage)
- [ ] **ACLs respected** - Permissions and audit logs preserved
- [ ] **Volumes for staging** - Using UC Volumes for file staging (not buckets)
- [ ] **Metadata published** - Schema, tags, lineage via UC
- [ ] **Non-admin workflows** - Works for users without admin privileges
- [ ] **Minimum privileges documented** - Clear docs on required grants

### Driver Configuration ✓

- [ ] **OSS JDBC Driver** - Using `com.databricks:databricks-jdbc:3.x`
- [ ] **Correct AuthMech** - 3 for PAT, 11 for OAuth
- [ ] **Correct Auth_Flow** - 0=token pass-through (used by all U2M flows and pre-obtained tokens), 1=M2M client credentials, 2=U2M driver-native browser (limited; see note below)
- [ ] **SSL enabled** - `SSL=1` in connection properties
- [ ] **Cloud Fetch enabled** - For large result sets (default on)

---

## Connection Parameters Quick Reference

### PAT Authentication

```properties
AuthMech=3
UID=token
PWD=<personal-access-token>
```

### OAuth M2M (Client Credentials)

```properties
AuthMech=11
Auth_Flow=1
OAuth2ClientId=<service-principal-uuid>
OAuth2Secret=<oauth-secret>
```

### OAuth U2M (Recommended: SDK → Token Pass-through)

All three U2M flows use `Auth_Flow=0` (token pass-through) on the JDBC side. The token is
obtained externally via the Databricks SDK or a prior OAuth exchange.

**Flow 1 — SDK built-in app (no custom OAuth app):**
```properties
# Token obtained via DatabricksConfig(authType="external-browser")
# Redirect URI: http://localhost:8020 (must set explicitly in Java SDK)
AuthMech=11
Auth_Flow=0
Auth_AccessToken=<token-from-sdk>
```

**Flow 2 — SDK custom OAuth app:**
```properties
# Token obtained via DatabricksConfig(authType="external-browser", clientId=<u2m-client-id>)
# Redirect URI: configurable via DATABRICKS_REDIRECT_URI (e.g. http://localhost:8040/callback)
AuthMech=11
Auth_Flow=0
Auth_AccessToken=<token-from-sdk>
```

**Flow 3 — Pre-obtained token (no browser):**
```properties
AuthMech=11
Auth_Flow=0
Auth_AccessToken=<pre-obtained-token>
```

**Note on Auth_Flow=2 (driver-native browser):** The JDBC driver also has `Auth_Flow=2` which
opens a browser using the driver's own built-in OAuth app. However, it uses a hardcoded redirect
port (8020) and does **not** support custom OAuth apps or custom redirect URIs. For ISV
integrations, use the SDK-based approach above. See [jdbc-authentication.md](jdbc-authentication.md)
for complete code examples including Java SDK workarounds.

### OAuth Token Pass-through

```properties
AuthMech=11
Auth_Flow=0
Auth_AccessToken=<oauth-token>
```

### Common to All

```properties
SSL=1
UserAgentEntry=<isv>_<product>/<version>
```

---

## Authentication Method Decision Tree

```
Is this for automated/service workloads (or app backend)?
├── Yes → Is the customer's IdP federated with Databricks?
│         ├── Yes → Use Workload Identity Federation (recommended)
│         └── No  → Use OAuth M2M (Client Credentials)
│
└── No (Interactive user in your application)
    ├── Quick start / demos / no custom app needed?
    │   → Use SDK external-browser (built-in databricks-cli app).
    │     Python: Config(host=..., auth_type="external-browser")
    │     Java: DatabricksConfig().setAuthType("external-browser")
    │     Then pass the token to your driver/connector via Auth_Flow=0.
    │
    ├── ISV integration with your own OAuth app?
    │   → Register a custom OAuth app (Settings → App connections).
    │     Use SDK external-browser with your app's client_id + redirect URI.
    │     Or implement PKCE manually (authorize URL + local server + code exchange).
    │     Then pass the token to your driver/connector via Auth_Flow=0.
    │
    └── Already have a token (hosted callback, refresh, CLI)?
        → Use token pass-through (Auth_Flow=0, Auth_AccessToken).
          No browser needed. Works in headless/CI.
```

---

## Unity Catalog Requirements

### Namespace Format

```sql
-- Correct: Three-level namespace
SELECT * FROM main.sales.customers;

-- Incorrect: Legacy two-part names
SELECT * FROM sales.customers;  -- Missing catalog
```

### Staging with Volumes

```python
# Correct: Use UC Volumes for file staging
volume_path = "/Volumes/main/staging/partner_uploads/"

# Incorrect: Direct cloud storage (not eligible for validation)
s3_path = "s3://customer-bucket/uploads/"
```

### Minimum Privilege Grants

Document these grants for your customers:

```sql
-- For reading data
GRANT USE CATALOG ON CATALOG main TO `service-principal-name`;
GRANT USE SCHEMA ON SCHEMA main.sales TO `service-principal-name`;
GRANT SELECT ON TABLE main.sales.customers TO `service-principal-name`;

-- For staging files
GRANT WRITE VOLUME ON VOLUME main.staging.uploads TO `service-principal-name`;
```

---

## Validation Testing

### Test 1: Verify User-Agent

```sql
-- Run this after executing queries from your integration
SELECT 
    event_time,
    user_agent,
    action_name
FROM system.access.audit
WHERE event_time > current_timestamp() - INTERVAL 1 HOUR
  AND lower(user_agent) LIKE '%<your-company>%'
ORDER BY event_time DESC;
```

**Expected**: Your User-Agent string appears in results.

### Test 2: Verify OAuth Works

1. Configure OAuth M2M with a Service Principal
2. Execute a query
3. Confirm no PAT is required

### Test 3: Verify UC Namespace

```sql
-- Should return results
SELECT current_catalog(), current_schema();

-- Your queries should use three-level names
SHOW TABLES IN main.default;
```

### Test 4: Verify Non-Admin Access

1. Create a Service Principal with minimal permissions
2. Grant only SELECT on specific tables
3. Verify integration works without workspace admin

---

## Common Validation Failures

| Failure | Cause | Fix |
|---------|-------|-----|
| Missing User-Agent | Not configured in code | Add `UserAgentEntry` property |
| PAT-only auth | No OAuth support | Implement OAuth M2M flow |
| Direct S3/ABFS access | Bypassing Unity Catalog | Use UC Volumes for staging |
| Two-part table names | Not using catalog prefix | Use `catalog.schema.table` format |
| Admin required | Over-privileged design | Design for non-admin users |
| Hardcoded credentials | Poor secret management | Support external credential stores |

---

## Documentation Requirements

Your integration documentation should include:

1. **Setup Guide**
   - How to create Service Principal
   - How to generate OAuth secret
   - How to grant permissions

2. **Configuration Reference**
   - All connection parameters
   - Authentication options
   - Optional settings

3. **Minimum Permissions**
   - Required UC grants
   - Required compute access
   - Required API permissions

4. **Troubleshooting**
   - Common error messages
   - How to enable debug logging
   - Support contact

---

## Resources

- [PWAF – Partner Well-Architected Framework](https://databrickslabs.github.io/partner-architecture/)
- [PWAF – Integration Requirements](https://databrickslabs.github.io/partner-architecture/isv-partners/integration-requirements)
- [PWAF – Telemetry & Attribution](https://databrickslabs.github.io/partner-architecture/isv-partners/telemetry-attribution)
- [Access & Authentication](https://databrickslabs.github.io/partner-architecture/isv-partners/lakehouse-patterns/access-auth)
- [Databricks OSS JDBC Driver](https://github.com/databricks/databricks-jdbc)
