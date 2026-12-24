# PartyFact v1 Publisher Slot and Run Results View (#145)

The last piece of the v1 loop: a finished Sandbox run is published and its results are shown.
Code: `backend/codaf/publisher/run_publisher.py` (slot provider), `publisher/github_publisher.py`
(outcomes), `execution/run_results.py` (run-folder parsing), `worker/loop.py` (pin, publish,
record), `api/runs.py` (`results`), `frontend/src/runs/RunResults.tsx`.

## The `publisher` slot
- Fifth #137 slot, built **last** (`broker → sandbox_client → prepare_worker → target_resolver →
  publisher`). `ComponentContext.github_vault` carries the boot `GitHubTokenVault`; `runtime.py`
  only adds it to the context and passes `publisher=` to `FactoryWorker`.
- Contract check: None, or an object with a callable `publish_run`. Default factory: None (an
  unconfigured registry still records "GitHubPublisher not configured").
- Provider `codaf.publisher.run_publisher` registers `build_run_publisher` unless a test already
  overrode the slot (same rule as #139/#140).

## Publishing (`RunPublisher`)
- Order: origin mirror → `BundleChecker` → GitHub connected? → Git Data API push + PR.
  `BundleChecker` runs **before** any GitHub call, so a policy rejection or "no changes" never
  touches GitHub, and a signed-out vault still gets the bundle checked.
- Outcomes: `in_review`; `no_changes` (`BundleChecker` reason is exactly "Bundle contains zero
  commits above base_sha"); `needs_human` with one token-free reason. GitHub errors map to
  reasons (`GitHubAuthError` → "GitHub is not connected … Connect GitHub in Settings, then retry
  the run", rate limit, `GitHub rejected the publish (HTTP n): <safe message>`, transport).
- **`BundleChecker` needs a local bare repo holding `base_sha`.** v1 is public repos only, so
  `OriginRepoCache` keeps one credential-free bare mirror per clone URL under
  a private root (below): `-c protocol.allow=never -c protocol.https.allow=always`,
  `credential.helper=`, `core.hooksPath=/dev/null`, `core.alternateRefsCommand=`,
  `core.fsmonitor=false`, fsck on, `GIT_CONFIG_GLOBAL=/dev/null`, temp `HOME`,
  `GIT_TERMINAL_PROMPT=0`, stdin `/dev/null`.
- **Mirror root:** default is a fresh `mkdtemp(prefix="codaf_origins_")` per process (0700). A
  predictable shared `/tmp/codaf_origins` could be pre-planted by anything with the app's uid
  with a repo whose own config runs commands during `fetch`. A given root must be a non-symlink
  directory owned by us with no group/other bits, else the publish fails closed. It clones once, then fetches only when the
  base commit is missing, then fetches the commit id itself (GitHub serves reachable ids). Tests
  use `url_for=lambda repo: <local bare path>` plus `allow_file_protocol=True`.

## Pitfall: approved runs are queued at `base_sha = 'HEAD'`
- `worker/launch.py` inserts `'HEAD'`. The Sandbox clone accepted it, but the bundle prerequisite
  is the real commit, so `BundleChecker`'s strict `prereqs == {base_sha}` check and
  `GET /git/commits/HEAD` could never pass: every real v1 run would have ended `needs_human`.
- Fix: at dispatch, after the Gate and before the `queued → dispatched` CAS, the worker calls
  `publisher.resolve_base_sha(repo, default_branch)` (`git ls-remote`, 30 s cap) for any
  non-40-hex base, **with no DB connection held**, and writes the pinned sha into
  `codaf.runs.base_sha` in the CAS. Worker, bundle, `BundleChecker` and the Git Data API then
  share one base. An explicit sha is never re-pinned.
- Pin errors carry `transient`: `OriginUnreachableError` (git failed or timed out) keeps the run
  `queued` with "Waiting to pin the base commit of … (retrying)" (the CAS clears that note);
  an unsupported repo or a missing/invalid branch fails the launch ("Launch failed: could not pin
  the base commit of …") before any Sandbox exists.

## Run results
- The worker writes one `codaf.events` row per reconciled run (lease-checked, epoch-fenced
  `INSERT … SELECT … FROM codaf.leader`, parsing off the event loop via `asyncio.to_thread`): `source='run_folder'`,
  `type='run_results'` (no migration; `run_folder` was already an allowed source). Data comes
  from `summarize_run_folder`: result.json `status/summary/exit_code/timed_out/failure_reason`,
  pf-guard denials, pf-judge flags, totals, `convenience_only: true`.
- Hook decisions are **not** in `events.jsonl` (#140 keeps them in `hook_events.jsonl`, because
  the wrapper streams agent stdout into `events.jsonl`). The dispatcher now also downloads
  `hook_events.jsonl` and `approval_requests.jsonl` (optional, 2 MiB cap). Denials come from
  `approval_requests.jsonl` (has the guard's fixed reason), else from `deny` records; flags are
  pf-judge records with `outcome` `injection_flagged` / `injection_blocked`, or `blocked: true`
  (a fail-closed judge failure). Each flag keeps `blocked`; `judge_blocked_total` counts the
  blocks past the list cap. The judge's `detail` text is never copied. `events.jsonl` is
  scanned for the same record shapes too.
- All of it is agent-writable: type-checked, strings capped, lists ≤ 20 (totals count all),
  `O_NOFOLLOW` reads, and `/api/runs` re-validates the stored event again.
- The wrapper now writes `result.json.summary` (≤ 2000 chars): the last Claude stream-json
  `{"type":"result","result":…}` or Codex `item.completed` `agent_message` from the last 256 KiB.
- `no_commits` (wrapper) and `no_changes` (publisher) end the run `needs_human` with
  "No changes: …". Not `done`: the Gate counts `done` runs as satisfied dependencies.

## `/api/runs` `results` and the view
- Every run (list and single) carries `results`: `outcome` (`pr_opened`, `no_changes`,
  `hardening_failed`, `failed`, `needs_human`, `in_progress`, `sign_in_required`, …), `summary`,
  `reason` (runs.summary for failed / needs_human), lists, totals, `sign_in_required`.
- The outcome and `reason` come from `runs.summary` **only** (worker-written). The list's
  display `summary` falls back to the agent's `report_json.summary`, which must never pick the
  badge (it could write "No changes:" or "hardening_failed").
- **Signed out mid-run:** `sign_in_required` is true for a `dispatched`/`running` Sandbox run
  while the secure-code provider reports unavailable. The dispatcher polls the run folder with
  that credential, so the run cannot finish until sign-in (#139 gap). One `is_available()` call
  per request.
- `RunResults` is presentational (no fetch), mounted by `RunsPanel` inside each card, so App.tsx
  and the route switch are untouched. When a run has valid `results`, the view owns the reason
  and the PR link (the legacy "Why it failed" block and PR button hide). Runs without results
  (old data, tests stubbing `json({})`) keep the legacy card. Its sign-in button clicks the
  header's `[data-testid="secure-code-sign-in"]` trigger, so the flow stays in one component.
- Sheet: `runResults.styles.css` (the `*.styles.css` rule from #138).
- **Judge flags have two kinds** (owner decision 2026-12-19): each item has a pill, "Blocked"
  (error tone) or "Flagged, not blocked" (warning tone), plus a line on what happened to the
  output. The header counts both kinds ("1 blocked · 1 flagged, not blocked") from
  `judge_blocked_total`, which `/api/runs` and `parseRunResults` bound by the listed flags.
  Events from before the field take the upper bound: every judge flag was a block back then.
  A record with `outcome: injection_blocked` counts as blocked whatever its `blocked` says, so a
  forged record cannot present a block as a flag. Scores are shown truncated, never rounded up.

## DAB: `CODAF_APP_SOURCE_PATH`
- Variable `app_source_path` (default `${workspace.file_path}`, the bundle file path the app is
  deployed from), wired once in the base app env. The audit (`WIRED_FROM_VARIABLE`) requires the
  default, the single env line bound to `${var.app_source_path}`, and no target override.
- Older CLIs render `workspace.file_path` without `/Workspace`; `validate_protected_path` now
  reads `/Users/…`, `/Shared/…`, `/Repos/…` as `/Workspace/…`.
- `app.yaml` is **not** wired: no DAB variable reaches a Marketplace listing and its install path
  is unknown at build time. A Marketplace install outside `.bundle` still needs the env set.

## Codex argv
- `agent_argv()` passes `-s danger-full-access`. The wrapper's insertion stopgap is removed: the
  wrapper is uploaded from the same build as `agent_argv`, so there is no version skew.

## Real-Chrome CUJ (`tests/test_e2e_v1_loop_cuj_145.py`)
- Full v1 loop on the real runtime: sign in (from the run card's button) → Plan Coding chat
  (mock gateway) → Approve & Launch → worker pins the base, runs the fake Sandbox, publishes via
  the real `BundleChecker` + mocked Git Data API → "Pull request opened" with the PR link.
- Use **Plan Coding** for the chat step: Ask Genie calls the Genie MCP, which the loopback IdP
  does not serve (404 → "Turn Failed").
- `WorkerAttempt` requires an https `workspace_host`; give the test dispatcher a fixed https
  host (the loopback IdP is http).
- Playwright's sync API runs an event loop in the test thread: use a **sync** `psycopg.connect`
  for in-test DB reads, not `asyncio.run`.
- Seed history runs in a **second factory**: the Gate's path-overlap and concurrency checks count
  active runs of the same factory.
- Scroll to the top before a `full_page` screenshot, or sticky chrome is drawn mid-document.
- Run: `CODAF_CUJ_SCREENSHOT_DIR=.factory/code-a-f/cuj-screenshots/145 uv run --no-sync pytest
  tests/test_e2e_v1_loop_cuj_145.py` (after `npm run build`).

## Not done (follow-ups)
- `codaf.events` has no index; the `run_results` LATERAL adds a per-run scan on each
  `/api/runs` poll. Add `(run_id, type, event_id DESC)` in a migration block.
- A disconnected GitHub vault (in memory, gone after a restart) is only discovered at publish,
  after the agent ran. Check it at dispatch, or allow re-publishing the stored bundle.
- Private repos (§8) need the origin mirror to fetch with the vault token in-process (dulwich).
- Fixed in #359: `ssh_command` used `sandbox_name` (`pf-run-<run_id>`), but `databricks sandbox
  ssh` takes the `sandbox_id` (#139 made them differ). See `open-terminal-348.md`.
- The pf-judge bands changed after this PR (owner decision 2026-12-19: block `>= 0.9`, flag
  0.8–0.9). See `v1-worker-hardening-140.md`.
