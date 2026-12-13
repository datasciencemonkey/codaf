# In-Process GitHub Service Know-How

Verified lessons captured while building CoDAF Issue #12 (`backend/codaf/github/`).

## Zero-Subprocess In-Memory Token Vault
- `GitHubTokenVault` runs the OAuth device flow directly over `httpx` and keeps the token strictly in FastAPI process memory (zero writes to `~/.config/gh/hosts.yml`, disk, Lakebase, or `os.environ`).
- Both `start_device_flow()` and `poll_device_flow()` validate scopes and reject any token carrying `workflow` scope as server-side defense-in-depth behind `BundleChecker`.

## In-Process Git Data API Push & Author Normalization
- `GitHubClient.push_changes_via_git_data_api()` uploads blobs only for changed files, constructs a new tree against parent `base_tree`, and stamps `author` and `committer` with the authenticated owner's `GitHubIdentity` (never trusting agent-forged git commit headers).
- Repos requiring signed commits return HTTP 422 mentioning signature requirements; `GitHubClient` maps those to `SignedCommitRequiredError` so the worker routes cleanly to `needs_human` with an actionable message.
- `is_issue_satisfied()` requires `state == "closed" and state_reason == "completed"` (or a merged PR) — issues closed as `not_planned` do NOT satisfy Gate #2 dependencies.

## TOCTOU Ticket Hashing
- `compute_ticket_hash(title, body)` normalizes CRLF → LF and hashes both title and body together so editing either the title or body after approval invalidates `approved_body_hash` in Gate #1.
