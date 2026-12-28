---
description: Second installs on a used database, and the deploy health check - how another install's schema is recognised, what the platform's health check does, and what an upgrade that fails leaves behind
---
# Second installs and failed upgrades (#448)

- **Whose schema is it?** `refuse_schema_of_another_install` asks Postgres if this role owns
  `codaf` (`pg_has_role(current_user, nspowner, 'USAGE')`). Ownership, not access: each app has its
  own service principal, so a new app never owns an old app's schema, even with every grant on it.
  An admin who wants to move a record to a new app has to change the owner, not add grants.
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
  be written in `databricks.yml`. Not tried live: whether a bundle deploy reads it from `app.yaml`.
- Tests that need a second role use their own database, not only their own role: `pg_dsn` is shared,
  and an `agentbricks` schema left by another test belongs to the superuser.
