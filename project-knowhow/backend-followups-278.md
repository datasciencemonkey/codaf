# Backend follow-ups (#278): load_skill pages, no mcp_services, the runway hold, two view fields

Builds on `builtin-skills-on-264.md` (chat serves the bundle), `launch-readout-163.md` (the
Sandboxes and judge readout), `github-gate-258.md` and #272's signed-out hold
(`genie-routing-272.md`).

## `load_skill` pages (item 1, `skills/mcp.py` `_page`)
- The tool takes an optional `offset` (characters into the SKILL.md) and answers one page with
  `offset`, `next_offset` (null at the end) and `total_chars`. The tool description tells the
  model to call again with `next_offset`.
- **A page is measured as JSON-escaped bytes** (`LOAD_PAGE_BYTES` = 7 KiB): the reply goes through
  `json.dumps` (ASCII-escaped) before the 8 KiB `cap_tool_result`, so `é` costs 6 bytes, a
  newline or quote 2, and a non-BMP character 12. Counting characters or UTF-8 bytes would let a
  page of escaped text cross the cap again. A page ends after a line break when one falls in its
  second half.
- Measured on the bundled trees: 50 of 57 SKILL.md files take more than one page (165 pages in
  all, `java-jdbc` 8). The largest reply is 7,436 bytes, under the 8,192 cap.
- **UC skills:** the Skills MCP's `load_skill` takes only `full_name`, so the app pages the text
  the MCP returns. Every page is a fresh MCP call (it is stateless), so the text can change
  between pages if the owner republishes mid-read.
- Bad offsets fail before anything is read (`ValueError`: negative, a string, a bool). An offset
  at or past the end answers `{"error": "offset N is past the end of <id>'s SKILL.md (M
  characters)"}`.
- `read_skill_files` is not paged; its replies are still cut at 8 KiB.

## `FactoryConfig.mcp_services` dropped (item 3)
- The stored model is now also the request model: `api/factories.py`'s contract-only subclass
  went. Its docstring keeps the contract's description, so `shared/` did not move for this item.
- Pydantic's default `extra="ignore"` is what keeps old clients and old rows working: a request
  that still sends `mcp_services` is not a 422 (`test_api_board.py`), and the worker's
  `FactoryConfig.model_validate(factory["config"])` parses a row saved before.
- Migration **186** (`factory_config_drop_mcp_services`, block 18 beside 185's factory backfill)
  runs `config - 'mcp_services'` where `config ? 'mcp_services'`, so `GET /api/factories` stops
  returning it. Idempotent.

## `PreferenceDistiller` deleted (item 4)
- Its only caller was the retired orchestrator's never-enabled auto-distill hook (#273). The
  `PreferenceStore`, the sanitizer and their test stay
  (`tests/test_ai_cycle6_preference_sanitization.py`). Rows with `source_type =
  'owner_turn_distilled'` still show as "learned" on the Agent sheet. `anthropic` stays a
  dependency (the ticket drafter).

## Needs you `sign_in` in the sign-in's last hours (item 5, `api/floorplan.py` `_short_runway`)
- Gate #6 compares `broker.remaining_ttl_seconds()` with the factory's
  `wall_clock_limit_minutes * 60` (240 minutes by default). Secure-code refresh tokens end 24 h
  after sign-in, so for its last 4 hours every approved run waited queued with no reason.
- The Floor reads **the same broker object** the worker's Gate reads (`runtime` hands one
  `broker` to the app state and to `FactoryWorker`), and the run's limit from its factory row
  (`f.config ->> 'wall_clock_limit_minutes'`, unset = the `FactoryConfig` default). A queued run
  whose runway is short gets the existing `sign_in` reason, as #272 did signed out: no contract
  change. A broker read that fails shows no hold rather than failing the page.
- **Only with the secure-code sign-in** (review): the TTL is read through
  `secure_code_credential_provider(broker)`, as `_secure_code_signed_out` is. An OBO-only broker
  answers 0 seconds, so every queued run would say `sign_in` on a build where the secure-code
  start route answers 503: a dead end.
- `/api/floor` reads `_missing` once and passes it to `_run_views`, so the sections and the
  bays never disagree at the threshold (and the credential row is read once, not twice).
- The limit is read as a whole number, `120` or `120.0`, as the worker's lax `FactoryConfig`
  parse takes it.
- The secure-code device flow can start while signed in
  (`ConnectionsView.databricks.background` stays `on`, with `expires_at`), so signing in again
  is the fix.

## `RunView.parent_run_id` (item 6) and `AgentView.install` (item 7)
- `parent_run_id` is the column retry and approve-and-resume already write. A relaunch of the
  same ticket (`worker/launch.py`) writes none, so it is null there too. It is always one of
  `chain_run_ids`: delete takes the whole chain (#266).
- `install` is `{sandboxes, injection_judge}` read by `api/setup.py`'s `sandbox_reachability`
  and `injection_judge`, which `/api/setup/status` now uses as well. `checked_at` is ISO 8601
  here (the setup route keeps its float). A Sandboxes read that raises leaves `sandboxes` null
  rather than saying unreachable.
- **`/api/agent` is polled** (`useAgentView` `poll: true`, mounted by the Floor shell), unlike
  `/api/setup/status`. So: the first read after a restart waits for the one list probe (at most
  4 s); `agent()` starts `_install` first so it overlaps the sheet's other reads. While the Floor
  is open and no other SDK call is recent, one `GET /api/2.0/sandboxes?page_size=1` runs on the
  owner's secure-code token about every 300 s (stale-while-revalidate, single-flight, never a
  create).
  `install` is null only in a build with neither a Sandbox client nor a worker preparer (tests).
- **`/api/setup/status` has no frontend caller.** `frontend/src/api/connections.ts`'s
  `setupStatus()` is defined but nothing calls it, since the Launch page went in S9. Removing a
  path is breaking (AGENTS.md §5 rule 11), so a `contract-` PR drops it once the Agent sheet
  reads `install`: then the route, the `setupStatus()` client and `SetupStatusData`, and the
  route halves of `test_setup_status_163.py` / `test_bootstrap.py`.

## Frontend follow-ups (fe lane)
**Done in #269** (`fe-followups-269.md`): `api:gen`, the queued `sign_in` caption and the Advanced install readout; the attempt chain is #293's. 

- `npm run api:gen` for `parent_run_id`, `install` and the three new schemas.
- `runsModel.trackOf`: a queued run with `needs_you.reason === "sign_in"` still reads "Queued ·
  1st in line". Caption it "Sign in again so this run can finish" (the owner's words), and let
  its action start the secure-code flow while `background.state` is `on`.
- Draw the attempt chain on one bay from `parent_run_id`.
- Show `install.sandboxes` and `install.injection_judge` in the Agent sheet (the old Launch copy
  is in `launch-readout-163.md`), then the `contract-` PR above can drop `/api/setup/status`.
