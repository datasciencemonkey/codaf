# Lakebase Postgres & `pgserver` Testing Know-How

Verified lessons captured while building and testing CoDAF Issue #4 against real embedded PostgreSQL 16.2 (`pgserver==0.1.4`).

## Embedded Postgres (`pgserver==0.1.4`) Socket-Path Trap
- Linux Unix domain sockets have a hard 107-byte path ceiling. Placing `pgserver` data dirs inside deeply nested git worktrees fails `pg_ctl` startup.
- Always allocate `pgserver` data dirs under `/tmp` (`tempfile.mkdtemp(prefix="codaf_pg_")`) in `tests/conftest.py` (session-scoped) and drop/re-migrate `codaf` schema per test (`DROP SCHEMA IF EXISTS codaf CASCADE`) for ~1.5s full-suite speed.

## `pg_dsn` alone = a new install (#240)
- **The shared state.** `pg_dsn` is one server per session, and under xdist that means per
  worker, so every test on a worker shares it. Only `db_conn` (and a few tests by hand) reset the
  `codaf` schema. A test
  that took `pg_dsn` alone inherited whatever the previous test on that worker left:
  - `codaf.cred_key_checks` rows (#195). `bootstrap_runtime(..., cred_key="v1:<other secret>")`
    then raised `CredKeyUnavailableError` ("key id 'v1' is missing or is not the key that sealed
    this install's data"). Each boot test picks its own `v1:` secret.
  - Tables. `test_lakebase_sp_oauth_provider_tls_verify_full_and_redacted_repr` took a
    `PostgresLeaderLease` before booting, so run alone it failed with `codaf.leader does not
    exist`. It only passed when some earlier test had migrated.
- **Why it was flaky, not broken.** Almost every test uses `db_conn`, so a reset usually ran
  between two boot tests. CI failed only when xdist put two boot tests with different `v1`
  keys on one worker with no `db_conn` test between them.
- **Reproduce it deterministically under `-n 4`.** `--dist each` runs every listed test on
  every worker, in command-line order:
  `uv run --no-sync pytest -n 4 --dist each -p no:cacheprovider <boot test A> <boot test B>`.
  Before the fix this gave 4 failures out of 4 (one per worker) for the supervision test then
  the lakebase test, and for `test_install_owner_189`'s boot then the supervision test.
- **The fix.** `tests/conftest.py`'s autouse `_new_install_for_pg_dsn_tests` drops the `codaf`
  schema before any test that requests `pg_dsn` (directly or through a fixture) but not
  `db_conn`. Such a test now always starts with no `codaf` schema (the `agentbricks` schemas
  and roles are not reset), and a hidden dependency on an earlier migration fails every time
  instead of sometimes. A test that needs migrated tables takes `db_conn` too; the lakebase test
  now does (`usefixtures`). About 16 pg_dsn-only tests still drop `codaf` by hand before
  booting; that is now redundant but harmless, and was left alone to keep this fix small. A
  module- or class-scoped fixture on `pg_dsn` would be reset under it before every test: use
  `db_conn`. No retries, no sleeps.

## Single-Row `codaf.leader` Fencing & Multiple Advisory-Lock Keys
- Worker (`0x434F44410001`), Omnigent supervisor (`0x434F44410002`), and migrations (`0x434F44410099`) MUST use distinct Postgres advisory-lock keys on dedicated direct (non-pooled) connections.
- **Subtlety:** Only `WORKER_ADVISORY_LOCK_KEY` increments `codaf.leader.epoch`. Non-worker locks (like Omnigent supervisor) must NOT bump `codaf.leader.epoch`, otherwise acquiring the Omnigent lock would immediately fence out the live background worker.
- Use `fenced_tx(conn, expected_epoch=...)` (`SELECT epoch FROM codaf.leader WHERE id = 1 FOR SHARE`) for multi-statement worker transactions (intake claim + ticket gate + event insert) and join `FROM codaf.leader l WHERE l.id = 1 AND l.epoch = %s` on run CAS updates.

## Partial Unique Preferences (`NULLS NOT DISTINCT`)
- `CREATE UNIQUE INDEX uq_codaf_prefs_active ON codaf.preferences (scope, factory_id, pref_key) NULLS NOT DISTINCT WHERE status = 'active'` works natively on PostgreSQL 16.2 (bundled in `pgserver==0.1.4`) and Lakebase.
- Pair it with `CHECK ((scope = 'global') = (factory_id IS NULL))` so global rows always have `factory_id IS NULL` and factory rows always have a non-null `factory_id`.
- Inside `activate()` and `promote_to_global()`, wrap `UPDATE ... SET status = 'superseded'` and `UPDATE ... SET status = 'active'` in one `async with conn.transaction():` block with `FOR UPDATE` on the target row so quarantined replacements never trigger unique-constraint races.

## `AsyncConnectionPool` Per-Request Isolation & Safe `make_conninfo` (`#54`)
- NEVER share a single `psycopg.AsyncConnection` across concurrent FastAPI HTTP handlers, background worker ticks, and `DatabricksCredentialBroker` (`async with conn.transaction():`) — concurrent coroutines collide with `OutOfOrderTransactionNesting`, `InFailedSqlTransaction`, and silent rollbacks of unrelated autocommit writes.
- Use `psycopg_pool.AsyncConnectionPool(conninfo=dsn, min_size=2, max_size=12, open=False, kwargs={"autocommit": True})` attached to `app.state.db_pool`, borrowing isolated connections via `codaf.db.pool.request_db_connection(request)` and `acquire_connection(db)`.
- Always construct `PG*` DSNs via `psycopg.conninfo.make_conninfo(...)` — string-interpolated `postgresql://{user}:{password}@...` crashes with `psycopg.ProgrammingError` whenever `PGPASSWORD` contains `@`, `:`, `#`, `%`, or `/`.

## `uv sync` in Fresh Worktrees
- Running `UV_DEFAULT_INDEX=https://pypi-proxy.cloud.databricks.com/simple uv sync` without `--frozen` rewrites `uv.lock` with internal proxy URLs (caught automatically by `scripts/audit_marketplace_build.py`). Don't `uv sync` on Arca: install with the `uv venv` + `uv export --frozen` + `uv pip install` recipe in AGENTS.md §4, and run `scripts/rewrite_lockfiles.py` after intentional lock updates.
