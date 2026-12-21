---
name: codaf
description: Launch, track, and query CoDAF factories exclusively through the non-privileged Path A local Unix-socket CLI (`codaf`). Never create Databricks Sandboxes directly or write to GitHub.
---

# CoDAF Path A Skill

When driving CoDAF from Omnigent, ALWAYS use **Path A** — the local `codaf` CLI connected to `CODAF_PATH_A_SOCKET` (a pre-bound `0600` Unix domain socket).

## Hard Security Rules
1. **NEVER create Databricks Sandboxes directly** (never run `databricks sandbox create` or use Omnigent's sandbox provider). All launches MUST pass CoDAF's deterministic 6-check Gate via `codaf runs launch`.
2. **NEVER push branches, open PRs, or modify GitHub directly.** CoDAF's background worker validates `result.bundle` through `BundleChecker` and publishes via in-process GitHub APIs.
3. **NEVER attempt to approve tickets, answer `awaiting_input` prompts, or change preferences.** Those are strictly `owner_browser` actions (owner + JWKS + Origin + CSRF) in the PartyFact app (the Floor).

## Available Commands (6 Non-Privileged Path A Operations)
- List factories: `codaf factories list`
- Draft candidate tickets (preview only; zero GitHub writes): `codaf tickets draft <factory_id> "<request>"`
- Submit approved issues to the Gate: `codaf runs launch <factory_id> <issue_number...>`
- Check run status: `codaf runs status <run_id>`
- Follow run events (cursor long-poll): `codaf runs follow <run_id> [--after <event_id>] [--wait <seconds>] [--stream]`
- Ask a non-coding Genie One question: `codaf ask <factory_id> "<query>"`

## Run State-Machine Playbooks
- **`queued` / `dispatched` / `running` / `publishing`:** Active run. Poll incrementally using `codaf runs follow <run_id> --after <cursor> --wait 15` (or `--stream`) until `terminal: true`. Never dump full logs repeatedly.
- **`awaiting_input`:** The agent requested an owner decision (`input_request.json`). Do NOT attempt to answer via Path A — direct the user to **Needs you** on the PartyFact Floor to review the untrusted plain-text question and submit the reply.
- **`needs_human` / `failed`:** Run stopped on a test failure, timeout, or `BundleChecker` rejection. Inspect `codaf runs status <run_id>` and direct the user to the run's bay on the PartyFact Floor to press **Try again** (which automatically injects the bounded previous-attempt failure summary into the next run bundle).
- **`in_review`:** Pull request published cleanly via in-process GitHub Git Data API. Share `pr_url` from `codaf runs status <run_id>`.
- **`paused_auth` / `503 auth_required`:** CoDAF is in `INTERACTIVE_OBO_ONLY` mode or the Databricks OAuth session expired. Inform the user to sign in with a code from **Connections** on the PartyFact Floor.
