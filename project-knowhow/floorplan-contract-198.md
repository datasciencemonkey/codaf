# Floorplan contract: view models, `shared/openapi.json`, events schema, lane check (#198)

The frontend and backend factories trade capability through `shared/` (AGENTS.md §5 rule 11).
Field lists come from the Floorplan spec §7.2 ("The view models: exact fields the FE needs").

## Where things are
- `backend/codaf/api/views.py`: the models only (contract lane). `View` base is
  `extra="forbid"`, and no field has a default, so the schema marks every field **required**
  (nullable ones as `anyOf [..., null]`) with `additionalProperties: false`.
- `backend/codaf/api/floorplan.py`: the six read-only routes that fill them (`/api/floor`,
  `/api/floor/runs/{id}`, `/api/approvals`, `/api/connections`, `/api/agent`,
  `/api/conversation`). Composition logic; a `be-` PR may change it freely as long as the
  export does not move.
- Legacy routes (`/api/runs`, `/api/attention`, `/api/skills`, ...) are untouched. Their JSON
  shapes differ from the binding Floorplan fields and the old UI reads them, so the views live
  on new paths. The spec's `getRun` returns a `RunView`, so there is no separate
  `RunDetailView`.

## Export and drift
- `app.openapi()` builds the document even when `openapi_url=None` (production), so
  `scripts/export_openapi.py` calls `create_main_app` with fixed settings (never the caller's
  env) and writes the result. Output is stable across `PYTHONHASHSEED` values.
- The export drops each operation's `summary`, `description` and `operationId`: FastAPI derives
  them from handler names and docstrings, so keeping them would turn a docstring edit into
  contract drift. Schema descriptions stay (they document the view fields).
- `shared/events.schema.json` is `TypeAdapter(EventFrame).json_schema(mode="serialization")`
  of a discriminated union on `event` (`run_event`, `run_end`, `turn`, `approval`). No route
  emits these frames yet: that is the backend lane's next step.
- A Pydantic field called `schema` shadows `BaseModel.schema`: use
  `schema_: ... = Field(alias="schema")` with `populate_by_name=True, serialize_by_alias=True`.
  FastAPI serializes responses by alias, so the JSON key is `schema`.

## Mapping decisions (from existing data)
- `seq` = the run's place in `(started_at, run_id)` order over all runs (one `_SEQ` SQL
  expression, so the Floor and Approvals agree).
- `stage` = the furthest station: `pr_url` → shipped; else by state; a stopped run falls back
  to its newest `codaf.sandbox_attempts` row (`result_at` → publishing, `launched_at` →
  working, any attempt → sandbox).
- `sandbox_deleted_at` is real: `sandbox_attempts.deleted_at` (written by cleanup and the
  reaper). The `codaf.runs.sandbox_deleted_at` column is never written; don't read it.
- `needs_you`: only the latest attempt of a ticket (a retried run is history).
  `awaiting_input` → approval (its pending `command:<request_id>` ids, else
  `question:<run_id>`); `paused_auth` or signed-out live Sandbox run → sign_in;
  `needs_human`/`failed` → stopped.
- Approval ids: `proposal:<intake_id>`, `command:<request_id>`, `tool_write:<approval_id>`,
  `question:<run_id>`, `flag:<run_id>`. `actions` lists only decisions an existing route
  accepts: a proposal naming a deleted ticket, a non-approvable command and a pre-#184 MCP write
  get `["deny"]`; flagged content gets `[]` (no dismiss route yet).
- `tool_write` adds `arguments_sha256` and `mcp_service` beyond the spec so an approve call can
  bind to what was shown (the #184 rule); `command` already has `command_sha256`.
- Always null for now: `sandbox.url`, `omni_session`, `trace_url`, `owner.display_name`,
  both device `flow`s (pending flows are private to the sign-in services), turn `activity` and
  `error`. Never `pending` for Databricks or GitHub for the same reason. `approval_ids` and
  `run_ids` on turns are empty lists.

## Pitfalls
- An ISO timestamp in a query string loses its `+` (decoded as a space). Opaque cursors must
  be URL-safe: the conversation cursor is `<epoch microseconds>~<surface_id>`, computed with
  `timedelta` arithmetic so it round-trips exactly.
- `fnmatch` `*` crosses `/`, so `check_lane.py` treats `dir/**` as a prefix and fnmatches the
  rest. `git diff --no-renames` makes a move out of a lane show its old path.
- `GITHUB_HEAD_REF` is set on `pull_request` events only; without it the lane check is a
  no-op (pushes to `main`, `workflow_call` from the release). The job checks out with
  `fetch-depth: 0` so `origin/<base>...HEAD` has a merge base. Stdlib only: CI runs it with
  the runner's `python3`, no `uv sync`.
- Every route change moves `shared/openapi.json`, and a `be-` branch may not touch `shared/`,
  so a backend PR that adds, changes or deletes a route must follow a `contract-` PR (or be
  one).
