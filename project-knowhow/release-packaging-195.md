# Release packaging (#195, rest of build-plan issue 1)

A Marketplace or Labs listing ships `git_url@tag` and boots from `app.yaml` alone: no DAB
variable, no `sync.exclude`, no required resource. Code: `backend/codaf/auth/cred_key.py`,
`server.serve_app`, `scripts/audit_marketplace_build.py --git-ref`, `.github/workflows/release.yml`,
`docs/INSTALL.md`.

## Credential-encryption key (§6.5)
- Order: explicit `cred_key=` (tests) → `CODAF_CRED_KEY` (DAB `value_from`) → dev-mode throwaway
  → a bound `codaf-cred-key` secret resource → the app scope `partyfact-<app>` / `cred-key`.
- **Bound resource discovery without `app.yaml`:** a bound resource reaches the env only through
  a `valueFrom` line, and `app.yaml` cannot name a resource most installs never bind (unverified
  what the platform does with a dangling `valueFrom`, so it is gone). So the app reads `apps.get(name).resources` as its SP, finds the one named
  `codaf-cred-key`, and reads `secrets.get_secret(scope, key)` (the binding grants the SP READ).
- **Never regenerate:** only `SecretNotFound` lets the app create a key, and the SDK adapter
  raises it for `ResourceDoesNotExist` (`RESOURCE_DOES_NOT_EXIST`) only. A plain `NotFound`
  (`ENDPOINT_NOT_FOUND`, a proxy 404) is a failure (review finding). Forbidden, transient (after 2 retries),
  malformed (not 32 bytes) and a bound-but-unreadable resource all raise
  `CredKeyUnavailableError`; nothing is written and no other key is used.
- **Race:** `put_secret` has no create-if-absent, so two booting instances could each write a
  key. Creation runs under `pg_advisory_xact_lock(0x434F44410003)` on the app's Lakebase pool
  (`SET LOCAL lock_timeout = '60s'`), re-reads inside the lock, and reads the stored value back
  before use. `tests/test_cred_key_bootstrap_195.py` races two resolvers on two real pgserver
  connections against a slow fake; removing the lock makes it fail (mutation-checked).
- **Writes outlive the read timeout:** `create_scope` / `put_secret` are awaited until the SDK
  returns (its HTTP timeouts bound them). `asyncio.wait_for(to_thread(...))` abandons the await,
  not the thread, so a timed-out write used to release the lock while the PUT could still land
  over another instance's key (review finding, reproduced).
- **Key checks (`codaf.cred_key_checks`, migration 111):** per key id an HKDF check value of the
  key (`info=b"codaf-key-check-v1"`, hex; not the key, and no weaker than the ciphertext rows
  already are). `verify_key_checks` runs after migrations on every non-dev boot: every recorded
  id must be in the ring with the same key, else `CredKeyUnavailableError` (locked boot). It
  verifies, inserts new ids `ON CONFLICT DO NOTHING`, then verifies again, so two first boots with
  different keys cannot both serve. This is the backstop for anything that swaps the key: an
  overwritten secret, an added, changed or removed binding, a hand-edited env. Retiring a key id
  on purpose means deleting its row as the app SP.
- **Key id `pf1`:** the app-scope key is stored as 32 raw bytes (`bytes_value`, base64) and used
  as the spec `pf1:<hex>`. When an env or bound key wins and the app scope also holds a key, it
  is appended to the ring (`<winner>,pf1:<hex>`), so rows sealed before an admin bound a
  resource still decrypt and verify. If that key exists but cannot be read, boot locks (it is
  never silently left out). Unbinding a resource now locks too (the key check), rather than
  booting on a fresh key.
- **Locked boot:** `bootstrap_runtime` resolves the key after the pool opens, before migrations.
  `server.serve_app` catches `CredKeyUnavailableError` and serves `InstallOwnerBinding.locked`:
  `unavailable` state even when `CODAF_OWNER_USER` is set, so every route but health and the claim
  screen is 403 and the claim screen's admin box shows the reason. Logs carry the source name only.
- `install_owner.app_service_principal_client(env)` is the shared SP `WorkspaceClient` factory
  (oauth-m2m; `None` without host, client id and secret).

## Boot from `app.yaml` alone
- `tests/test_runtime_boot.py` clears `CODAF_*`, `DATABRICKS_*`, `PG*`, sets `app.yaml`'s env
  plus the Apps runtime env, and runs `serve_app` with fake Apps/Secrets APIs and a fake JWKS. It
  asserts `GET /` is the claim page, the creator's status is `claimable`, the terminal is off
  (`in_app` is gone since #205), and no `codaf.*` row contains the key. Two test-only departures:
  `DATABRICKS_CLIENT_SECRET` is left out (else the Lakebase password comes from SP OAuth) and
  `CODAF_PATH_A_SOCKET` is per test (xdist). The SP's Postgres role must exist for the grants.

## Tag-tree audit zones (`--git-ref <ref>`, §20 item 5)
| Zone | Paths | Rules |
| --- | --- | --- |
| core | `backend/codaf/**` | every `FORBIDDEN_CORE_PATTERNS` ban (secure-code allowlist unchanged), Night Owl/PAT file names, strict UTF-8, hosts |
| runtime | everything not below: root `app.yaml`, `databricks.yml`, `pyproject.toml`, `uv.lock`, `shared/`, `frontend/` incl. `src/` and the committed `dist/`, `.github/` | every `FORBIDDEN_CORE_PATTERNS` ban, internal proxy/FEVM hosts, `.md` included; lockfile host; the `databricks.yml`/`app.yaml` config rules |
| skills | `skills/**` (vendored but loaded at runtime) | hosts; Night Owl in non-`.md` files; `all-apis`/`databricks-cli` allowed (they document the public CLI client) |
| data | `docs/`, `tests/`, `project-knowhow/`, `scripts/`, root `*.md` and `LICENSE`, `frontend/src/*.test.*` and `*.fake.*` | credential scan only |
- Every zone gets the credential scan (BundleChecker's patterns, read from `security/secret_patterns.py`, plus `dose…` OAuth secrets and
  JWTs); errors name the label and path, never the match.
- Tree-wide rejects: symlinks (`120000`), submodules (`160000`), LFS pointers (the audit cannot
  see what they ship) and a root `app.yml` (Databricks Apps reads it too; also refused in the
  working-tree mode, any case). Only real images and fonts skip the text rules, by suffix **and**
  magic bytes (`BINARY_MAGIC`), so `evil.js.png` holding text is read; a NUL byte never makes a
  file binary (JS allows one in a comment; review findings). `skills/` also bans PAT minting and
  `pat_rotator`.
- Review findings fixed here: runtime files used to get only the Night Owl and host rules, so
  `/api/2.0/token/create` or `all-apis` in `frontend/dist` passed; `skills/` was plain data, which
  dropped the host ban the working-tree audit applies to it.
- The ref must match `^[A-Za-z0-9][A-Za-z0-9._/@{}^~-]{0,199}$` (no option injection) and
  resolve with `rev-parse --verify <ref>^{commit}`. Blobs come from one `git cat-file --batch`,
  git runs with `GIT_CONFIG_GLOBAL=/dev/null`, `GIT_CONFIG_NOSYSTEM=1`.
- Not caught (by design): obfuscated strings (`"night" "_owl"`, escapes). The build-to rules ban
  obfuscation; review catches it.
- `--git-ref HEAD` reads the last commit, not the working tree, so CI runs it as a step rather
  than a pytest test (a test would fail on every uncommitted fix).

## v1 scopes
- `ai-gateway genie sandbox workspace.workspace files sql`, pinned exactly by the audit; targets
  may not override `user_api_scopes`. `terminal/bearer_source.OBO_USER_API_SCOPES` mirrors it.
- Traced use under OBO (2026-12-19): only `/ai-gateway/*` (orchestrator chat, Genie One MCP,
  Agent Bricks model and Skills MCP). Sandboxes, run folders, UC skills and `/api/2.0/fs` run on the
  secure-code `all-apis` token; Lakebase and the Apps API on the SP; warehouses and SQL inside the
  Sandbox on its own credential. So `sandbox`, `workspace.workspace`, `files`, `sql` are unused by
  OBO today and front-loaded for the signed-out OBO path (§6.1, §6.4). `genie` is needed only if
  the gateway enforces it on the Genie One MCP. Unverified live: chat with `ai-gateway` alone
  (the old list also had `model-serving`).

## Release workflow
- `release.yml`: `workflow_dispatch` (version) or a `v*` tag. Job `ci` calls `ci.yml` (which gained
  `workflow_call`). Job `build` (read-only, `persist-credentials: false`) runs `npm ci` and the
  build and uploads `dist` as an artifact, so npm install scripts never run next to a token that
  can push. Job `package` (`contents: write`, default `GITHUB_TOKEN`, no other secret) installs
  no npm packages (the audit runs as `uv run --no-project --with pyyaml==6.0.4`), validates the
  version with a bash `[[ =~ ]]` whole-string match (a `grep -E` check passes a second line, which
  could inject into `GITHUB_ENV`; review finding), passes it through env, never inlined, refuses an existing `release/<v>` or `release-<v>`, builds dist, force-adds it on
  `release/<v>`, runs the tag-tree audit on that commit, then `git push --atomic` the branch and
  annotated tag. Pushing `release-*` cannot retrigger it (`v*` only, and `GITHUB_TOKEN` pushes
  start no workflows).
- `actionlint` is not on the Arca; `actionlint-py` from the PyPI proxy in a throwaway `/tmp` venv
  (Python 3.11) works. No `shellcheck` is installed, so `run:` scripts were read by hand.
- A listing must name `release-<v>`, never `v<v>`: the `v` tag points at the commit without dist.
- Manual runs can release any branch; requiring an ancestor of `main` is a follow-up.
- Dry run (no push): a clone with the built dist committed (32 files) passes `--git-ref HEAD`.

## Follow-ups
- Narrow race left (second review): the SDK's client-side HTTP timeout can fire while the server
  still applies a `put_secret`; another instance could then create its key and the late write
  replace it. The key checks catch it (locked boot), but rows sealed in between are lost. A fix is
  a unique secret name per write (`cred-key-<uuid>`) picked deterministically via `list_secrets`.
- The first boot after upgrading records whatever key it has. An existing install whose first
  post-upgrade boot already has a wrong key would record it. A check that opens one
  `codaf.credentials` row before the first record would close that.
- A `*.fake.*` file imported by production code is treated as data; its strings would still be
  caught in the committed `dist/` at release.
- Live-check from inside an app that the SP may create a scope and read a secret back.
- Connect GitHub needs `CODAF_GITHUB_CLIENT_ID`, which a listing cannot pass; a listing ships
  with GitHub unconfigured until that has a runtime setting.
