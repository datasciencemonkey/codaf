# A restart leaves in-flight runs with no poller (#267)

The owner's screenshots right after the S9 deploy (`29ca4f8`, 2026-12-21) showed three problems.
This note gives the evidence for each, and the backend fix for the first.

## 1. Run 02 read Working with its Sandbox deleted and no Omni session
**Timeline** (UTC; owner-local is UTC-5). The sources are `w.apps.list_deployments`, the owner's
read-only Lakebase SELECTs (below) and `/api/floor`:

| When | What |
|---|---|
| 14:27:51 | deployment `01f1fd4a…` created; the old process (leader epoch 43) keeps serving |
| 14:30:17.888 | the owner retries run 01 → `run_f4ae5f575a32` queued (attempt 2, `parent_run_id` run 01) |
| 14:30:19.085 | the old worker dispatches it (`fencing_epoch` 43) and creates `pf-run-run_f4ae5f575a32`; run `running`; omni `ug upgrade` starts |
| 14:30:22.043 | the old process stops: `FactoryWorker.stop()` cancels the task, deletes the Sandbox and records the attempt with `state` still `created`, `failure_reason` NULL and `ended_at` = `deleted_at` = 14:30:22.043 (the `cleanup()` signature) |
| 14:32:13 | deployment succeeded; the new process takes the lease (`codaf.leader` epoch 44, `renewed_at` 14:32:13) |

- **Why it stayed Working.** `stop()` never moves the run. The new leader's `_active` is empty
  and `reconcile_active_runs` walks only `_active`, while the reaper spares `running` runs. Only
  `detect_stalls` would have ended it, after `DEFAULT_STALL_WINDOW_SECONDS` = 3600.
- **Why there was no Omni session.** `omni_host_id` is assigned in `SandboxTarget._launch`, after
  `ug upgrade` and `prepare_worker`, and the attempt never got past `created`. It was not a headless
  fallback, nor the retry skipping omni (the retry route only inserts a queued run, which dispatches
  like any other). The view did not join the parent's attempt either: the newest-attempt `LATERAL`
  is keyed on `sa.run_id = r.run_id`, and the row is run 02's own.
- **Trigger.** Retrying (or approving) while a deploy is rolling out. The old process still
  serves requests for about 2.5 minutes after `deploy` starts, and then it stops.
- **The fix (`worker/loop.py`).** `start_leader` calls `_fail_interrupted_runs`, which runs one
  `fenced_tx` (the leader row is held `FOR SHARE`, so both writes are fenced):
  - Every `dispatched`, `running` or `publishing` run becomes `failed` (fenced on the new epoch),
    with `INTERRUPTED_SUMMARY`, which is retryable.
  - Each of their open attempts (`created`, `prepared` or `launched`) becomes `lost`, with
    `failure_reason` `app_restarted`.

  Why no other check is needed: a new leader has nothing in memory, and only an in-memory
  execution polls, reconciles or publishes, so any such run is an orphan. A crash's live Sandbox is
  collected by the first tick's reaper once the run is terminal.
  - **Retried until it succeeds.** If the recovery raises, `tick()` runs it again first and
    raises too, so nothing dispatches next to an orphan. A dispatched run would look orphaned to a
    later retry, and an orphan holds its ticket's active slot. The stall detector is no fallback:
    it only ends `running` runs, never `dispatched` or `publishing` ones.
  - The old in-app recovery (deleted in #205) did the same thing for `in_app` runs only.
- **Accepted edge.** A run killed mid-publish might already have pushed its branch or opened its PR,
  and it is failed anyway, without a `pr_number`, so `track_pull_requests` never sees that PR. The
  summary says to check GitHub before trying again, because a retry opens a second PR from
  `codaf/<n>-<new run id>`.
- **The summary names a lost lease too.** The same path runs when the worker loses its lease and
  re-acquires it in the same process.

## 2. Run 01: "Waiting for you" vs "2 runs working"
The backend view was right. Run 01 is `needs_human` but superseded (a newer attempt of the same
`(factory_id, issue_number)` exists), so `needs_you: null`, `can_retry: false`, its section is
stopped and `RepoSummary` reports working 1, needs_you 0. "Session ended 01:44" is correct: session
`2191518998667225` ended at 06:44:49Z.

The two frontend lines disagreed for these reasons:
- **"Waiting for you".** `StateMark` turns `needs_human` into those words whatever `needs_you` says.
- **"2 runs working".** `floorModel.WORKING_STATES` included `needs_human`, so the Next line counted
  run 01 as well as the orphan run 02.

fe-#260 (a98434c) drops `needs_human` from Working and reads "Waiting for you" only from
`needs_you`. After this fix run 02 is `failed`, with `needs_you` `stopped` and `can_retry: true`.

## 3. The chat's "pending proposal" had already been approved
Exactly one `dispatch_run` call exists (`agentbricks.agent_messages`, 06:41:36Z). It wrote intake 1,
`proposal:1`, which the owner approved at 06:42:47Z. It became ticket 900000001 and then run 01.
- Needs you lists only pending approvals, so showing no card is correct.
- `/api/approvals` keeps it as `approved` (receipt "Approved") for `DECIDED_WINDOW` (24 h).
  `GET /api/approvals/proposal:1` returns it at any time.
- The turn carries `approval_ids ["proposal:1"]` and `run_ids ["run_9549ab442a5e"]`.
- The agent's text is the A2UI card frozen at 06:41. Its "Proposed runs in the Attention Queue"
  wording comes from `dispatch_run`'s tool text, which #257 (PR B) renames to Needs you.

## Side finding (fixed in #282)
The dev factory `test-factory` stores `config.repo` as `https://github.com/datasciencemonkey/partyfact-live-test`.
`dispatch_run` reused it because `repo_slug` normalizes the URL. The views pass `config.repo` through
raw, so `RunView.repo` and `RepoSummary.repo` show the URL, and `repo_url` is null
(`_trusted_repo_base` accepts only `owner/name`). The publisher also built
`/repos/https://github.com/...` from it, which was the 404 of the first live publish. See
`publish-404-282.md`: `FactoryConfig` now stores `owner/name` and migration 185 backfills it.

## Reading the live dev app as the owner (read-only)
- **Lakebase.** The owner's own credential can SELECT `codaf.*` and `agentbricks.*`:
  - `w.postgres.list_endpoints(parent="projects/codaf-db/branches/production")`;
  - `w.postgres.generate_database_credential(endpoint=ep.name)`;
  - then `psycopg.connect(host=ep.status.hosts.host, dbname="databricks_postgres",
    user=<owner email>, password=cred.token, sslmode="verify-full",
    sslrootcert=certifi.where())` and `conn.read_only = True`.

  Never print the credential.
- **`/logz/stream`.** Nothing arrives until the client sends one frame (an empty string). After
  that it replays its buffer of about 300 lines, roughly 10 minutes on a quiet app, so read it soon
  after the event. This note's 14:30 lines had already rotated out by 14:50.
