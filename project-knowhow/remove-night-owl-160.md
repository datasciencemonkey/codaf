# Remove Night Owl; terminal tests as the opt-in `terminal` group (#160)

Owner decisions 2026-12-19: no Night Owl (secure-code sign-in, `v1-secure-code-138.md`, replaces
it), and the in-app terminal stays behind its off-by-default `enable_terminal` flag.

## What went
- `extras/codaf_night_owl/` (and `extras/` with it), `tests/night_owl_idp.py`, the five
  `test_night_owl_*` files and the Night Owl terminal CUJ.
- The `codaf.auth_plugins` seam: `auth/plugin_context.py`, `registry.load_auth_plugins` /
  `discover_plugin_routers` (`register_routers(app)` now takes only the app), the `AuthPlugin`
  protocols, runtime plugin start/close, `Settings.auth_plugin_paths`, the `auth_plugin_paths` DAB
  variable + `CODAF_AUTH_PLUGIN_PATHS` env line, and its Marketplace pin in the audit.
- The terminal auth-mode knob. Only a plugin could register a mode, so `terminal/auth_modes.py`,
  `POST /api/terminal/auth-mode{,/forget}`, the `knob` / `paused` fields and the `paused_auth`
  phase of `/api/terminal/ug/status` were unreachable. In production the routes already
  answered 404 without a plugin, because `attach_to` set `app.state.terminal_auth_modes` only
  when a mode was registered.
- `/api/setup/status` `unattended_auth`, and in the SPA: `AuthModeKnob`, its `App.tsx` wiring,
  the terminal `paused_auth` phase (`readiness.ts`, `TerminalView`, topology tone), and the Setup &
  Auth "Unattended Terminal Auth" card, with their tests and CSS.
- The know-how files `terminal-night-owl-mode-122.md` and `night-owl-prerequisites-127.md` (both
  unindexed). Git history has them if their device-code facts are ever needed.

## What deliberately stayed
- `DatabricksCredentialBroker` and its seams `get_access_bearer(min_valid_seconds=)` and
  `forget_session()`: secure-code sign-out calls `forget_session()`
  (`tests/test_broker_unattended_refresh.py` still covers them).
- The terminal OBO path: `TerminalBearerSource` (OBO token, else the CredentialBroker fallback),
  the sidecar, the metadata service and `ug_wiring`. `TerminalBearerSource.use()` and its listeners
  now have no production caller. They are kept as the #121 seam; delete them if nothing adopts
  them.
- The `codaf.terminal_auth_mode` table (migration 5). Applied migrations are never rewritten, so
  the table stays, now with no reader or writer.
- `config.py` offline-OAuth validation (`enable_offline_oauth`, `oauth_client_id`,
  `validate_oauth_client_and_scopes`) and the legacy `/api/auth/device-code/*` routes. They predate
  Night Owl and still serve the legacy broker path (see "Known follow-ups" in
  `v1-secure-code-138.md`).
- Audit: the Night Owl name ban (core, shipped SPA, staged tree), the PAT bans and the flag rules
  are unchanged. The Marketplace target keeps `sync.exclude: extras/**` and the audit still
  requires it, so a future `extras/` cannot ship by accident.

## The `terminal` marker (same pattern as `test-split-chrome-xdist.md`)
- `pyproject.toml`: `addopts = ["-m", "not chrome and not terminal", "-n", "4"]`, and the
  `terminal` marker is registered.
- Every `tests/test_terminal*.py` has `pytestmark = pytest.mark.terminal`. Every
  `tests/test_e2e_terminal_*.py` has `pytestmark = [pytest.mark.chrome, pytest.mark.terminal]`.
  `conftest.pytest_itemcollected` adds the marker to a file that forgets it.
- **Run once, not twice:** `conftest.pytest_collection_modifyitems` deselects terminal items
  unless the `-m` expression contains `terminal`. So `-m chrome` (the `chrome` job) leaves the
  terminal CUJs to `-m terminal` (the `terminal` job). The default `addopts` already names
  `terminal`, so the hook does nothing there.
- Gotcha: `pytest tests/test_terminal.py` alone collects nothing, because the default `-m`
  deselects it. Use `uv run --no-sync pytest -q -m terminal tests/test_terminal.py`.
- CI `terminal` job: builds `frontend/dist`, `uv sync --frozen`, checks `/usr/bin/google-chrome`,
  then `CODAF_REQUIRE_CHROME=1 uv run pytest -v -rA -m terminal`. The chrome skip-is-failure
  hooks apply to the terminal CUJs, as in the `chrome` job.
- Frontend terminal vitest files are unchanged and still run in the normal `npm test`.
- Tests that touch the terminal but are not named for it stay in the default run:
  `test_security_cycle5a_process_isolation.py` (terminal routes refused without process
  hardening) and the terminal step in `test_e2e_playwright_cuj.py`.

## Measured on the Arca (`-n 4`, other worktrees busy, so treat times as rough)
| Run | Before (main 9578f03) | After |
| --- | --- | --- |
| default `pytest -q` | 1195 passed, 40.3 s | 1005 passed, see PR |
| `-m chrome` | 8 passed, 97.1 s | 4 passed, see PR |
| `-m terminal` | (no marker) | 108 passed (105 backend + 3 CUJs), see PR |
