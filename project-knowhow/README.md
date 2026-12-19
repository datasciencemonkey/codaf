# CoDAF Project Know-How (Agent Harness)

Durable, high-signal engineering learnings captured before every pull request. Every agent working in `datasciencemonkey/codaf` should read this index before starting an issue and append concrete, verified lessons here before opening a PR.

## Rules for Entries
- **Actionable & verified only:** Record exact commands, edge cases, API quirks, security pitfalls, and invariants learned from real execution—never vague summaries or raw logs.
- **Topic-organized:** Group entries by subsystem so future agents can scan the right file in seconds.
- **No secrets:** Never record tokens, passwords, internal PATs, or private user data.

## Index
- [`databricks-platform.md`](databricks-platform.md) — Verified CLI v1.31.0, `ug`, Sandbox, Genie One, FEVM IP ACL, and Marketplace findings.
- [`frontend-a2ui.md`](frontend-a2ui.md) — A2UI v1.0 vs OpenUI decision, `@a2ui/react@0.17.0` custom catalog & mandatory security overrides.
- [`frontend-motion-3d.md`](frontend-motion-3d.md) — Lazy GSAP + Three.js chunks, WebGL2 under strict CSP in headless Chrome, long-lens/fat-line/shader-warm-up pitfalls, `gsap.context()` scopes, settled-motion CUJ captures, and the dark-theme accent/`--control` token split.
- [`frontend-css-layout.md`](frontend-css-layout.md) — Global `button` rule pitfalls (centred flex children overflow cards, `:hover:not(:disabled)` specificity), column flex-basis gaps, wide-table handling, sidebar-aware breakpoints, and the real-Chrome visual QA harness.
- [`auth-and-security.md`](auth-and-security.md) — FastAPI `0.166.0` `_IncludedRouter` auditing, Starlette middleware ordering, dual-listener uvicorn `proxy_headers=False` / `0600` UDS, and WebAuthn edge cases.
- [`local-dev-and-ci.md`](local-dev-and-ci.md) — Arca `uv run --no-sync`, public lockfile rewriting, Marketplace audit, and root DAB placement.
- [`postgres-testing.md`](postgres-testing.md) — Real `pgserver==0.1.4` (PG 16.2) fixture patterns, `codaf.leader` epoch fencing, partial-unique `NULLS NOT DISTINCT` preferences, and worktree `uv sync --frozen`.
- [`github-in-process.md`](github-in-process.md) — Strictly in-memory `GitHubTokenVault` (no `workflow` scope), in-process `httpx` Git Data API push, author normalization, and `state_reason == "completed"` dependency rules.
- [`git-bundle-and-execution.md`](git-bundle-and-execution.md) — Why `lstrip("./")` breaks `.github/**` dotfile deny-lists, hardened bare-repo `BundleChecker` quarantine, and `PAUSED_AUTH` stall suspension.
- [`v1-flags-audit-136.md`](v1-flags-audit-136.md) — PartyFact v1: terminal / `in_app` / passkey `"false"` on every DAB target plus env wiring (why missing env lines flip them back on), the `auth/secure_code.py`-only `all-apis`/`databricks-cli` audit allowlist, and why `bundle validate` is not offline on Arca.
- [`v1-interfaces-137.md`](v1-interfaces-137.md) — PartyFact v1 contracts (`CredentialProvider`, `SandboxClient` + fake, `MainAgent`, `prepare_worker`), the `register_component` slot hook and provider modules, and migration blocks (`100+N*10+1…9`, N = build-plan number).
- [`v1-sdk-dispatcher-139.md`](v1-sdk-dispatcher-139.md) — PartyFact v1 SDK Sandbox dispatcher: `databricks-sdk[sandbox]` 0.178 API facts (strict client-supplied `sandbox_id`, display-name prefixes, no exec cwd, symlink-following downloads), nohup launcher + run-folder polling, hostile capped downloads, secure-code-only launches, `codaf.sandbox_attempts` and the recorded-ids-only reaper.
- [`v1-secure-code-138.md`](v1-secure-code-138.md) — PartyFact v1 "Sign in with secure code": the `broker` slot provider, `credential_key` + `adopt_session` broker seams, two-code IdP facts (discovery without guessing, 3 confirmation tries, 24 h cap), API error shape, `*.styles.css` naming for component sheets, and the real-Chrome CUJ.
- [`v1-worker-hardening-140.md`](v1-worker-hardening-140.md) — PartyFact v1 `prepare_worker`: sha-checked root bootstrap via `nohup sudo` + sentinel, install verify, 5-check preflight, `pf-guard` (mandatory set never approvable, file writes path-checked, judge fails closed), `pf-judge` `ai_decide`, Codex `requirements.toml` schema (`[features] hooks = true` pin), and live results (no `continueOnBlock`, group removal works, Codex reads `/etc/codex/rules/`, `[otel]` via `headers_helper`).
- [`home-shell-147.md`](home-shell-147.md) — Home/Launch package 1: the `Root` hash switch (bare URL → Home, section anchors stay on Home, unknown → workstation), the `PageShell` API and `usePageTheme`, `--pf-*` tokens scoped to `.pf-page`, the `--pf-btn-*` button-reset contract, the 1080px Home-links breakpoint, self-hosted DM Mono + OFL licences, and the real-Chrome shell probe.
- [`v1-publisher-results-145.md`](v1-publisher-results-145.md) — PartyFact v1 `publisher` slot: `RunPublisher` (BundleChecker before any GitHub call, credential-free https-only origin mirror, `no_changes` / token-free reasons), pinning the `'HEAD'` base at dispatch, `run_results` events from the hook logs (convenience, not audit), `/api/runs` `results` + `sign_in_required`, the `RunResults` card view, `CODAF_APP_SOURCE_PATH` DAB wiring, and the real-Chrome v1 loop CUJ.
- [`playwright-cuj-testing.md`](playwright-cuj-testing.md) — Zero-download Playwright + `/usr/bin/google-chrome` CUJ testing loop against live `DualListenerServer` + real `pgserver` Postgres 16.2 + real Chrome CSP proofs.
