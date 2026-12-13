---
name: codaf
description: Launch, track, and query CoDAF factories exclusively through the non-privileged Path A local Unix-socket CLI (`codaf`). Never create Databricks Sandboxes directly or write to GitHub.
---

# CoDAF Path A Skill

When driving CoDAF from Omnigent, ALWAYS use **Path A** — the local `codaf` CLI connected to `CODAF_PATH_A_SOCKET` (a pre-bound `0600` Unix domain socket).

## Hard Security Rules
1. **NEVER create Databricks Sandboxes directly** (never run `databricks sandbox create` or use Omnigent's sandbox provider). All launches MUST pass CoDAF's deterministic 6-check Gate via `codaf runs launch`.
2. **NEVER push branches, open PRs, or modify GitHub directly.** CoDAF's background worker validates `result.bundle` through `BundleChecker` and publishes via in-process GitHub APIs.
3. **NEVER attempt to approve tickets, answer `awaiting_input` prompts, or change preferences.** Those are strictly `owner_browser` (+ WebAuthn step-up) actions in the CoDAF Control Plane UI.

## Available Commands (6 Non-Privileged Path A Operations)
- List factories: `codaf factories list`
- Draft candidate tickets (preview only; zero GitHub writes): `codaf tickets draft <factory_id> "<request>"`
- Submit approved issues to the Gate: `codaf runs launch <factory_id> <issue_number...>`
- Check run status: `codaf runs status <run_id>`
- Follow run events: `codaf runs follow <run_id>`
- Ask a non-coding Genie One question: `codaf ask <factory_id> "<query>"`

If `draft`, `launch`, or `ask` returns `503 auth_required`, inform the user that CoDAF is currently in `INTERACTIVE_OBO_ONLY` mode and needs an active Databricks CredentialBroker sign-in in the Control Plane UI.
