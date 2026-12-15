---
description: Verified browser delivery loop (shared idempotent run launch, atomic Approve & Launch, Sync GitHub Issues) and informed approvals (trusted issue_url, required step-up labels, honest Touch ID badges)
---

# Delivery Loop & Informed Approvals Know-How

Verified while closing #95 and #97 (pytest on real pgserver Postgres 16.2, vitest, and real headless
Chrome at 1440x900 and 1024x768 in light and dark).

## One launch helper: `codaf.worker.launch.enqueue_approved_ticket_run`
- Path A (`/path-a/runs/launch`) and the browser approve route both call it. Rules: the ticket must
  exist and `approved_by` must be set with `approved_body_hash == body_hash`; an active run
  (`ACTIVE_RUN_STATES`, the same list as `uq_codaf_runs_one_active_per_ticket`) is returned with
  `already_active=True` instead of inserting; otherwise it inserts `queued`, `base_sha='HEAD'`,
  `attempt = MAX+1`, and `target` from `factories.config->>'execution_target'` (default `sandbox`).
- `INSERT ... ON CONFLICT DO NOTHING` plus a re-select is what makes concurrent launches converge
  on one run. The helper never wakes the worker: callers call `wake_worker(...)` after the
  transaction commits, otherwise the worker can tick before the row is visible.
- Path A keeps reporting unknown tickets as `needs_approval` (`ticket_not_found` is TCP-only detail).

## Atomic Approve & Launch
- `POST /api/tickets/{f}/{n}/approve` runs the TOCTOU `UPDATE ... WHERE body_hash = %s AND paths = ...
  AND depends_on = ...`, the `ticket_approved` event, the launch and a `run_launched` event in ONE
  `conn.transaction()`. A 409 raises inside the transaction, so it approves and launches nothing.
- The response keeps every old field and adds `launch_status`, `run_id`, `run_state` and
  `already_active`. Idempotency-Key replay returns the cached body, including the same `run_id`.
- No new TCP route was needed. The behavioural route audit already hits every mutating route.
  `test_app_and_route_audit.py` now also asserts approve and sync are in `checked_paths` and
  outside `WEBAUTHN_EXEMPT_ROUTES`.

## Sync GitHub Issues
- `/api/github/factories/{id}/sync` returns `repo`, `synced` and `needs_approval`. `needs_approval`
  uses the same rule as the Attention Queue: unapproved, or edited since approval. A signed-out vault
  raises `GitHubAuthError`, which the route turns into a 401 that points to Settings. A
  `GitHubAPIError` becomes a 502 with the GitHub message. Before this change, both were unhandled 500s.
- `app.state.github_transport` (an optional `httpx` transport) is the test/QA seam for GitHub REST.
  The CUJ and visual QA inject an `httpx.MockTransport`, and production leaves it unset.

## Trusted issue links
- `codaf.github.links.trusted_issue_url(repo, n, host=vault.host)` accepts only `owner/name` made of
  `[A-Za-z0-9_.-]` segments (no dot-only segment) and a bare or `https://` hostname. Anything else
  returns `None`. The link is built only from `factories.config.repo`, never from ticket title/body
  (GitHub issue text is attacker-influenced). The frontend still gates it with `isAllowedOpenUrl`,
  which only allows `github.com` and the workspace host, so GHE links are hidden in the UI today.

## Step-up labels and honest badges
- `mutatingHeaders(method, path, rawBody, actionLabel)` has no default parameters, so `tsc -b` (part
  of `npm run build`) fails on any call site that does not name its action. There are 22 call sites.
- Show `" (Touch ID)"` only for `webauthnActive && !devMode`, the same condition `mutatingHeaders`
  uses to call `buildWebAuthnHeader`. `/api/me` reports `require_webauthn` (default true) even in dev
  mode, so the passkey heading drops "Optional" whenever it is enforced.
- `StepUpSheet` renders the label in its own `.codaf-stepup-action` line (`overflow-wrap: anywhere`).
  This keeps long factory ids inside the 440px sheet.
- Run every privileged handler through `runGuarded`. A bare `void handleX()` turns a fetch rejection
  into an unhandled promise rejection, and the user sees no banner.

## Testing pitfalls found here
- In some worktrees `.venv` is a symlink to another worktree's venv. Its editable install imports
  THAT worktree's `backend/codaf`. pytest is unaffected (`pythonpath = ["backend", "."]`), but a
  hand-run QA server must use `PYTHONPATH=$PWD/backend`. Otherwise it silently serves stale code. The
  symptom was an approve response without `run_id`.
- A `SIGTERM` or task kill stops a `pgserver` QA script before its `finally`, and the postgres child
  is orphaned. Stop it with `<venv>/site-packages/pgserver/pginstall/bin/pg_ctl -D <datadir> stop -m fast`.
- To screenshot the passkey sheet in dev mode, Playwright can rewrite `/api/me` to
  `dev_mode:false, webauthn_active:true` and never answer `/api/auth/webauthn/challenge`. The sheet
  then stays in its waiting state, with no console errors.
- Once Approve & Launch adds a second run card, page-wide `get_by_role("button", name="Stream SSE
  Transcript")` is ambiguous. Scope CUJ locators to the `run-<id>` / `factory-<id>` card.
