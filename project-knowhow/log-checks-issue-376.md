---
description: Log checks (#376) - which checklist items system tables can decide, how a User-Agent appears in them, and the traps (stopped warehouses, invisible tables, PAT sign-ins)
---

# Log checks (#376)

Code: `backend/codaf/validation/log_checks.py`. Tests: `tests/test_validation_log_checks_w8.py`.
Observed live on 2026-12-27.

## What a caller must do
- **Every ending except success is an exception, and its `found` holds the items that did finish.**
  Store those first. `NoRowsYet.waiting` holds the evidence to store as `not_found` when the caller
  stops waiting.
- **`NeedsGrant.statement` names the owner.** Show it to them; never log it.
- **Items in `NOT_DECIDED` are left out of the answer.** Do not store anything for them.
- `run_log_check` does nothing without a User-Agent, so a data provider who has none never gets the
  four OpenSharing checks, although those do not match on it.

## How a User-Agent appears
- `system.query.history` has no User-Agent column. `client_application` holds the product part
  without the version: a statement sent with `CodafTest_LogCheck/1.0` shows `CodafTest_LogCheck`.
  Query History shows the same value as Source.
- `system.access.audit.user_agent` holds the whole string. The `databrickssql` events do not help:
  `commandSubmit` always carries the platform's own value.
- `uniformIcebergRestCatalog` events carry one fixed value, not the caller's.
- Match a whole word. A plain `LIKE '%Acme_Sync%'` also credits `Acme_SyncPro`.

## Traps
- **A statement sent to a stopped warehouse starts it.** Read the state first.
- **`information_schema` hides what the owner cannot see**, without an error. The managed-table check
  finds nothing until the owner can see the table the product wrote.
- **A missing privilege comes back as HTTP 200** with state `FAILED` and `sql_state` `42501`.
- **`accounts.tokenLogin` is not proof of a personal access token.** Most rows are internal
  (`API_INT_PAT_TOKEN`), and the values of `authenticationMethod` are not documented.
- A 14-day audit scan took up to 67 s on a very busy account. A check that takes longer than
  its limit is cancelled and ends as `TemporaryFailure`.
