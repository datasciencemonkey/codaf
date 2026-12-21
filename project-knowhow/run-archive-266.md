# Archive, restore and delete finished runs (#266, backend)

Code: `backend/codaf/api/run_archive.py` (the three writes), `api/floorplan.py` (the Floor leaves
archived runs out; `GET /api/floor/archive`), migration 174, `FactoryWorker.busy_run_ids`.

## API (all additive; `check_contract_compat.py` passes)
- `POST /api/runs/{id}/archive` → `RunArchiveReply {run_ids, archived_at}`. 409 `Cancel the run
  first.` for the run itself, `Attempt N of this run is still going. Cancel it first.` for another
  attempt of its chain. A repeat keeps the first `archived_at`.
- `POST /api/runs/{id}/restore` → `RunArchiveReply` with `archived_at: null`. A chain already on
  the Floor answers the same and changes nothing.
- `DELETE /api/runs/{id}` → `RunDeleteReply {run_ids, deleted_at}`. 409 `Archive the run first.`;
  for a relaunched attempt `Attempt N of this run isn't archived. Archive it first.` or, still
  going, `… is still going. Cancel it first.`; `This run's Sandbox isn't deleted yet. The worker
  deletes it while you're signed in with a code: try again in a few minutes.`;
  `The worker is still finishing this run. Try again in a minute.`; on a standby instance
  `The app is restarting. Try again in a minute.` A repeat answers the same reply from the audit
  rows; a run that never existed is 404.
- All three: 404 `Run not found` unless every run of the chain has `launched_by` = the owner (a
  chain moves whole or not at all; `can_archive` says the same). Owner + JWKS + Origin + CSRF come
  from `TrustBoundaryMiddleware`, proved for every route by the route audit.
- `GET /api/floor/archive?cursor=` → `ArchivedRunsView {runs, total, cursor}`: newest bay first,
  50 a page, `cursor` = the last bay's `seq` (like `shipped_cursor`).
- `RunView` gains `archived_at`, `can_archive`, `chain_run_ids`; `RunsView` gains
  `archived_total`. All typed nullable (a new required key must be, #204) but always filled. An
  archived run has `needs_you: null` and `can_retry: false`; `POST .../retry` on one is 409
  `Restore the run first.`
- Finished = archivable: `in_review`, `done` (shipped), `needs_human`, `closed_unmerged`
  (stopped), `cancelled`, `failed`. Every other state is one the cancel route accepts, so the 409
  always names the fix.

## The chain decision
The chain is **every run of the run's ticket** (`factory_id`, `issue_number`), oldest attempt
first, and all three routes act on all of it. Why the ticket and not the `parent_run_id` links:
attempt numbers are per ticket (`uq_codaf_runs_ticket_attempt`), retry and approve-and-resume add
attempt + 1 with a parent, and `launch_ticket` relaunches a ticket as `MAX(attempt) + 1` with no
parent. The Floor already reads that sequence (`latest`: only the newest attempt needs you or
retries). Archiving only the newest attempt would strand the older one on the Floor as a Stopped
bay that cannot be retried; deleting only a parent would leave a child whose
`consumed_by_run_id` approvals and `parent_run_id` point at nothing. Cost: an old shipped attempt
cannot be archived while a relaunch of the same ticket is still going (409 names the attempt).
A relaunch after archiving lands on the Floor alone; archiving it later archives the rest (the
update sets only rows `WHERE archived_at IS NULL`, so older ones keep theirs), and restore brings
the whole chain back. Retry's `INSERT … SELECT … FOR UPDATE` waits for an archive holding the
chain lock and then re-checks `archived_at IS NULL`, so a retry racing an archive gets 409
`Restore the run first.` instead of a queued child under an archived parent (the test holds the
lock on a second connection).

## Delete
- One transaction: lock the chain (`SELECT … JOIN codaf.runs me … FOR UPDATE OF r`), check, write
  the audit rows, then delete dependents first: `judge_flag_dismissals` (FK to `events`),
  `run_approval_requests`, `messages`, `llm_calls`, `sandbox_attempts`, `events`, strip the ids
  from `intake.run_ids` (so `TurnView.run_ids` never names a gone run), then `runs`.
- It never makes a network call: the test patches `httpx.AsyncHTTPTransport.handle_async_request`
  to fail (the test client's `ASGITransport` is another class, so it still works). The PR stays on
  GitHub; the workspace run folder and the Omni transcript stay; the local run folder ages out with
  `prune_old_run_folders`; the ticket row, idempotency keys and the main agent's conversation stay.
- **Audit**: one `codaf.run_deletions` row per run (`run_id`, `deleted_by`, `deleted_at`, plus the
  run's own `team_id`, `launched_by`, `factory_id`, `issue_number`, `attempt`, `state`,
  `usd_spent`, `started_at`) and `emit_security_audit("run_deleted", actor=owner, details={run_ids,
  factory_id})`. The `codaf.audit` logger also carries every `http_request` line: filter on
  `audit_event` in a test.
- **What keeps counting after a delete** (all read `run_deletions`):
  - bay numbers: `_SEQS` numbers `runs UNION ALL run_deletions`, so no bay is renumbered;
  - Gate #5's daily spend: `_todays_run_spend` (a delete never lifts the cap);
  - dependencies: `_done_tickets` (a deleted done run still satisfies its dependents).
- **No writer may remain.** Archived runs are finished, but the worker can still write to them:
  - a Sandbox not yet deleted: the reaper deletes only Sandboxes recorded in `sandbox_attempts`,
    so that row must outlive the Sandbox (409 until `deleted_at` is set; the reaper needs the
    secure-code sign-in);
  - `FactoryWorker.busy_run_ids()`: the run being dispatched (between the `queued → dispatched`
    CAS and `_active`, so a cancel mid-dispatch is covered; an exception mid-dispatch leaves it
    set until the next pass, a stray 409 for seconds), every `_active` execution, a run
    `cancel_active_run` is still tearing down (`_cancelling`, until its `_record_attempt`), and
    every unfinished evidence-pack task (named `EVIDENCE_TASK_PREFIX + run_id`; the in-review
    transition and `create_task` have no `await` between them, so an archivable run's pack is
    always already listed). The worker deletes the Sandbox right after it starts the pack, so
    while a pack builds only this set protects the run;
  - only the leader's set means anything: on a standby instance (`is_leader` false, another holds
    the advisory lock, as while a deploy overlaps) delete refuses every run. With no worker
    attached (tests, tools) nothing is writing;
  - the PR check (`track_pull_requests`) writes `in_review`/`done` runs at any time: its update
    and its merged/closed event are now one transaction, and the event is written only when the
    `UPDATE … RETURNING` found the row. A delete either waits for that row lock (and then deletes
    the event too: each statement takes a new snapshot under READ COMMITTED) or wins (the update
    finds nothing).

## Left alone on purpose
- `/api/approvals` is unchanged: a flagged-content card of an archived run still waits until it
  is dismissed (archiving is not reviewing the flag). Decided receipts of deleted runs drop out
  with their rows. `/api/attention` (browser notifications) does leave archived runs out.
- The flag dismiss route takes no run lock. A dismiss racing a delete cannot leave a row: its
  `judge_flag_dismissals` insert checks the FK to the event the delete is removing, waits on it,
  and fails, rolling back its `judge_flags_dismissed` event (a 500 on that race, not an orphan).
- A broader guard would make every worker insert of a run's rows `JOIN codaf.runs … FOR KEY SHARE`
  so it waits for a delete in progress from any process. Not done: the leader check plus the
  busy set cover today's single worker.
- The legacy `/api/runs` list and Path A still list archived runs (the Floor is the only UI).
- Migration 174 sits in build-plan issue 7's block (171–179), beside cancel and retry.

## For the fe- half
`can_archive` drives the bay's Archive action; `chain_run_ids` groups a chain on the Archive page
(a page can split one: its ids are all there); `archived_total` is the "Archive · N" count. There
is no `can_delete`: the 409s above are rare, plain, and say when to try again.
