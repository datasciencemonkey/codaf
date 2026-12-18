# PartyFact v1 Flags & Audit Allowlist (#136)

## Flags that stay off on every target
- `enable_terminal`, `enable_in_app` and `require_passkey` must be `"false"` as the variable **default** and in **every** target's `variables` (including targets added later). `scripts/audit_marketplace_build.py` (`OFF_ON_EVERY_TARGET`) enforces this, plus the env wiring `CODAF_ENABLE_TERMINAL=${var.enable_terminal}`, `CODAF_ENABLE_IN_APP=${var.enable_in_app}` and `CODAF_REQUIRE_WEBAUTHN=${var.require_passkey}`. A target may not re-declare those env vars under `targets.<t>.resources.apps`.
- **Why the env wiring matters:** `codaf.config.load_settings` falls back to code defaults when an env var is missing. `CODAF_REQUIRE_WEBAUTHN` defaults to **true**, and `CODAF_ENABLE_TERMINAL` / `CODAF_ENABLE_IN_APP` default to **on** whenever `CODAF_DEV_MODE=true` or `CODAF_BUILD_VARIANT != marketplace`. A missing env line flips the flag back on without any change to `databricks.yml` variables.
- **`app.yaml` (not a DAB target) still omits `CODAF_REQUIRE_WEBAUTHN`.** An `app.yaml`-only boot therefore runs with `require_webauthn=True` until the §11 `app.yaml` build work lands. It boots with the terminal and `in_app` off, because `CODAF_BUILD_VARIANT=marketplace`.
- The audit cannot see `databricks bundle deploy --var enable_terminal=true` CLI overrides. The flags stay "behind the flag", not removed (PartyFact §11).
- `auto_install_ug` only runs inside the `if settings.enable_terminal:` block in `runtime.py`, so with the terminal off it is inert. The audit still pins it `"false"` on `marketplace`.
- `tests/test_marketplace_exclusion.py::test_every_target_boots_with_terminal_in_app_and_passkey_off` resolves each target's app env (`${var.*}` → effective value) and runs it through the real `load_settings` with simulated `DATABRICKS_APP_*` runtime vars. Use that pattern to prove a DAB change actually reaches the boot settings.

## Secure-code allowlist
- `all-apis` / `databricks-cli` may appear **only** in `backend/codaf/auth/secure_code.py`. The match is an exact repo-relative path, so `auth/secure_code_helpers.py`, `auth/Secure_Code.py`, a nested `*/auth/secure_code.py`, and `backend/codaf/secure_code.py` all still fail.
- The allowlist skips only the two labels `forbidden_all_apis_scope` and `forbidden_databricks_cli_client`. Night Owl, `pat_rotator` and `/api/2.0/token/create` remain banned in that file.
- Audit still scans the DAB-synced file set, not the release tag tree. Scanning the tag tree (`git ls-tree -r <tag>`, PartyFact §11) is the rest of issue 1.

## Local verification
- `databricks bundle validate` is **not offline** on Arca: `/usr/local/bin/databricks` is a `dbexec` wrapper that downloads the CLI and needs `dbcert`. Under `env -i HOME=<tmp>` it fails before reading the bundle. Rely on the audit and tests, plus CI.
