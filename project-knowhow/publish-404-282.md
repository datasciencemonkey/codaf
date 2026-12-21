# The first live publish 404 and the late Omni session (#282)

Run `run_da222c88067c`, the 3rd attempt of "add a farewell(name) function next to greet, with a
test." on the public `datasciencemonkey/partyfact-live-test` (dev app, 2026-12-21). The agent's
work was good: commit `c89e8ab` on `codaf/900000001-run_da222c88067c` over `91be183`, with
pytest passing 2 tests. Publishing then stopped with "GitHub rejected the publish (HTTP 404): Not
Found" while GitHub was connected.

## Root cause: the factory stored the repo as a URL
- The only factory, `test-factory`, holds `config.repo =
  "https://github.com/datasciencemonkey/partyfact-live-test"`. This was the #267 side finding.
- Everything before publishing accepts a URL. `public_clone_url` takes `owner/name` or an
  `https://github.com/...` URL, so the Sandbox clone, the base pin and the origin mirror all
  worked.
- The publisher passed the repo straight into the REST paths. Its first call was `GET
  /repos/https://github.com/datasciencemonkey/partyfact-live-test/git/commits/91be183…`.
- **Reproduced** (an authenticated GET, read-only): that path answers `404 {"message": "Not
  Found"}`, the exact reason the run recorded. `/repos/datasciencemonkey/partyfact-live-test/...`
  answers 200.
- `git ls-remote` shows no `codaf/900000001-run_da222c88067c` ref, so the push failed before it
  wrote the ref.
- **Not the scopes.** The device flow asks for `repo read:org`
  (`github/vault.py:DEFAULT_DEVICE_SCOPES`), and a GET on a public repo needs no scope.
- **Not the base branch.** It is `main`, which exists.
- **The app logs had rotated.** At 16:07 the `/logz/stream` buffer held only the BUILD lines of
  the 16:03:14 deploy. Read it within a minute or two, or rely on Lakebase as below.

## The fix
- **`github.public_repo.owner_name(repo)`.** It returns `repo_slug(repo)` (the clone rules,
  address-bar forms included), or the input unchanged when the clone rules refuse it, so the
  launch still names it as unsupported.
- **On write and on the worker's read.** `FactoryConfig` has a `repo` field validator. It covers
  `POST /api/factories`, `dispatch_run`'s `insert_factory` (it already passed the slug) and
  `FactoryConfig.model_validate(factory["config"])` in the worker. A validator does not change
  the JSON schema, so `shared/` does not move.
- **On read in the publish path.** `GitHubPublisher.publish_run` calls `owner_name` first, so
  even an unmigrated row reaches `/repos/<owner>/<name>/`.
- **Backfill.** Migration **185** (`factory_repo_owner_name`, in build-plan issue 8's block,
  which holds `dispatch_run`) rewrites `https://github.com/<owner>/<name>` rows with the same
  answer as `owner_name`. It handles the scheme or no scheme, a `.git` suffix, a trailing slash
  and a `/tree/...` path. It is idempotent and leaves everything else alone.
  - The test runs it twice over nine shapes and compares the result with `owner_name`.
  - Postgres ARE gives the whole pattern the greediness of its first quantifier. So the SQL
    avoids non-greedy `+?` and strips `.git` in a second `regexp_replace`.
- **Plain reasons that name the repo.**
  - A 404: "GitHub could not find <repo> for the account you connected (HTTP 404)…". GitHub hides
    a repo the token cannot use behind a 404, so the reason asks the owner to check the name and
    the account's push access.
  - Any other status: "GitHub refused to open the pull request on <repo> (HTTP n: message).
    Check that the GitHub account you connected can push to <repo> and that its branch <base>
    exists…".

## Omni session timeline (Lakebase rows, Omnigent `GET /v1/sessions/<id>`, deployments)
| UTC | What |
|---|---|
| 15:56:54 | Deployment `01f1fd57…` starts (it served the run; its snapshot has #276's `_open_omni_session`). It succeeded at 16:01:27, as leader epoch 45 |
| 16:02:04.95 | The owner retries, `run_da222c88067c` is queued (`run_retried`), and the worker wakes |
| 16:02:06.19 | The Sandbox is created and the attempt recorded `created` with no Omni host, so `RunView.omni_session` is **null** |
| 16:02:32.72 | Prepared (`ug upgrade` and the hardening) |
| 16:02:35.98 | Launched, with Omni host `a2091444…` assigned in memory |
| 16:02:43 | The app opens session `2191518998670907` (its Omnigent `created_at`) |
| ≈16:03:06 | The next 60 s tick records the host and the session at once, so the session reads **live** (inferred: dispatch tick plus 60 s, with nothing else waking the worker) |
| 16:03:14 | Deployment `01f1fd58…` (8ebaac2) starts. The old process serves for about 2.5 min more |
| 16:03:33.21 | `result_ready`. The finished task wakes the worker, so the session reads **ended** ("Session ended 11:03") |
| 16:03:35.85 | Publishing fails, and the run becomes `needs_human` (the 404 above) |

So the real session lived about 50 s (16:02:43 to 16:03:33). The database showed it `live` for
only about 27 s. Before that the attempt had no host at all, so the Floor showed no session
rather than `starting`. The Floor polls `/api/floor` every 15 s, so the owner had at most two
reads that showed it live. The link was present while it was live: `/api/floor/runs/<id>` still
serves `https://<ws>/omnigent/c/2191518998670907?o=7474645105283837`.

**The fix (`execution/sandbox.py`, `worker/loop.py`).**
- `SandboxTarget.set_on_change(callback)` is called on every `_mark` (prepared, launched with
  its host, ended) and as soon as the app's session id is known.
- The worker hands it `self.wake`, the same way it hands over `set_resume`. The tick that wake
  starts reconciles and upserts the attempt within about a second. An Omni run wakes the
  worker 4 times (prepared, launched, session open, result ready), and the finished task already
  woke it once.
- `test_sandbox_omni_217.py::test_the_worker_records_the_attempts_omni_session_as_soon_as_it_opens`
  replaces the old 50-tick loop. It spies on `wake` and asserts that one wake carried the session
  id. Asserting `wake_event.is_set()` is not enough: in the fake rig the whole start task runs
  inside the dispatch tick's own DB awaits, so the launch's wake alone passed, and a mutant without
  the session wake survived (the un-anchored review caught it).

## Accepted edges (un-anchored review, non-blocking)
- Migration 185 leaves rarer legacy shapes as written: `acme/x.git`, padded slugs, an uppercase
  scheme or host, and tabs.
  - The worker still reads them through `FactoryConfig`, so they clone, pin and publish as
    `owner/name`.
  - Three readers take `config ->> 'repo'` raw, so for those rows they keep the old behaviour:
    the views, `track_pull_requests` (its `_REPO_SLUG` check lets `acme/x.git` through to
    `/repos/acme/x.git/pulls/N`) and the issue sync.
  - Every write since #282 is `owner/name`. The only live factory was the plain URL, which the
    migration covers.
- `SandboxDispatcher` reads `factory["config"]["repo"]` raw (`worker/loop.py` passes the stored
  row). An address-bar URL that the migration missed still fails `create()` with
  `unsupported_repo`, as it did before.

## Reading the live state (read-only)
- **Lakebase.** Follow `restart-recovery-267.md`: the owner's credential with `conn.read_only =
  True`. The `codaf.events` table for a run holds only `run_retried` and `run_results`. The
  timing is in `codaf.sandbox_attempts` (`created_at` … `deleted_at`) and `codaf.runs`
  (`started_at`, `ended_at`).
- **Omnigent.** `GET /api/2.0/omnigent/v1/sessions/<id>` needs the owner's bearer,
  `X-Databricks-Org-Id: <?o= id>` and `X-Databricks-Omnigent-Slice-Key: <omni_host_id>`. It
  returns `created_at`/`updated_at` (epoch seconds), `status` and `runner_online`.
- **Which code ran.** Use `w.apps.list_deployments(...)[i].deployment_artifacts.source_code_path`
  (`/Workspace/Users/<app sp>/src/<deployment id>`). `w.workspace.export` of a file there tells
  which commit's code a deployment served.
- **A GitHub check that prints no token.** `gh auth token | sed 's/^/Authorization: Bearer /' |
  curl -s -H @- <url>` keeps the token out of argv and off disk. Anonymous API calls from the
  Arca hit the 60/h rate limit.
- **After a deploy GitHub reads `disconnected`.** The token lives only in memory (#258), so the
  owner reconnects before retrying.
