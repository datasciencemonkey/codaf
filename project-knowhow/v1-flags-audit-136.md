# PartyFact v1 Flags & Audit Allowlist (#136)

## Flags that stay off on every target
- `enable_terminal` and `enable_in_app` must be `"false"` as the variable **default** and in every target's `variables`. A target added later inherits the defaults and is checked too. `scripts/audit_marketplace_build.py` (`OFF_ON_EVERY_TARGET`) enforces this. It also requires each wiring line exactly once in the base app env: `CODAF_ENABLE_TERMINAL=${var.enable_terminal}` and `CODAF_ENABLE_IN_APP=${var.enable_in_app}`. (`require_passkey` / `CODAF_REQUIRE_WEBAUTHN` were the third pair until passkeys were removed in #193.)
- **Targets may not override `resources.apps.*.config` at all (env or any other key).** A target-level env list, or a whole config map, can replace the base one and drop the wiring lines silently. Duplicates are rejected too, because a dict built from the list keeps only the last entry. A top-level `include:` is rejected because it merges YAML the audit does not read.
- **Why the env wiring matters:** `codaf.config.load_settings` falls back to code defaults when an env var is missing. `CODAF_ENABLE_TERMINAL` and `CODAF_ENABLE_IN_APP` default to **on** whenever `CODAF_DEV_MODE=true` or `CODAF_BUILD_VARIANT != marketplace`. So a missing env line flips the flag back on with no change to the variables.
- **`app.yaml`** boots a Marketplace listing directly, and no DAB variable reaches it. The audit requires `CODAF_BUILD_VARIANT=marketplace` exactly once there, and the flag env vars must be `"false"` if present. Terminal and `in_app` are off there because the variant is marketplace.
- **Not auditable:** `databricks bundle deploy --var enable_terminal=true` and the `BUNDLE_VAR_enable_terminal=true` env override. The flags stay "behind the flag", not removed (PartyFact §11).
- `auto_install_ug` only runs inside the `if settings.enable_terminal:` block in `runtime.py`, so it is inert with the terminal off. The audit still pins it to `"false"` on `marketplace`.
- **Boot-test pattern:** `tests/test_marketplace_exclusion.py::test_every_target_boots_with_terminal_and_in_app_off` resolves each target's app env (`${var.*}` → effective value) and feeds it to the real `load_settings`. It runs twice: once as deployed, and once forced to `CODAF_BUILD_VARIANT=dev`, where a missing wiring line turns the flag on. Without the forced `dev` run, the marketplace defaults mask a dropped `CODAF_ENABLE_IN_APP` line.

## Secure-code allowlist
- `all-apis` / `databricks-cli` may appear **only** in `backend/codaf/auth/secure_code.py`. The match is an exact repo-relative path, so these all still fail: `auth/secure_code_helpers.py`, `auth/Secure_Code.py`, a nested `*/auth/secure_code.py`, `backend/codaf/secure_code.py`, and non-Python files such as `secure_code.txt`.
- The core scan covers **every** file under `backend/codaf` (not only `*.py`; `bootstrap/tools.json` is the only tracked non-Python file today), skipping `__pycache__` and `.pyc`. Symlinks under `backend/codaf` are rejected, so the path-keyed allowlist cannot be pointed at another file.
- The allowlist skips only the labels `forbidden_all_apis_scope` and `forbidden_databricks_cli_client`. Night Owl, `pat_rotator` and `/api/2.0/token/create` stay banned in that file.
- The audit still scans the DAB-synced file set, not the release tag tree. Scanning the tag tree (`git ls-tree -r <tag>`, PartyFact §11) is the rest of issue 1.

## Local verification
- `databricks bundle validate` is **not offline** on Arca. `/usr/local/bin/databricks` is a `dbexec` wrapper that downloads the CLI and needs `dbcert`, so under `env -i HOME=<tmp>` it fails before it reads the bundle. Rely on the audit, the tests and CI.
- To prove a test can fail after writing the check first, mutate the production file from a backup copy outside the tree, run the single test, and restore it. Never use `git checkout` on uncommitted work.
