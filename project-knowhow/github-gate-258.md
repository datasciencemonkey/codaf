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
- `NeedsYou.reason` gained **`connect_github`** (an additive enum member: the regenerated
  `shared/openapi.json` passes `scripts/check_contract_compat.py`, per `floorplan-contract-198.md`
  "Additive regeneration"). It is set on the latest attempt of a **queued** run while
  `app.state.github_vault` is missing or holds no token: the same condition the worker holds on,
  and `/api/connections` agrees (`github.state != "connected"`, `ready_for_runs: false`).
- It is computed per request, like `sign_in`, so it clears the moment GitHub connects, before the
  worker's next tick. The per-request reads travel as `floorplan._Missing(sign_in, github)`.
- Effects of a non-null `needs_you`: the run counts in its repo's `needs_you` total (the repo
  chip's waiting dot), and `RunView`'s docstring puts it in **Needs you**.
- The frontend (as of this PR) puts such a run in Working with its normal "Queued · Nth in line"
  caption: `floorModel.waiting` counts only approvals and `stopped` runs, and the Next line
  already says "Connect GitHub so runs can open pull requests." (with Connect) whenever
  `ConnectionsView.github.state` is `disconnected` and nothing else waits. A caption such as
  "Queued · connect GitHub" is an fe- follow-up; an unknown reason is harmless to the current
  build (it compares to `"sign_in"`/`"stopped"` only).
- `not_set_up` (no GitHub client id) also holds runs and also says `connect_github`. Nothing can
  publish on such an install; holding is still cheaper than a wasted Sandbox.

## Tests
- `tests/test_worker_publish_145.py::test_a_run_waits_queued_until_github_is_connected`
  (replaces the worker-level "not connected at publish" test: that reason is unit-tested in
  `tests/test_run_publisher_145.py`, and the worker can no longer reach it from a queued run).
- `tests/test_floorplan_views_198.py::test_a_queued_run_waits_on_github_until_it_is_connected`.
- `tests/test_github_sync_resilience.py::test_connecting_github_wakes_the_worker`.
