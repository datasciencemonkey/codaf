# Remove the in_app run target (#205)

Owner decision 2026-12-21 (PartyFact spec §12): every run goes to a Sandbox. People fire off many
work streams and watch them by repo or queue, so the in-app worktree target went.

## What went
- `execution/in_app.py` (`InAppWorktreeTarget`, `InAppDisabledError`, `InAppConcurrencyError`) and
  its 503 handler in `observability.py`.
- `execution/wrapper.py` (`run_foreground_wrapper`): its only production caller was the in-app
  target. Sandbox runs use `execution/codaf_wrapper.py`, which is untouched.
- `broker.get_model_serving_token` and `_refresh_with_idp`'s `scope` argument: only the in-app
  `apiKeyHelper` used them, and the rotation could narrow the secure-code session (#138 notes).
- `TargetHandle.work_dir` (in-app only).
- Gate check #4's in-app cap of 2 (`IN_APP_HARD_CONCURRENCY_CAP`, `GateContext.execution_target`,
  `GateContext.active_in_app_runs`) and the worker's in-app run count. Check #4 keeps the factory
  and industry caps; checks 1-3, 5 and 6 are unchanged.
- The worker's `_recover_interrupted_in_app_runs` at `start_leader`.
- `Settings.enable_in_app` / `CODAF_ENABLE_IN_APP`, the `enable_in_app` DAB variable, its env line
  and its `marketplace` override, and its entry in the audit's `OFF_ON_EVERY_TARGET`.

## What stayed, and why
- **`FactoryConfig.execution_target` keeps `Literal["sandbox", "in_app"]`.** Removing an enum member
  is a breaking contract change (#204), so it lands contract-first, after the frontend factory drops
  the old select. `scripts/export_openapi.py --check` stays clean on this branch.
- **The refusal lives in `FactoryRepo.upsert_factory`, not in a `FactoryConfig` validator.** That
  method is the only writer of factory configs, so every caller (today only `POST /api/factories`)
  is covered. A validator on the model would also run on stored rows: the worker's
  `FactoryConfig.model_validate(factory["config"])` sits inside `dispatch_queued_runs` with no
  `try`, so one old `in_app` config would raise on every tick and skip stall detection, the reaper
  and pruning. The route maps `RemovedTargetError` to `HTTPException(422, detail=...)`, so the
  error envelope's `detail` is the readable sentence and the old UI's `readErrorDetail` shows it.
  A pydantic validator would give the generic "Request payload validation failed".
- **Runs that still name `in_app` fail at once.** A factory saved before #205 can still say
  `in_app`, and a retry copies its parent's `target`. The dispatcher answers `None` for any name
  but `sandbox`, so such a run used to sit `queued` with no message. It held the ticket's
  one-active-run slot, and ten of them at the head of the queue (the pass reads the 10 oldest)
  starved every Sandbox run. `FactoryWorker._fail_queued_in_app_runs` now runs first in every
  dispatch pass: one UPDATE, fenced on `codaf.leader`, matching `r.target = 'in_app'` or the
  factory's raw `config->>'execution_target' = 'in_app'`. It sets `failed` with
  `IN_APP_REMOVED_SUMMARY` (re-save the factory as `sandbox`, then relaunch). It reads raw JSON
  before anything parses the config, so it keeps working after the enum member is dropped; the
  test inserts the factory as raw JSON for the same reason. We failed these runs rather than send
  them to a Sandbox so that an old queued run never launches compute without warning.
- `tests/test_sandbox_dispatcher_139.py` and `tests/test_runtime_components_137.py` still pass
  `"in_app"` as an example of a name the dispatcher refuses (the fail pass above normally gets
  there first).
- The browser terminal ("in-app terminal") is a different feature and stays behind `enable_terminal`.

## Tests that moved
- The run-folder SSE replay (`f:<seq>` ids + SSE headers) moved to
  `tests/test_backend_cycle5b_live_sse_and_async_a2ui.py`, with a seeded run folder. The `/input`
  answer it also asserted is in `tests/test_backend_cycle5b_idempotency_and_cas.py`.
- The worker e2e that drove `InAppWorktreeTarget` went. The Sandbox loop is
  `tests/test_worker_publish_145.py`. Its compiled-bundle checks (skills, `input_request.json`,
  allowed paths, HTTP `mcp.json`) became a compiler unit test in `tests/test_worker_e2e_pipeline.py`.
- The marketplace audit cases that used `enable_in_app` (dev-target override, missing variable,
  dropped env line) now use `enable_terminal`, so each audit branch is still exercised.
- Gate check #4 is now tested through both the factory and the industry cap.
- The deleted in-app worker e2e was the only worker-level check that a replay tick opens no second
  PR; `test_a_finished_sandbox_run_opens_the_pr_and_records_its_outcome` now asserts it.

## Follow-ups
- **Contract-first PR:** drop `in_app` from `FactoryConfig.execution_target` (and so from
  `shared/openapi.json`) once the frontend factory has removed the old select. Ship a one-line data
  migration with it (`UPDATE codaf.factories SET config = jsonb_set(config, '{execution_target}',
  '"sandbox"') WHERE config->>'execution_target' = 'in_app'`): a run launched between the fail pass
  and the queue read would otherwise reach `model_validate` and raise on every tick. Then drop
  `RemovedTargetError` too, since the type itself refuses the value.
- **`report.json`:** the deleted `execution/wrapper.py` was the only code that wrote it. The
  worker, `runs.report_json`, the retry context's `report` and the orchestrator's `get_run` still
  read it if a run folder has one, but nothing in PartyFact writes it now. Either have
  `codaf_wrapper.py` write it (outside #205: the Omni spike was working against that file) or
  retire the readers.
