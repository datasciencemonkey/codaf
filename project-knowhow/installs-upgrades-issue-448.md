---
description: Second installs on a used database, and the deploy health check - how another install's schema is recognised, what the platform's health check does, and what an upgrade that fails leaves behind
---
# Second installs and failed upgrades (#448)

- **Whose schema is it?** `refuse_schema_of_another_install` looks at who owns what is *in* `codaf`
  (`pg_has_role(current_user, owner, 'USAGE')`), not only at who made the schema: an admin may have
  made it by hand for this app, and that install must keep working. A schema of someone else that
  is empty needs both USAGE and CREATE. Ownership, not access: a new app has its own service
  principal, so it never owns an old app's tables, even with every grant on them.
- **Moving a record to a new app** needs `REASSIGN OWNED BY <old role> TO <app role>` and the old
  encryption key. `ALTER SCHEMA codaf OWNER` alone moves no table; that half-done state is locked
  too. The old key is raw bytes in `partyfact-<old app name>`, which cannot be bound as
  `codaf-cred-key` (that must be text), so the new app needs the old name.
- The `agentbricks` schema is not checked. The main agent opens it at the first chat turn, not at
  the start, so an old one left behind without `codaf` breaks the chat, not the start.
- It runs twice: before the encryption key (a reinstall under the old name also cannot read the old
  app's key, and that screen would send the admin the wrong way), and again under the migration lock
  (two new installs can start on one empty database at once).
- **The health check** is the `health_check` map in `app.yaml` (`path`, `timeout_seconds`, maximum
  300). Databricks repeats the GET until a 2xx, at a deploy **and at every start**. So a locked
  install must answer 200, or its screen is never shown: use `/api/health`, never `/ready`.
- It needs no code in the app: nothing listens before `bootstrap_runtime` is done, and a failed
  migration ends the process. Do not start the server earlier to show progress.
- The old version survives a failed upgrade only with **zero-downtime deployments** (always on for
  new apps, a switch under Settings > Compute for older ones). Otherwise the app stops.
- A bundle's `config` takes only `command` and `env` (CLI 1.32 schema), so the health check cannot
  be written in `databricks.yml`. A bundle deploy reads it from `app.yaml`: the
  build log says "Waiting for healthcheck /api/health" and "Healthcheck passed" (2026-12-28, #460).
- Tests that need a second role use their own database, not only their own role: `pg_dsn` is shared,
  and an `agentbricks` schema left by another test belongs to the superuser.
