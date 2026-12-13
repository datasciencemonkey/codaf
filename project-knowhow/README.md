# CoDAF Project Know-How (Agent Harness)

Durable, high-signal engineering learnings captured before every pull request. Every agent working in `datasciencemonkey/codaf` should read this index before starting an issue and append concrete, verified lessons here before opening a PR.

## Rules for Entries
- **Actionable & verified only:** Record exact commands, edge cases, API quirks, security pitfalls, and invariants learned from real execution—never vague summaries or raw logs.
- **Topic-organized:** Group entries by subsystem so future agents can scan the right file in seconds.
- **No secrets:** Never record tokens, passwords, internal PATs, or private user data.

## Index
- [`databricks-platform.md`](databricks-platform.md) — Verified CLI v1.31.0, `ug`, Sandbox, Genie One, FEVM IP ACL, and Marketplace findings.
- [`frontend-a2ui.md`](frontend-a2ui.md) — A2UI v1.0 vs OpenUI decision, `@a2ui/react@0.17.0` custom catalog & mandatory security overrides.
*(New subsystem files — e.g. `auth-and-security.md`, `postgres-testing.md`, `git-bundle-and-execution.md` — are added as each issue ships.)*
