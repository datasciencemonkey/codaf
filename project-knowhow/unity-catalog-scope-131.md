---
description: Why `ug configure` 403s without the `unity-catalog` OAuth scope (#131) - the exact ucode 0.2.5 calls and the scope each needs, per-target user_api_scopes (DAB concatenates lists), the Marketplace least-privilege ruling, re-consent after a scope change, and the friendly 403 mapping
---

# `unity-catalog` scope for the Browser Terminal (#131)

## The live failure
On 9cefok, `ug configure` exited 1 with `missing an OAuth scope required by the Unity Gateway
APIs (HTTP 403 ...: Provided OAuth token does not have required scopes: unity-catalog)`. The
app's OBO scopes were `model-serving, ai-gateway, genie, files`.

## What ucode 0.2.5 calls, and which scope each needs
This was read from the PyPI wheel `unity_gateway-0.2.5-py3-none-any.whl` (sha256 `611ba337...`),
which is what the Apps container installs. The Arca's own `~/.local/share/uv/tools/unity-gateway`
is a git build (`0.1.0+97b25fe8`), so don't cite it for 0.2.5.

| Step | Call | Scope |
| --- | --- | --- |
| Token (`cli.py:925`, `databricks.py:1923` `_bearer_from_command`) | runs `DATABRICKS_BEARER_COMMAND`, no HTTP | none |
| Auth check (`databricks.py:1559`) | `external_bearer_configured()` short-circuits to valid, no HTTP | none |
| Gateway probe (`cli.py:938` -> `databricks.py:5167` `_probe_model_services`) | `GET /api/2.1/unity-catalog/model-services?page_size=50`. **Fatal** on 403 (`databricks.py:5247`) | `unity-catalog` |
| Model discovery (`cli.py:931` -> `databricks.py:3171` -> `list_model_services` `:2973`) | `GET /api/2.1/unity-catalog/model-services?parent=system.ai...` | `unity-catalog` |
| Per-family fallback (only if the UC listing is empty) | `/ai-gateway/anthropic/v1/models`, `/ai-gateway/codex/v1/models`, ... | `ai-gateway` |
| Managed config (`_refresh_configured_policy`) | `/api/ai-gateway/v2/coding-agent-configs` (`databricks.py:3220`). Failures fall back to "no managed config" (`managed_config.py:756-771`) | non-fatal |
| `ug auth-token` (`cli.py:3551`) | only `get_databricks_token`, i.e. the bearer command, no HTTP | none |
| Agent traffic | claude `ANTHROPIC_BASE_URL=<ws>/ai-gateway/anthropic`, codex `<ws>/ai-gateway/codex/v1` (`databricks.py:5335-5337`) | `ai-gateway` |

- The Databricks API scopes reference (`/api/workspace/api/scopes`) lists model services, MCP
  services, model provider services and skills under `unity-catalog`. `model-serving` covers only
  serving endpoints.
- ucode has no scope map of its own. Its login asks for `all-apis` (`custom_oauth.py:33`
  `DEFAULT_CLI_SCOPES`), so laptops never see this 403. Only scoped tokens (Apps OBO, a custom
  OAuth app) do.
- The only new scope needed is `unity-catalog`. Nothing else in configure, auth-token or agent
  traffic needs one beyond `ai-gateway`.

## Where the scope lists live (`tests/test_scope_lists_agree_131.py` checks all of them)
- `databricks.yml` `targets.<t>.resources.apps.codaf_app.user_api_scopes`, set per target.
- `OBO_USER_API_SCOPES` (`backend/codaf/terminal/bearer_source.py`) equals the dev list, because
  the terminal only runs on dev.
- `NIGHT_OWL_SCOPES` = dev list + `offline_access`. `ALLOWED_NIGHT_OWL_SCOPES` is derived from it.
  `ALLOWED_DEVICE_SCOPES` (core OIDC) must be a superset.
- `UNATTENDED_SCOPES` in `SetupPanel.tsx` (the copy-safe chips), plus the prose in the
  `oauth_client_id` var description, `README.md` and the design spec.
- `DEFAULT_DEVICE_SCOPES` / `CODAF_OAUTH_SCOPES` (core offline OAuth for factory runs) is
  deliberately unchanged. It does reach `ug` in one case: the OBO seam falls back to the broker
  token while no OBO token is cached. That token lacks `unity-catalog`, and opening the app refills
  the OBO cache, so the bar's reload line is right there too.

## DAB merges sequences by concatenation (verified)
With a list on `resources.apps.codaf_app` and `[unity-catalog]` under `targets.dev`, the pinned CLI
v1.31.0 resolved dev to `[model-serving, ai-gateway, genie, files, unity-catalog]`. A target can
therefore only add to a shared list, never drop from it. That's why the shared resource carries no
`user_api_scopes`, and each target owns its whole list. `scripts/audit_marketplace_build.py` fails
on a shared list, on a missing Marketplace list, or on `unity-catalog` in Marketplace.

Recipe: use the checksum-verified CLI zip in a temp dir, a loopback mock workspace (SCIM `Me` ->
200, everything else 404), and `env -i HOME=<tmp> DATABRICKS_HOST=http://127.0.0.1:<port>
DATABRICKS_TOKEN=<fake> databricks bundle validate -t <t> -o json`. It exits 1 on a later 404, but
the JSON on stdout already holds the resolved `user_api_scopes`. On the Arca `/usr/bin/python3` is
too old for `ThreadingHTTPServer`, so run the mock with the venv python.

## Marketplace ruling (Security tenet)
Marketplace keeps `model-serving, ai-gateway, genie, files`. The terminal is off there
(`enable_terminal=false`, pinned by the audit), and no core feature calls `/api/2.1/unity-catalog/*`.
The LLM client, orchestrator and Genie MCP all go through `/ai-gateway/*`. `unity-catalog` covers every
UC API, writes included (grants, deletes, credentials), within the owner's own grants. No narrower
scope covers model-services listing, so dev accepts that breadth for the terminal. Marketplace would
get it for no feature.
- The audit allowlists Marketplace scopes (`MARKETPLACE_ALLOWED_SCOPES`). A new one needs a new
  ruling.

## Re-consent after a scope change
- Databricks Apps docs: "Users consent one time per app and set of scopes", scopes are enforced at
  runtime, and users can view or revoke consent. A new set therefore needs a new consent.
- The docs don't say whether a running browser session's `X-Forwarded-Access-Token` picks up the
  new scope before the app's sign-in runs again. Until the owner re-consents, expect the same 403.
- Steps after deploying: `databricks bundle deploy -t dev`, then `databricks bundle run
  codaf_app -t dev`. Reload the app and approve the new Unity Catalog permission. If no prompt
  appears, sign out of the app or open it in a private window, then Retry in the terminal bar.

## Friendly 403 mapping (`setup_errors.configure_failure_line`)
- A 403 with "missing an OAuth scope" or "does not have required scopes" counts as a scope failure.
  Whitespace is collapsed first because Rich may wrap ug's text.
  - With `unity-catalog` in the required list: "...missing the new Unity Catalog permission. Reload
    the app to approve it, then Retry."
  - With another scope the deploy requests (`seam.scopes`): a generic "reload to approve" line.
  - With a scope the deploy never requests: "add it to user_api_scopes in databricks.yml and
    redeploy". A reload can't grant it.
  - The scope token pattern is `[a-z0-9_-]+`, so trailing punctuation doesn't stick to the name.
    `403` must be a whole word.
- When the seam is in a non-OBO mode (a plugin's unattended mode), reloading can't add a scope,
  so the line says to add it to the custom OAuth app's scopes and sign in again. In OBO mode the
  reload line is used even when the broker fallback served the token (see above).
- A plain grants 403 (`PERMISSION_DENIED`, USE CATALOG/SCHEMA) is not a scope failure and keeps
  the generic "ug configure failed" line. The raw stderr and stdout stay in `logger.warning`
  only.
- No ASCII hyphens in these lines (the #127 wrap trap). Each line fits in 160 chars.

## Unattended-auth owners
The custom OAuth app now also needs `unity-catalog`. Until it's added, device-code start fails
with `invalid_scope`, and the mapped copy lists the full set. The `invalid_scope` line is 158 of 160
chars, so any further scope will need shorter copy.
