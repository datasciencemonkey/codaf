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
  of a discriminated union on `event` (`run_event`, `run_end`, `turn`, `approval`). Since #220
  `/api/floor/runs/{id}/stream` sends `run_event`/`run_end` and `/api/a2ui/stream/{id}` adds
  `turn` frames (`floorplan-asks-220.md`); nothing sends `approval` yet.
- A Pydantic field called `schema` shadows `BaseModel.schema`: use
  `schema_: ... = Field(alias="schema")` with `populate_by_name=True, serialize_by_alias=True`.
  FastAPI serializes responses by alias, so the JSON key is `schema`.

## Mapping decisions (from existing data)
- `seq` = the run's place in `(started_at, run_id)` order over all runs: one `ROW_NUMBER()`
  CTE (`_SEQS`) joined by every query, so the Floor and Approvals agree. Not a correlated
  `COUNT(*)` per row (quadratic, and `codaf.runs` has no `(started_at, run_id)` index).
- `stage` = the furthest station: `pr_url` → shipped; else by state; a stopped run falls back
  to its newest `codaf.sandbox_attempts` row (`result_at` → publishing, `launched_at` →
  working, any attempt → sandbox).
- `sandbox_deleted_at` is real: `sandbox_attempts.deleted_at` (written by cleanup and the
  reaper). The `codaf.runs.sandbox_deleted_at` column is never written; don't read it.
- `needs_you`: only the latest attempt of a ticket (a retried run is history).
  `awaiting_input` → approval while it has a pending request (`command:<request_id>`) or no
  request rows at all (`question:<run_id>`). Once **every** request is decided the worker's
  `resume_decided_runs` queues attempt+1 only with the secure-code sign-in
  (`_new_attempts_allowed`), so signed out → sign_in, signed in → null (about to resume).
  `paused_auth` or a signed-out live Sandbox run → sign_in; `needs_human`/`failed` → stopped.
- `sandbox.state`: `deleted` (`deleted_at`), `ended` (attempt `ended_at` or a terminal attempt
  state, not yet reaped: added beyond the spec's three states, because "running" would lie),
  `starting` (`created`/`prepared`), else `running`.
- `pr.state` is what GitHub last said (the worker asks, #220); null until it has asked.
  `closed_unmerged` still has no writer, and `done` is only set on resumed `awaiting_input`
  parents, which have no PR.
- Approval ids: `proposal:<intake_id>`, `command:<request_id>`, `tool_write:<approval_id>`,
  `question:<run_id>`, `flag:<run_id>`. `actions` lists only decisions an existing route
  accepts: a proposal naming a deleted ticket, a non-approvable command and a pre-#184 MCP write
  get `["deny"]`; flagged content gets `["dismiss"]` since #220 (`floorplan-asks-220.md`).
- Decisions bind to what was shown, so the views carry what the approve routes need, beyond
  the spec where it lacks them: `ProposedRun` has `issue_number`, `body_hash`, `paths`,
  `depends_on` (plus `est_usd`, `issue_url`) and `ApprovalProposal.unknown_issues`;
  `tool_write` has `arguments_sha256` and `mcp_service` (#184); `SkillAdditionView` has
  `bundle_sha256` and every `text_files` entry (#187: the owner reads every byte). `command`
  already has `command_sha256`. The Agent sheet shows at most 10 pending additions in full.
- `allowed_link_hosts` = GitHub, the secure-code workspace host, and `settings.app_host` (what
  the A2UI `openUrl` validator allows), so the frontend and backend allowlists agree.
- `AgentView.agent.model` (the issue asked for it) reads only a public `model` attribute of the
  main agent; none has one yet, so it is null.
- Always null for now: `sandbox.url`, `omni_session`, `trace_url`, `owner.display_name`. Since
  #220 turns carry `activity`, `error`, `approval_ids` and `run_ids`, and the device `flow`s are
  filled (`floorplan-asks-220.md`); Databricks is still never `pending`.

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
- Every route change moves `shared/openapi.json`. A `be-` PR may carry the regenerated file
  only when the change is additive (#204, below); a breaking one follows a `contract-` PR.

## Additive regeneration from `be-` PRs (#204)
Director's call: a `be-` PR may carry regenerated `shared/openapi.json` and
`shared/events.schema.json` when the change is additive only. `scripts/check_contract_compat.py`
decides; `check_lane.py` runs it and waives only those two files (`shared/a2ui-catalog.json`
stays contract-only).
- **What it compares.** Both files at `HEAD` against `git merge-base <base> HEAD`, i.e.
  `base...HEAD` like the lane check, so a branch that is behind `main` does not see main's
  newer additions as removals. Committed state only: commit, then run
  `python3 scripts/check_contract_compat.py` (`--base <ref>` for another base). In CI `HEAD` is
  the PR merge commit.
- **Allowlist, fail closed.** Only known additive shapes pass: a new entry in `paths`, a path
  item (method), `responses`, `content`, `components.schemas`, `$defs` or a discriminator
  `mapping`; a new optional parameter; a new enum member; a member appended to a `oneOf` or
  `anyOf` of bare `$ref`s at the events schema's root or under `text/event-stream` (#312: a new
  event frame); a new field that is not required, or is nullable (`anyOf [..., {"type":
  "null"}]` or a `type` list with `"null"`) on a schema only the server sends. Prose keywords are
  skipped. Anything else is breaking, so a new kind of difference needs a rule here before it
  can pass. Fail-closed details: equality is JSON
  equality (`json.dumps(sort_keys=True)`, because Python has `1 == True == 1.0`); in a path
  item only HTTP methods are names (shared `parameters` go through the parameter rule); a
  `required` entry with no matching property is reported; a `$ref` parameter keys by its
  `$ref` and counts as required when added; a base-side file is "new" only when
  `git ls-tree --full-tree` shows no such path (any other git error raises).
- **View fields are all required** (no defaults, see above), so a new view field is in
  `required` too: it is additive only because it is nullable. A new non-null field is breaking
  even in a response.
- **Request side vs response side.** Pydantic makes `x: str | None` (no default) a required
  key, so on a request body a new nullable field breaks every old caller (422). The check
  collects the component schemas reachable by `$ref` from any `requestBody` or `parameters`
  (20 on the #203 contract, none of them views) plus everything inline under those keys; a new
  required field there is breaking, nullable or not. Only `x: str | None = None` (optional)
  passes. A schema used on both sides gets the request rule. Found by the #204 review: the
  first version applied "nullable = additive" everywhere.
- **Breaking on purpose (it surprises people).** Required → optional (the frontend's type
  becomes `foo?: T`); a field becoming nullable (`type` → `anyOf`: a type change); a new
  constraint (`maxLength`, `minimum`, `pattern`); a new `requestBody` on an existing operation;
  a `response_model` on a route that returned `{}`; renaming a view class (its component name
  and every `$ref` move). A new event frame was on this list until #312 taught the check that a
  union of named schemas gaining a member at its end is additive where live frames are
  (`open-chat-contract-312.md`). A member inserted, removed or reordered, a union holding a type
  or `null`, and any such union in an ordinary response field are still breaking.
- **Lists.** `enum` compares as a set, `parameters` by `(name, in)`, `required` with the
  properties. Other lists of the same length compare item by item, so a nullable enum
  (`anyOf [{enum: [...]}, null]`) gaining a member is additive.
- **Names maps vs keyword objects.** Keys under `properties`, `paths` and the like are names,
  so a field called `title` is compared, not skipped as prose.
- **The gate is contract-owned.** A `be-` branch may not touch `scripts/export_openapi.py`,
  `scripts/check_contract_compat.py` or `scripts/check_lane.py`, so an agent whose
  regeneration fails cannot loosen the classifier in the same PR. It is still not a security
  boundary: the job runs the PR's copy of `check_lane.py`.
- **Why a subprocess.** `python3 scripts/check_lane.py` puts only `scripts/` on `sys.path`,
  while the tests import `scripts.check_lane`; neither import spelling works both ways.
  `check_lane.py` runs the compat script with `sys.executable`, and it prints its own report.
- **Drift is not the lane job's job.** The `lane` job is the runner's bare `python3` and cannot
  run the export, so `tests/test_contract_drift_198.py` in the `backend` job proves the files
  match the code. A hand-edited "additive" `shared/openapi.json` passes the lane job and fails
  there.

## A breaking change through a `contract-` PR (#242, `TurnRequest.mode` optional)
The worked example of the order in AGENTS.md §5 rule 11: contract first, then the fe- follow-up.
- **The PR.** One line in `api/a2ui.py` (`mode: Literal[...] = "plan_coding"`), the regenerated
  `shared/openapi.json` (`mode` leaves `required`, gains `"default"`), and the route test
  sending a turn without `mode` (red was a 422). No `frontend/**`: the lane check allows the
  `contract-` branch only `shared/**`, `backend/codaf/api/**`, the gate scripts, `tests/**` and
  the CI file, and `frontend/` is the fe lane's.
- **The compat check still says breaking, and that is expected.** `python3
  scripts/check_contract_compat.py` on the branch prints `mode.default: added` and
  `mode: no longer required` (exit 1). `check_lane.py` runs it only for `be-` branches, so the
  `lane` job passes for `contract-`; the PR body says the change is intentional.
- **The frontend stays green before its regeneration.** `src/api/schema.test.ts` compares the
  sha in `schema.ts`'s header with `shared/openapi.json`: once they differ it only checks that
  every `Schemas["…"]` name `views.ts` uses still exists, so the stale `mode: "ask_genie" |
  "plan_coding"` (required) type keeps compiling and the old UI keeps sending it. The fe-
  follow-up runs `npm run api:gen` and stops sending `mode`.
- **Pick a default, not `| None`.** A nullable `anyOf` is a type change (breaking too), and
  `None` would hit `codaf.conversations.mode TEXT NOT NULL` on the legacy orchestrator path;
  the default keeps every server-side reader a plain string.

## Typing a reply that was an open object (#246)
`POST /api/proposals/{intake_id}/approve` and `POST /api/runs/{run_id}/retry` now carry
`response_model=ProposalApprovedReply` (with `tickets: LaunchedTicket[]`) and `RetryReply`.
The models live in `api/views.py`, under "Launch replies". The Floor's bay spawn reads
`tickets[].run_id` and `run_id`, so the compat check now guards them.
- **The body is unchanged, but the check says breaking.** The 200 schema goes from
  `{"type": "object", "additionalProperties": true}` to a `$ref`: `type` and
  `additionalProperties` are removed and `$ref` is added. This is the documented
  `response_model` case (here on an open object rather than `{}`), so it takes a `contract-` PR.
  The new component schemas themselves are additive.
- **The response is validated after the transaction has committed.** FastAPI checks the
  returned dict against `response_model` after the handler returns, and both handlers commit
  inside it. A model stricter than the data would therefore turn an approval or retry that
  already happened into a 500, and the client would retry something already done. So:
  - `run_state` stays `str | None`, and `launch_status` stays `str`. A Literal would also make
    `worker/launch.py`'s `LaunchStatus` contract surface outside the contract lane. Removing a
    member there would then need a contract PR that cannot touch that file.
  - `extra="forbid"` also applies after the commit: a new key in either handler's dict needs its
    model field in the same PR. The route tests (`test_proposed_runs_184.py`,
    `test_backend_cycle5b_idempotency_and_cas.py`) catch a missing one.
- **The idempotent replay goes through the same model.** The cached `response_json` has the
  same keys, and `extra="forbid"` holds, because the stored dict is the one the model was
  built from.

## Removing a request property whose model lives outside the contract lane (#257)
- `UpsertFactoryRequest.config` was `codaf.db.repos.FactoryConfig`, which a `contract-` branch
  may not edit. `api/factories.py` now subclasses it under the same class name, so the component
  stays `FactoryConfig` (pydantic names the component after the class, and the stored model is
  referenced by no route, so there is no collision), and overrides the field as
  `mcp_services: SkipJsonSchema[Any] = Field(default=None, exclude=True)`. The property leaves
  `shared/openapi.json`; a value a client still sends (any type: to the client it is now an
  unknown key, so a 422 would be wrong) is dropped from `model_dump()`, so never stored, and
  readers keep the stored model's default.
- The class docstring is the component's `description` in the contract: keep implementation
  notes in a comment above the class.
- `scripts/check_contract_compat.py` reports the removal as breaking (expected: that is why it
  is a contract PR); `frontend/src/api/schema.ts` keeps its old sha header until the next `fe-`
  PR regenerates it (`schema.test.ts` only checks that the views the frontend names still exist).
- Removing an `allowedActions` entry from `shared/a2ui-catalog.json` needs no code change: the
  Python validator and `A2UISurface.tsx` both read the file. Stop every server-built card from
  emitting the action first (here #257's PR B), or the card fails validation and is dropped.
