---
description: The edition flag (#373). How a feature is kept out of the validation app, what reads None there, and how to write a test for either edition.
---
# One codebase, two editions (`CODAF_DEVELOPER_MODE`, #373)

`Settings.developer_mode` is read once in `config.load_settings`. Off (the default) is the
validation app; on needs `CODAF_BUILD_VARIANT=dev` or a local `CODAF_DEV_MODE=true`.

- **A new developer route** goes in a module named in `DEVELOPER_ROUTES` in `editions.py`, and on
  `DEVELOPER_ROUTES` in `tests/test_app_and_route_audit.py`. A module holding both kinds is split:
  `floor_views` (from `floorplan`), `auth_secure_code` (from `auth`), `skills_write` (from
  `skills`). Paths and shapes stay, so only the order of `shared/openapi.json` moves.
- **What the validation app does not have:** `app.state.worker`, `github_vault`, `sandbox_client`,
  `prepare_worker` and `omnigent_supervisor` are not set, so read them with `getattr(..., None)`.
  `DualListenerServer.path_a_app` is None. The developer part sets them (`developer/runtime.py`).
- **Core's own views ask the part, not the flag (#394).** `/api/agent` and `/api/connections` get the
  worker, Sandbox and sign-in rows from `editions.readouts(settings)`. Its defaults (`part.Readouts`)
  are what the validation app says; `developer/readouts.py` fills them.
- **The broker is OBO only there.** With the secure-code broker, a session stored before an
  upgrade would still be used, with no route left to sign it out. `bootstrap_runtime` refuses to
  start the validation app with a broker whose `uses_stored_sign_in` is true.
- **Where the edition is written:** `app.yaml` ("false", what a listing boots from) and
  `databricks.yml` (`targets.dev.variables`: `developer_mode: "true"` with `build_variant: dev`).
  The audit holds both, and refuses a root `manifest.yaml` that names the flag at all.
- **The workspace host used to come from the secure-code service.** Without it,
  `/api/connections` fell back to the app's own host, which would have dropped the workspace from
  `allowed_link_hosts` and blocked Genie's links. The runtime now sets `app.state.workspace_host`.
- **"Signed in" does not mean "can write skills":** the write routes are developer mode only, and
  `/api/agent` and `/api/skills` say so without looking at the sign-in.
- **`ai_decide`'s route hint names developer mode's kinds of message**, so the validation agent
  does not ask it. An agent instruction is more than the system prompt: check the tool
  descriptions and the per-turn hints too (`tests/test_edition_373.py`).
- **Forcing a flag off must reach every reader.** `serve_app` read `CODAF_ENABLE_OMNIGENT_HOST`
  from the environment itself, which would have skipped the flag.
- **Tests:** a settings dict without the flag is the validation app. For a developer feature add
  `"CODAF_DEVELOPER_MODE": "true"` (and `"CODAF_BUILD_VARIANT": "dev"` when `CODAF_DEV_MODE` is
  false). `AgentBricksMainAgent(developer_mode=True)` is separate from the settings when a test
  builds the agent itself.
