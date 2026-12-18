---
description: Night Owl prerequisites in the product (#127) - which prerequisites are checkable locally vs only by the IdP, IdP error-code mapping with raw text to logs only, the neutral /api/setup/status block, and real-Chrome line-break traps (ASCII hyphens, "=<", "24 h") in plain-text knob copy
---

# Night Owl prerequisites in the product (#127)

## What the owner needs (single source: `extras/codaf_night_owl/codaf_night_owl/prerequisites.py`)
- DAB vars, `databricks bundle deploy -t dev --var ...`: `build_variant=dev`,
  `auth_plugin_paths=extras/codaf_night_owl`, `enable_offline_oauth=true`,
  `oauth_client_id=CLIENT_ID`. `databricks.yml` wires each to `CODAF_<NAME>`;
  `tests/test_night_owl_prerequisites.py` pins the names to the bundle.
- A custom OAuth app with device-code authorization enabled by Databricks support, with scopes
  `model-serving ai-gateway unity-catalog genie files offline_access` (`unity-catalog` since #131).
  Each session ends after 24 h at most.
- `enable_offline_oauth=true` with no client id fails at boot (`load_settings`), so a running app
  can only be missing `enable_offline_oauth` and/or `oauth_client_id`; if the plugin is running,
  `build_variant` and the plugin path are already satisfied.

## Checkable locally vs only by the IdP
- Local (no network): the four DAB vars. The plugin hint prefixes `Missing: ...`; Setup & Auth
  reads `GET /api/setup/status` -> `unattended_auth` {`build_variant`, `plugin_paths`,
  `plugin_mode_loaded`, `offline_oauth_enabled`, `oauth_client_configured`} (client id as a
  yes/no only). Core stays neutral: the block names config, never the plugin.
- Marketplace builds (`build_variant=marketplace`) can never load the plugin, so the card shows a
  neutral "Dev deploys only" pill and no Set/Missing or "Checked at login" marks.
- `auth_plugin_paths` counts as set when `plugin_mode_loaded`: an installed entry-point plugin
  loads with no path (`registry.load_auth_plugins`).
- The Databricks card keeps pointing overnight *factory* runs at core offline OAuth
  (`enable_offline_oauth` + `oauth_client_id`, no plugin needed); only terminal agents need the
  plugin.
- IdP only: device code on the custom app, and its scopes. Setup & Auth labels them
  "Checked at login"; the sign-in error copy tells the owner which one failed.

## IdP error mapping
- `DatabricksOIDCError` now carries `.error` / `.error_description` (parsed from any >= 400 JSON
  reply on device start and poll; HTML bodies give `None`). Before, the start error had no code at
  all and the poll message embedded `resp.text`.
- `prerequisites.SIGN_IN_ERROR_COPY` maps `invalid_scope`, `unauthorized_client`,
  `invalid_client`, `access_denied`, `expired_token`, `slow_down`; `DeviceCodeUnsupportedError`
  (discovery lacks device code) has its own copy. Each is one line <= 160 chars, because the
  knob's error slot shows only the first line, truncated at 160.
- The raw `error_description` goes only to `logger.warning(... error=%s, description=%r)`; tests
  assert it never reaches the 409 detail or the knob status.
- Start failures also set the mode's `error`, so a reload still shows the next step.
- `slow_down` is a pending state: the poll interval grows by 5 s and the enabling `detail` says
  so. It becomes the error only if the *latest* reply was `slow_down` when the code expired; one
  early `slow_down` followed by no approval reads as a plain expiry.
- `httpx.TransportError` maps to "Couldn't reach Databricks", not to config-fix copy.
- Core OIDC exception messages embed the IdP `error` only if it matches `[a-z_]{1,40}`. Core's
  legacy `/api/auth/device-code/start` returns `str(exc)` to the browser.
- The browser logs each 409 from a refused ON as a console "Failed to load resource" error.
  That is expected; a CUJ that asserts zero console errors must not drive the start-error states.

## Real Chrome line-break traps in plain-text knob copy
The knob renders `detail` and `error` as plain `<p>` text with `overflow-wrap: anywhere`.
Probing headless Chrome with a 1px-wide div showed:
- An ASCII hyphen is a break opportunity: `model-|serving`, `ai-|gateway`, `sign-|in`. Knob copy
  shows scopes with U+2011 (non-breaking hyphen) and avoids hyphenated words. Because U+2011
  doesn't copy-paste as a scope, the hint says "copy them from Setup & Auth", whose ASCII `<code>`
  chips (`white-space: nowrap`) are the copy-safe source.
- `=` followed by `<`, `(`, `[` or `{` breaks (`oauth_client_id=|<id>`), so the placeholder is
  `CLIENT_ID`. `/` and `_` did not break.
- "24 h" splits across lines; use `24 h`.
- `test_knob_copy_has_no_ascii_hyphen_a_browser_could_wrap_at` guards all of this.
- A per-token check (a Range over each `\S+` whose client rects span more than one `top`) finds
  mid-token wraps faster than reading screenshots. It is in the #127 walk script.

## Visual QA recipe (fake IdP, temp HOME, `env -i`, `PATH=/usr/bin:/bin`)
- The launcher subclasses `tests/night_owl_idp.MockIdP` with a loopback `/__ctl` route that sets
  `start_error`, `poll_error`, `slow_down_always`, `advertise_device_code` and a short
  `expires_in`. Run three servers: plain (Marketplace defaults), plugin unconfigured, and plugin
  configured (`CODAF_ENABLE_OFFLINE_OAUTH=true`, `CODAF_OAUTH_CLIENT_ID=codaf-custom-oauth-app`).
- Handle SIGTERM in the launcher (`signal.signal(SIGTERM, lambda *_: sys.exit(0))`). Otherwise
  killing it orphans `codaf.server` and pgserver's postgres, and the next launch fails to bind.
- After a failed flow the knob status keeps the previous `error`. Wait for the expected error
  text, not just for the error element.
- Use `CODAF_AUTH_PLUGIN_PATHS=extras/codaf_night_owl` (relative to cwd) so the screenshots show
  the real deploy value.
