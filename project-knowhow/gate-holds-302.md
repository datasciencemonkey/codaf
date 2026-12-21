# Why a queued run waits: `RunView.held_reason` (#302)

On 2026-12-21 the owner's run 06 (`run_83e3b16d4d57`) read "Queued · 1st in line" for minutes,
with "Sandbox not started yet" and "No Omni session". Its only event was `run_launched`
(19:28:35Z). The dev app was at `3843d02`.

## What held it: Gate #6 (auth runway)
These reads were all read-only, as the owner (see "Reading the live state" below).

**Ruled out:**
- **The worker.** It was ticking: `codaf.heartbeat` had epoch 48 at 19:35:37Z, and
  `/logz/stream` showed no errors.
- **GitHub.** `/api/connections` said `github.state: connected` and `ready_for_runs: true`, so the
  #258 hold did not apply.
- **Gate checks 1 to 5.**
  - The ticket was approved, and its hash, paths and dependencies matched.
  - No run was `dispatched`, `running` or `publishing`, so there was no path overlap and no
    concurrency cap.
  - Today's spend was $0 on runs, plus $0.05 (this repo) and $1.49 (the app) of LLM calls,
    against the $25 and $50 caps.

**What held it.** `heartbeat.signin_expires_at` was 23:03:11Z (`auth_state EXPIRING_SOON`), so at
19:28:35 the sign-in had 3 h 34 min left. That is less than `wall_clock_limit_minutes: 240`. So
from 19:03:11Z (24 h after the last sign-in, minus 4 h) the Gate held every queued run.

**The backend already said so.** `GET /api/floor/runs/run_83e3b16d4d57` had
`needs_you.reason: "sign_in"`, and `RepoSummary` said needs_you 1, working 0.

**The deployed frontend didn't show it.**
- It predated #297, which adds the queued sign-in caption, so the bay read "Queued · 1st in
  line".
- Its lane header counts from its own sections, which put queued runs in Working, so it said
  "needs you 0 · working 1".

**The fix for the owner:** sign in again with a code.

**Pitfall.** `codaf.leader.renewed_at` is written only when the lease is acquired
(`db/leader.py`). It is not a liveness signal, and an hour-old value is normal. Use
`codaf.heartbeat.at`, which `tick()` writes on every pass.

## What the backend does now
- **`FactoryWorker.holds()`.** It returns `run_id → GateHold(check, caption)`, the reason the
  last `dispatch_queued_runs` pass left each queued run queued.
  - It records the Gate's `failed_check` with a caption from `gate/holds.py`, and `base_commit`
    when a transient pin error keeps a run queued.
  - It forgets a run once the run passes the Gate, and forgets every run the pass did not reach
    (no longer queued, or past `LIMIT 10`).
  - It clears them all while GitHub is disconnected, because the pass returns before the Gate.
    It also clears them when the lease is lost, and `holds()` is empty on a worker that is not
    the leader.
  - It keeps a `base_commit` hold until the pin succeeds, so the hold stays shown while the pin
    is retried.
  - A caption that raises falls back to the Gate's own `reason`, so the words never stop a
    dispatch pass.
- **In memory, not a column.** That means no migration and no write on every tick. The Floor
  already reads this worker in-process (`busy_run_ids`, #266). Each pass renews it, so a
  restart loses nothing that the first tick does not rebuild.
- **`RunView.held_reason: RunHold | None`** (`{check, caption}`). This is additive: a nullable
  field on a view only the server sends, plus a new schema, and `check_contract_compat` passes.
  `_held_reason` decides it:
  1. Only a queued, latest, unarchived run has one.
  2. The install's holds are read per request, the same way `needs_you` is, so the two agree and
     clear the moment the owner acts:
     - `connect_github`, with a different caption while GitHub is `not_set_up`;
     - `auth_runway`, while signed out or with a short runway;
     - `paused` (`worker.paused`).
  3. Next comes the worker's record.
     - A recorded `auth_runway` is dropped when the request read the sign-in itself, because
       that read is newer than the last tick. It stands when the Floor can't read the sign-in
       (an OBO-only build, or a read that raised).
     - A check the `RunHold` literal doesn't name shows no hold, so a new Gate check can never
       fail `/api/floor`.
  4. Last, with no record from the worker, comes the owner's busy reusable Sandbox
     (`reusable.waiting_for`, the same read as `RunView.waiting_for_sandbox`, #290). The worker
     checks the Sandbox after the Gate, so a Gate hold comes first.
- **`POST /api/auth/secure-code/confirm` and `POST /api/worker/resume` wake the worker**, the
  same way GitHub's poll does (#258). A held run then starts within a second, not on the next
  60 s tick.

## Captions (`gate/holds.py`, `tests/test_run_holds_302.py`)
| check | caption |
|---|---|
| human_approval | "Waiting for your approval." / "Its ticket changed after you approved it. Approve it again so it can start." |
| dependencies | "Waiting for issue #12 to be done first." (plural: "issues #12 and #14") |
| file_overlap | "Waiting for another run on this repo to finish: both may change the same files." Chat tickets claim `**`, so any active run on the repo holds the next. |
| concurrency | "Waiting for a free slot: this repo already has 4 runs working, its limit." (or "the app … 10") |
| spend_cap | "Waiting for tomorrow (UTC): about $5.00 more would pass this repo's daily spend cap of $25.00 ($22.00 spent today)." |
| auth_runway | "Sign in again so this run can start: your Databricks sign-in ends in 3 h 27 min, before this run's 4 h time limit." / signed out: "Sign in to Databricks so this run can start." |
| base_commit | "Waiting to read the newest commit of main on owner/repo. It tries again every minute." |
| reusable_sandbox | "Waiting for Sandbox pf-box-1a2b: another run is using it, or it is still being set up." The worker checks this after the Gate (#290); the Floor also reads `waiting_for_sandbox` per request, for a run the worker has not reached yet. |
| connect_github | "Connect GitHub so this run can start: every run ends in a pull request." / "GitHub isn't set up on this app, so this run can't start." |
| paused | "Runs are paused, so this one waits. Resume runs to start it." |

## Frontend follow-ups (fe lane)
1. Run `npm run api:gen`.
2. In `runsModel.trackOf`, use `run.held_reason.caption` for a queued run whose `held_reason` is
   set, instead of "Queued · Nth in line". Keep the tries suffix.
3. The action follows the check:
   - `auth_runway` starts the secure-code flow;
   - `connect_github` starts GitHub;
   - `paused` resumes runs;
   - every other check has no button.
4. Count a run with `needs_you` set in the lane header's needs-you count, as `RepoSummary` does.
5. Make the fake fill `held_reason`.

## Reading the live state (read-only)
The how-to is in `restart-recovery-267.md` and `publish-404-282.md`. For this question, the
useful reads are:
- `codaf.heartbeat` (`at`, `signin_expires_at`, `auth_state`);
- the run, its ticket (`approved_*` against `body_hash` / `paths` / `depends_on`) and its
  factory's `config`;
- `_todays_run_spend`'s union and `codaf.llm_calls` for Gate #5;
- `GET /api/connections` and `GET /api/floor/runs/<id>` with the SDK profile's
  `w.config.authenticate()` headers, which print no token.
