# No Sandbox until GitHub is connected (#258)

The owner's first live run (#250, `judge-and-toolchain-250.md` §3) was dispatched while GitHub
was disconnected: the app had been redeployed eleven minutes before, and the GitHub token lives
only in process memory (AGENTS.md §2 rule 1), so **every restart disconnects GitHub**. The
Sandbox did all the work, then publishing stopped with `needs_human` ("GitHub is not
connected…"). Every run ends in a pull request, so that compute was always wasted.

## What the worker does
- `FactoryWorker.dispatch_queued_runs` returns right after `_fail_queued_in_app_runs` while
  `publisher.github_connected()` is false (the vault holds no token). Nothing else runs for the
  queued rows: no Gate, no base pin (a network call), no CAS to `dispatched`, no Sandbox. The
  runs stay `queued` with their `summary` untouched (no per-tick write, `last_event_at` does not
  move).
- **A pre-dispatch hold, not a 7th Gate check.** The Gate is the spec's 6 checks and is about
  the ticket; this is about the install. It holds every queued run (retries and resumed
  attempts too), and none of them could publish anyway.
- **No publisher, no hold** (`getattr(..., "github_connected", None)`): tests and rigs that run
  the worker without the `publisher` slot dispatch as before. The runtime always builds it.
- `GitHubPublisher._github_connected` became the public `github_connected()`; publishing still
  checks it (GitHub can be disconnected while a run is working: a logout).
- **Connecting wakes the worker.** `POST /api/github/auth/poll` calls `wake_worker` when the
  vault answers `status: authenticated`, so a held run dispatches at once instead of on the next
  60 s tick.

## What the Floor shows
- `NeedsYou.reason` gained **`connect_github`**. This is an additive enum member: the regenerated
  `shared/openapi.json` passes `scripts/check_contract_compat.py` (`floorplan-contract-198.md`,
  "Additive regeneration").
- It is set on the latest attempt of a **queued** run while `app.state.github_vault` is missing
  or holds no token. `/api/connections` agrees (`github.state != "connected"`,
  `ready_for_runs: false`).
  - In the runtime, the publisher holds that same vault (`runtime.py` sets both), so the Floor
    and the worker agree.
  - In a rig with no publisher, or a publisher without `github_connected`, the worker dispatches
    while the Floor still says `connect_github`.
- It is computed per request, like `sign_in`, so it clears the moment GitHub connects, before the
  worker's next tick. The per-request reads travel as `floorplan._Missing(sign_in, github)`.
- A non-null `needs_you` moves the run from `working` to `needs_you` in its repo's counts
  (`RepoSummary`), and `RunView`'s docstring puts it in **Needs you**.
- **What the frontend (as of this PR) does with it.**
  - `floorModel` still puts the run in Working: `waiting` counts only approvals and `stopped`
    runs. Its caption stays "Queued · Nth in line".
  - Everything that keys on `needs_you !== null` reacts:
    - the Cell's dashed waiting line and "Waiting for you." (`runToCellModel.ts`);
    - "What it needs" in `RunDetail`;
    - the live announcement "Run NN is waiting for you.";
    - the motion's your-turn ring;
    - the repo bar's waiting dot and its "needs you" label.
  - So the repo lane header can read "needs you 1 · working 2" while the bay sits under Working
    and Needs you has no card for it.
  - The Next line already says "Connect GitHub so runs can open pull requests." (with Connect)
    whenever `ConnectionsView.github.state` is `disconnected` and nothing else waits.
- **`not_set_up` holds runs too, with the same `connect_github` reason.** This is the DAB
  default, `github_client_id: unconfigured`.
  - Nothing can publish on such an install, so a Sandbox there was always wasted.
  - But the owner cannot connect: `/api/github/auth/start` answers 503.
  - Today's Next line has no `not_set_up` rule and counts queued runs as working, so it says "1
    run working. Nothing needed from you."
  - The `databricks.yml` description now says runs need the client id.
- **fe- follow-ups** (frontend lane):
  1. a Next-line rule for `github === "not_set_up"` while `queued > 0` ("GitHub isn't set up on
     this app, so runs can't start");
  2. a queued caption for `needs_you.reason === "connect_github"` ("Queued · connect GitHub");
  3. count `connect_github` runs the same way in the repo lane header and in the sections.

## Tests
- `tests/test_worker_publish_145.py::test_a_run_waits_queued_until_github_is_connected`
  (replaces the worker-level "not connected at publish" test: that reason is unit-tested in
  `tests/test_run_publisher_145.py`, and the worker can no longer reach it from a queued run).
- `tests/test_floorplan_views_198.py::test_a_queued_run_waits_on_github_until_it_is_connected`.
- `tests/test_github_sync_resilience.py::test_connecting_github_wakes_the_worker`.
