---
description: Log checks (#376) - which checklist items system tables can decide, how a User-Agent appears in them, and the traps (stopped warehouses, invisible tables, PAT sign-ins)
---

# Log checks (#376)

Code: `backend/codaf/validation/log_checks.py`. Tests: `tests/test_validation_log_checks_w8.py`.
Observed live on 2026-12-27.

## What a caller must do
- **Every ending except success is one exception that carries what every item came to:** `found`
  (store those first), `waiting` (the evidence to store as `not_found` when the caller stops
  waiting) and `failed` (item to code). Only a refused token stops the other items. `NeedsGrant`
  wins over `TemporaryFailure`, then `PermanentFailure`, then `NoRowsYet`.
- **`NeedsGrant` has two codes.** `needs_grant` holds GRANT statements that name the owner: show
  them, never log them. `needs_warehouse_access` holds a sentence, because CAN USE is not SQL.
- **Items in `NOT_DECIDED` are left out of the answer.** Do not store anything for them.
- **The four OpenSharing answers carry no `window` or `user_agent`**, because those checks use
  neither. `status.py` counts a log answer only when its `user_agent` is the current one, and the
  record creates a `log_check` only when a User-Agent is set. Both must change before these count.
- **Store what `parse_user_agent` returns.** It takes the whole string as sent, such as
  `PyDatabricksSqlConnector/3.1.0 (Acme_Sync/1.2)`, and gives the partner's product and version;
  store the product only. `run_log_check` calls it too, and `USER_AGENT_HELP` has the words for each
  refusal code. `connected.telemetry.format` looks for
  the version in the full audit string.
- **Only a `partner_product` name is credited:** a letter on each side of an underscore. `Editor`,
  `SQL` or `10_15_7` also sit in everybody's traffic. Known generic names are refused as well
  (`generic_user_agent`). A partner with an agreed exception to the underscore cannot use the logs
  and proves its User-Agent through code.

## How a User-Agent appears
- `system.query.history` has no User-Agent column. `client_application` holds the product part
  without the version: a statement sent with `CodafTest_LogCheck/1.0` shows `CodafTest_LogCheck`.
  Query History shows the same value as Source.
- `system.access.audit.user_agent` holds the whole string. The `databrickssql` events do not help:
  `commandSubmit` always carries the platform's own value.
- `uniformIcebergRestCatalog` events carry one fixed value, not the caller's.
- A word right after a `/` is a value, not a product: SDKs send `cmd/bundle_deploy` and `auth/pat`.
  The one exception is `upstream/Acme_Sync`, which an SDK sends when the product is set through its
  environment. Its version comes apart, as `upstream-version/1.2`, so such traffic supports the
  other items but never `connected.telemetry.format`.
- Match a whole word. A plain `LIKE '%Acme_Sync%'` also credits `Acme_SyncPro`.

## Traps
- **A statement sent to a stopped warehouse starts it.** Read the state before every
  statement: it can stop between two.
- **`information_schema` hides what the owner cannot see**, without an error. The managed-table check
  finds nothing until the owner can see the table the product wrote.
- **`wait_timeout: 0s` returns the statement id at once**, so a cancelled task can stop its query.
  Awaiting that cancel request in the cancelled task is not enough: under an anyio scope every
  await is cancelled again. It runs in its own task, and so does the submit, because the workspace
  may accept a statement after the cancellation.
- **A submit that times out has no statement id**, so nothing can cancel what the workspace may have
  accepted. It ends by itself, or at the warehouse's own statement timeout.
- **A missing privilege comes back as HTTP 200** with state `FAILED` and `sql_state` `42501`.
- **`accounts.tokenLogin` is not proof of a personal access token.** Most rows are internal
  (`API_INT_PAT_TOKEN`), and the values of `authenticationMethod` are not documented.
- A 14-day audit scan took up to 67 s on a very busy account, so a query gets 120 s. One that
  takes longer is cancelled and ends as `TemporaryFailure`.
