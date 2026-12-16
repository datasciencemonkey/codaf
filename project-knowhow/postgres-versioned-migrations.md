---
description: Always append new Postgres columns/tables as a new VERSIONED_MIGRATIONS entry — never rely on V1 SCHEMA_SQL for upgraded Lakebase databases
---

# Versioned Postgres Migrations & Live Lakebase Upgrades

## Never add new columns solely to `SCHEMA_SQL` (Version 1)
- `run_migrations()` in `backend/codaf/db/migrations.py` skips any version already recorded in `codaf.schema_migrations`.
- Fresh pgserver test databases execute Version 1 from scratch, so adding `ALTER TABLE ... ADD COLUMN IF NOT EXISTS ...` inside `SCHEMA_SQL` passes every fresh-DB test — **but silently breaks every existing production Lakebase database** that already recorded Version 1!
- Real incident caught in production (`9cefok` Lakebase after PR #93): `genie_conversation_id` on `codaf.conversations` and `mode`/`prompt` on `codaf.a2ui_surfaces` were added only to V1 `SCHEMA_SQL`, causing every live `Ask Genie` turn to crash with `UndefinedColumn` before progress streaming even began.

## Required Guardrails
1. Every new column, constraint, or index added after initial launch MUST be appended as a new `(version, name, MIGRATION_VN_SQL)` entry in `VERSIONED_MIGRATIONS`.
2. Add a pre-upgrade regression test (see `tests/test_migration_v4_upgrade.py`) that drops the new columns on a DB with prior `schema_migrations` versions recorded, runs `run_migrations()`, and exercises the live API end-to-end.
3. Never swallow exceptions silently in background SSE tasks (`backend/codaf/api/a2ui.py`): always `logger.exception(...)` (with `logging.basicConfig` configured in `codaf.server.main()`) so `databricks apps logs --source APP` shows root causes immediately, while surfacing only secret-free error diagnostics to the UI.
