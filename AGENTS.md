# AGENTS.md — CoDAF (CoDA Factory) Engineering Guide

This is the **single canonical instruction file** for every coding agent and human contributor working in `datasciencemonkey/codaf`. `CLAUDE.md` and `GEMINI.md` are thin pointers to this file — edit guidance here so agent instructions never drift.

---

## 1. What This Repo Is
**CoDAF (CoDA Factory)** is an Arca-like, long-running personal AI workstation running as a single-user **Databricks App** packaged via a root **Databricks Asset Bundle (DAB)** for eventual **Databricks Marketplace** distribution.

- **Architecture specs:** `docs/superpowers/specs/2026-12-18-partyfact-design.md` (**PartyFact v1 — authoritative; wins on conflict**) and `docs/superpowers/specs/2026-12-13-codaf-design.md` (CoDAF v4 — still authoritative where PartyFact is silent). Where an invariant below conflicts with PartyFact, follow PartyFact and the issue you are working on.
- **Project harness learnings:** `project-knowhow/` — **read `project-knowhow/README.md` before starting any issue**, and add durable learnings there before cutting any PR.
- **Reference app:** `databrickslabs/coding-agents-databricks-apps` (CoDA).

---

## 2. Non-Negotiable Architecture & Security Invariants

Violating any of these is a build/review failure:

1. **In-Memory, In-Process GitHub REST + Git Data API Only (MVP):** `GitHubTokenVault` holds the developer's GitHub token **strictly in FastAPI process memory** (excluding `workflow` scope) and executes ALL GitHub REST and Git Data API calls **in-process via `httpx`**. NEVER write a GitHub token to disk, Lakebase, `~/.config/gh/hosts.yml`, or any subprocess env (`execve` resets dumpable and leaks `GH_TOKEN` via `/proc/<pid>/environ`).
2. **Dual ASGI Listeners & Owner-Bound Requests (no passkeys, PartyFact §12):**
   - **Main TCP app** (`0.0.0.0:$DATABRICKS_APP_PORT`, started by `codaf.server` with shared signal handler): enumerates and rejects **ALL local network interface peer IPs** (normalizing IPv4-mapped IPv6) in prod; validates `X-Forwarded-User` (must equal the bound owner's proxy id) + JWKS on `X-Forwarded-Access-Token` (its `sub` must equal the bound owner's userName) + strict `Origin` on every mutating method and WS upgrade + HMAC `X-CoDAF-CSRF` on every mutating method (a browser WebSocket cannot send the header; the upgrade is owner + JWKS + Origin). **The bound owner (#189)** is `CODAF_OWNER_USER` when set (it wins), else the single `codaf.install_owner` row the app's creator (Apps API `creator`, matched only through the verified JWT `sub`) claims at first visit; the database picks the one winner. Until the install is claimed, every route on both listeners answers 403 except `/api/health*` and the claim screen (`/claim*`, `/api/install/*`); if the creator cannot be learned it stays closed with an admin-readable reason. There is no unclaim or transfer route. **There is no passkey (WebAuthn) step-up** (owner decision 2026-12-18; removed in #193): `TrustBoundaryMiddleware` is the whole request boundary, the only mutating route without an owner is the install claim (JWKS + Origin + claim-scoped CSRF), and `tests/test_app_and_route_audit.py` proves all of this for every registered route through the real middleware stack, so a new route needs no allowlist entry. Sandbox-issued tokens are rejected by the Apps proxy (401, verified), which is why owner + JWKS + Origin + CSRF remain the request boundary.
   - **Path A ASGI app** (`loopback_cli`): separate ASGI app pre-bound on a `0600` Unix socket inside a `0700` dir (`umask 077`, passed via `sockets=[sock]` so uvicorn cannot `chmod 0666`), stripping/ignoring all `X-Forwarded-*` headers, mounting **ONLY the 6 non-privileged Path A routes** (`list_factories`, `draft_tickets`, `request_launch`, `run_status`, `follow_run`, `ask_non_code`), acting for the bound owner and closed (403) until the install is claimed.
3. **Single Process, Dedicated Advisory Locks & `codaf.leader` Fencing:** Custom `codaf.server` runs one process with worker outside both apps' lifespans. Worker (`0x434F44410001`) and opt-in Omnigent supervisor (`0x434F44410002`) hold advisory locks on dedicated direct Postgres connections. Worker increments single-row `codaf.leader(id=1, epoch)` on acquire; every CAS update joins against `codaf.leader`: `UPDATE codaf.runs r ... FROM codaf.leader l WHERE r.run_id=$id AND r.state=$expected AND l.id=1 AND l.epoch=$epoch`. Halt all writes immediately if the lock connection drops.
4. **Zero-Trust Hardened `BundleChecker`:** Runs git with `GIT_CONFIG_GLOBAL=/dev/null`, `GIT_CONFIG_NOSYSTEM=1`, temp `HOME`, `-c transfer.fsckObjects=true`, `-c core.hooksPath=/dev/null` into a **bare quarantine repo** (zero checkout). Verifies bundle prerequisites == `base_sha` and `sha256(result.bundle) == result.json.bundle_sha256`. Case-insensitively denies `.github/**`, `CODEOWNERS`, `docs/CODEOWNERS`, `.gitmodules`, `.gitattributes`, `.pre-commit-config.yaml`, `.devcontainer/**`, `.vscode/**`, `.husky/**`, symlinks (`120000`), submodules (`160000`), and LFS pointers. Enforces `ticket.paths ∩ factory.allowed_paths`, secret-scans **every commit** in `base..head`, and normalizes author/committer metadata on Git Data API push.
5. **Secure-Code Sign-In Is Core; Its Credential Never Leaves the Backend:** The "Sign in with secure code" device-code flow (`databricks-cli` public client, `all-apis offline_access`) is a core PartyFact feature (spec §6). Its code lives in ONE dedicated identity module (`backend/codaf/auth/secure_code.py`, which builds its own `DatabricksCredentialBroker` and reads no setting), and `scripts/audit_marketplace_build.py` allows the `all-apis`/`databricks-cli` strings only in that module. It is the only offline session: the legacy custom-app device-code path (`/api/auth/device-code/*`, `CODAF_ENABLE_OFFLINE_OAUTH`, `CODAF_OAUTH_CLIENT_ID`) was removed in #193; do not bring it back. The refresh token is stored only encrypted in its own Lakebase credential row and used only in the backend: never sent to the browser, written to disk, put in a subprocess env, or logged. Night Owl, which secure-code sign-in replaced, is removed (#160) together with the `codaf.auth_plugins` seam: core loads no auth plugins, and the audit still bans the Night Owl name in everything Marketplace ships.
6. **Single `codaf` Postgres Schema — Python `>=3.11,<3.13` & Real `pgserver` Dev-Only Tests:** Every PartyFact operational table lives in `codaf.*` and carries `team_id`, `launched_by`, and `factory_id`. **One written exception (#182):** the embedded Agent Bricks `DurableAgentServer` keeps its runtime tables (`agentbricks.invocations`, `agentbricks.invocation_events`) and its session memory (`agentbricks.agent_sessions`, `agentbricks.agent_messages`) in its own `agentbricks` schema, on the app's own Lakebase connection (so the app service principal owns them) with sessions keyed by owner. PartyFact code never writes them directly, only through the libraries (`backend/codaf/agentbricks/store.py`; PartyFact spec §5). Nothing else goes there, and no token is ever stored there. Test against **real embedded Postgres (`pgserver==0.1.4` dev-only)** — zero SQLite shims. Active preferences enforce `UNIQUE NULLS NOT DISTINCT (scope, factory_id, pref_key) WHERE status = 'active'`.
7. **Anti-Injection Preference Store:** Accepts distillation strictly from `owner_browser` signals (an authenticated owner request: owner + JWKS + Origin + CSRF; there is no passkey step) (never Path A, agent diffs, or tool outputs). Suggestions start `quarantined` at `factory` scope (`<= 200` chars + `raw_signal`, verbatim text shown before confirm); promotion to `global` requires an explicit `owner_browser` confirmation. Prompt injection hard-capped at `800` tokens (`tiktoken` `cl100k_base`). **Written exception (#206):** the main agent's rolling conversation summary (`codaf.conversation_summaries`) is model-written long-term memory, not a preference. It is untrusted: redacted, sanitized, capped at 6000 bytes (code and CHECK), owner-scoped, written only by the summarizer call (the owner's `POST /api/conversation/memory/reset` only empties it, #220), and sent only as a delimited user-role context message (never the system instructions, the session, a route, a tool, the Gate or the preference store). Details: `project-knowhow/one-conversation-206.md`.
8. **Custom-Catalog A2UI v1.0 (`@a2ui/react@0.17.0`) Safety:** Canonical custom catalog `shared/a2ui-catalog.json` (parity-tested with TypeScript Zod & Python `agent_to_renderer.json` validation) — **NEVER register `basicCatalog`**. Standard v1.0 messages inside `envelope_seq` SSE envelope (`Cache-Control: no-cache`, `X-Accel-Buffering: no`, `Last-Event-ID`, 20s `: keepalive`), custom Markdown with images disabled & zero raw HTML, custom host-allowlisted `openUrl`, strict CSP (`script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; media-src 'none'; connect-src 'self' wss:; object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'`), and `invoke_codaf_action` blocked from privileged actions.
9. **Observable-Event State Machine & Untrusted Agent Input:** `result.json` written LAST is primary completion signal; never flip state from agent prose. Render `ask_human` questions (and every other agent-written string) strictly as plain unformatted text, marked as untrusted: on the Floor, behind the quotation rule with its "Agent-written text" tag (`frontend/src/floor/ApprovalCard.tsx`; the workstation's "Untrusted Agent Question" banner went with it in #249).
10. **Auto-Registered Routers & Clean Public Lockfiles:** Register FastAPI routers via `backend/codaf/api/registry.py`. NEVER commit internal Databricks proxy URLs (`pypi-proxy.cloud.databricks.com` / `npm-proxy.cloud.databricks.com`) into `uv.lock` or `package-lock.json`.

---

## 3. Repository Layout

```text
databricks.yml          # Root Databricks Asset Bundle (Labs/PE deploys; a Marketplace listing ships the git tag tree, so sync.exclude does not apply there)
app.yaml                # Root Databricks App runtime config (codaf.server dual-listener)
.github/workflows/ci.yml# CI: lane check (lane job), fast pytest (xdist), real-Chrome CUJs (chrome job), terminal tests (terminal job), ruff, Marketplace audit, vitest, frontend build
.github/workflows/release.yml # Release: full CI, commits frontend/dist on release/<version>, tag-tree audit, tag release-<version> (docs/INSTALL.md)
backend/codaf/          # Python >=3.11,<3.13 FastAPI app, domain modules, CLI
  server.py             # Custom single-process dual-listener entrypoint (TCP + pre-bound Unix sock)
  api/                  # Auto-registered FastAPI routers (registry.py) + 6-route path_a_app.py
  auth/                 # Trust-boundary middleware (owner, JWKS, Origin, CSRF), install owner, secure-code sign-in, CredentialBroker, keyring
  bootstrap/            # Pinned tool manifest + checksums, installed-tools probe (/api/setup/status)
  db/                   # Single-schema `codaf` migrations, LeaderLease (codaf.leader), psycopg repos
  execution/            # ExecutionTarget protocol, compiler, Sandbox target + codaf_wrapper (every run goes to a Sandbox; in_app removed in #205)
  gate/                 # Deterministic TOCTOU-safe 6-check Gate
  genie/                # Genie One MCP client (read-only allowlist + hash-bound OBO write approvals)
  github/               # In-memory GitHubTokenVault, in-process httpx REST + Git Data API, parser
  a2ui/                 # Custom-catalog A2UI v1.0 validator & SSE envelope streamer
  agentbricks/          # The embedded Agent Bricks main agent, the ONLY main agent (#182, #257): tools, cards, prompt, memory
  llm/                  # Ticket drafter, plan hand-off, pricing, shared Unity Gateway LLMClient + mock test adapter
  memory/               # Anti-injection PreferenceStore (partial-unique active, 800-token cap)
  omnigent/             # Opt-in advisory-locked omni host supervisor (spike-gated)
  publisher/            # Hardened bare-repo BundleChecker, in-process GitHubPublisher, `publisher` slot (RunPublisher)
  skills/               # Track -> skills mapping and the worker skills archive (#181)
  evidence/             # Evidence pack: hostile-safe head tree, vendored validate_pwaf, track templates (#181)
  terminal/             # Deny-by-default PTY env builder, cgroup guard, WS PTY manager (off by default; OBO only)
  worker/               # Single-writer fenced advisory-locked background loop
shared/                 # The frontend/backend contract: a2ui-catalog.json; openapi.json + events.schema.json (generated, #198)
frontend/               # React + TypeScript + Vite + Vitest SPA (@a2ui/react, xterm.js)
skills/codaf/           # Packaged Path A Omnigent skill (SKILL.md)
skills/partner/         # Vendored Partner AI Dev-Kit skills, pinned (VENDORED.md); per-track worker skills
skills/databricks/      # Vendored Databricks agent skills, pinned (VENDORED.md); every worker gets them
scripts/                # Phase 0 spikes, Marketplace build audit, lockfile rewriter, contract export + compat check, lane check
project-knowhow/        # Durable Markdown learnings captured before EVERY PR (project harness)
docs/superpowers/specs/ # Approved design specification(s)
tests/                  # pytest suites (real pgserver==0.1.4 Postgres + bare git repos)
```

---

## 4. Local Dev & Verification Commands

Pass internal Databricks proxies only on the command line on this Arca — never write internal proxy URLs into committed lockfiles (`git diff --stat uv.lock` must be empty before every commit):

```bash
# Backend deps (Python 3.11 + uv). Never `uv sync` here: with the proxy as index it re-resolves and
# rewrites uv.lock with internal proxy URLs. Install the locked set into a venv instead, then use
# `uv run --no-sync` for everything (a bare `uv run` syncs too):
uv venv --python 3.11 --allow-existing .venv
uv export --frozen --no-hashes --dev > .venv/codaf-req.txt
uv pip install --index-url https://pypi-proxy.cloud.databricks.com/simple -r .venv/codaf-req.txt
# Backend tests (real pgserver Postgres). Fast suite: pyproject addopts = -m "not chrome and not terminal" -n 4 (pytest-xdist); add -n 0 to debug serially
uv run --no-sync pytest -q
# Browser Terminal tests (off-by-default feature): backend test_terminal*.py + terminal Chrome CUJs
CODAF_REQUIRE_CHROME=1 uv run --no-sync pytest -q -m terminal

# Marketplace exclusion audit (must pass on every PR): the DAB-synced tree, then the git tree a listing ships
uv run --no-sync python scripts/audit_marketplace_build.py
uv run --no-sync python scripts/audit_marketplace_build.py --git-ref HEAD

# Backend lint
uv run --no-sync ruff check backend scripts tests

# Regenerate the contract (shared/openapi.json + shared/events.schema.json) after a route or view change
uv run --no-sync python scripts/export_openapi.py
# Is the committed contract change additive against origin/main (rule 11)? Exit 1 lists what breaks
python3 scripts/check_contract_compat.py   # --base <ref> to compare with another branch

# Frontend deps, unit tests & production build
cd frontend && npm ci && npm test -- --run && npm run build

# Real-Chrome Playwright CUJs, for UI work (pre-installed /usr/bin/google-chrome; build frontend/dist first).
# CODAF_REQUIRE_CHROME=1 makes a missing Chrome/Playwright/dist, or any skip, a failure (as in CI).
CODAF_REQUIRE_CHROME=1 uv run --no-sync pytest -q -m chrome
# Visual verification only: the 2 viewports x 2 themes screenshot matrix
CODAF_CUJ_SCREENSHOT_DIR=".factory/code-a-f/cuj-screenshots" uv run --no-sync pytest -q -m chrome

# Databricks Asset Bundle validation
databricks bundle validate
```

---

## 5. Engineering Workflow & PR Rules

1. **Never commit or push directly to `main`.** Work in an isolated git worktree on branch `factory/code-a-f/issue-<N>-<slug>`, or `factory/code-a-f/{fe,be,contract}-issue-<N>-<slug>` for a factory lane (rule 11).
2. **Strict TDD & Local Atomic Commits (Red → Green → Refactor → Commit):** Write the failing test first, observe it fail, implement minimal passing code, verify tests pass locally, and **immediately make a clean atomic local git commit** after every passing step/task so progress is never lost.
3. **Real-Browser Playwright CUJ Verification Cycles:** Whenever adding or modifying user-facing flows, API wiring, SSE/WebSocket streams, or CSP/security UI, extend the existing real-Chrome CUJ for that flow (rule 10; `tests/test_e2e_*.py`, `@pytest.mark.chrome`) and run `CODAF_REQUIRE_CHROME=1 uv run --no-sync pytest -m chrome` against the live `DualListenerServer` + real `pgserver` Postgres 16.2 using pre-installed `/usr/bin/google-chrome` (see `project-knowhow/playwright-cuj-testing.md`). Fix any console error, CSP violation, or persistence bug in tight cycles until green.
4. **Maintain `.gitignore` Continuously:** `.gitignore` is initialized in Issue #1 and MUST be adapted whenever a new issue introduces generated files, caches, or build artifacts.
5. **Mandatory Learnings Step Before Cutting a PR:** Before running final verification and opening a PR, capture every durable discovery into concise topic Markdown files under `project-knowhow/` and index them in `project-knowhow/README.md`. Update `AGENTS.md` if a new repo-wide rule emerged.
6. **Fresh Verification Evidence:** Run full relevant test, lint, Marketplace audit, Playwright CUJ, and build suites after your final edit and include exact observed output in the PR description.
7. **No PR Pollution:** Never commit `.factory/`, `.human_docs/`, `.omc/`, or temporary worktree artifacts (ignored via both `.gitignore` and `.git/info/exclude`).
8. **Ready PRs, No Auto-Merge:** Link `Closes #<N>` in every PR description; never auto-merge.
9. **Live tests and spikes run in a background subagent; record findings here via PR.** Never block the main (Director) session on live code. Spike Sandboxes are prefixed (`pf-spike-*`), created with persistence off, and deleted in `try/finally`; never touch Sandboxes you did not create.
    - **The Director solves issues through subagents (owner rule, 2026-12-21).** When an issue or bug comes in, the Director files it and launches a subagent to investigate and fix it (Opus for factory work), and does not debug or edit product code in the main session. The Director triages, writes briefs, reviews, merges, deploys and reports back.
10. **Testing discipline.** One behaviour, one test, at the lowest layer that proves it. Contract tests are replaced, not kept, when the implementation lands. Don't re-assert another file's rule; link to it. Parametrize only inputs that take different code paths. Real-Chrome CUJs are `@pytest.mark.chrome`, at most one per user flow, and extend an existing CUJ rather than adding a file. Browser Terminal tests (`test_terminal*.py`, `test_e2e_terminal_*.py`) are also `@pytest.mark.terminal` and run only with `-m terminal` (a chrome + terminal CUJ runs in the `terminal` CI job, not the `chrome` one). Run the screenshot matrix only for visual verification. Deleting a feature deletes its tests in the same PR. Any PR that adds more than 25 tests or 10 s of runtime states why in the PR body.
11. **Two factories, one contract (#198).** The frontend and backend factories trade capability only through `shared/`.
    - **The contract.** `shared/openapi.json` (every main-app route, with the Floorplan view models of `backend/codaf/api/views.py`) and `shared/events.schema.json` (the live event frames) are generated by `uv run --no-sync python scripts/export_openapi.py`; `tests/test_contract_drift_198.py` fails while they are stale. The frontend types itself from them. A view field the backend cannot fill yet is `null`, never invented.
    - **The lanes.** A `fe-` branch touches only `frontend/**` and the UI CUJs `tests/test_e2e_*`. A `be-` branch never touches `frontend/**`, the export, compat and lane scripts, nor `shared/**` beyond an additive regeneration (below). A `contract-` branch owns `shared/**`, the view models and route signatures in `backend/codaf/api/` (the script allows all of `backend/codaf/api/**`, so a contract PR can add a route with its first composition), the export, compat and lane scripts, plus `tests/**` and `.github/workflows/ci.yml` for their tests and wiring. Every lane may edit `docs/**`, `project-knowhow/**`, `AGENTS.md` and `.gitignore`. The CI `lane` job (`scripts/check_lane.py`) enforces this on PRs; it is a guardrail for factory branches, not a security boundary (it runs the PR's own copy of the scripts, so a branch that edits `check_lane.py` itself can still pass).
    - **Changing the contract (#204).** An **additive** change only adds: a path or method, an optional field, a required but nullable field on a schema only the server sends (a view, an event frame), an optional parameter, an enum member (or a response, media type or schema). A schema a client sends (a request body or parameter, or a component one refers to) gains only optional fields: a new required key, even a nullable one, makes old callers get 422. A `be-` PR may regenerate `shared/openapi.json` and `shared/events.schema.json` itself for one: the drift test proves they are what the export writes, and `scripts/check_contract_compat.py` (run by `check_lane.py` in the `lane` job) proves the change against `origin/main` is additive. Every other change is **breaking** and lands first in a `contract-` PR, before the `be-` PR that fills in its behaviour and the `fe-` PR that uses it: removing or renaming a path, method or field, changing a type, making a field required or no longer required, removing an enum member, adding a constraint, and anything the check does not recognise (it fails closed). Prose (`title`, `description`, `examples`, `tags`, `info`), handler bodies and handler names are not in the contract (the export drops operation prose and ids). `shared/a2ui-catalog.json` stays contract-only.

---

## 6. Live-Verified Platform Facts (2026-12-18, workspace `9cefok`)

Facts observed live. Prefer these over docs when they disagree; re-verify if a version changes.

- **Sandbox default image:** Ubuntu 24.04, user `sandbox-agent` (uid 10086, sudo; no `docker.sock`), 2 vCPU / ~8.5 GiB, open egress, `/Workspace` + `/Volumes` mounted read-write. Preinstalled: python 3.12, node 26, uv, git, gh, tmux, ssh, databricks CLI 1.31.0, claude 2.1.348, codex 0.178, ug 0.2.3.
- **Sandbox credential:** DEFAULT profile is `pat`-typed holding a 1 h JWT (refreshes up to 24 h) with the **creator token's scopes**. `spec.identity.api_scopes` can only narrow, fixed at create.
- **Sandbox scopes and Omnigent (verified 2026-12-21, #238):** only the unscoped token reaches the Omnigent REST API (`omnigent` is not a scope; a token holding all 29 valid scopes found still gets 403), so an omni host needs the full Sandbox token and the agent shares it. `spec.identity.api_scopes` with `ai-gateway clusters dashboards files genie jobs mlflow model-serving pipelines sql unity-catalog vector-search workspace` keeps `/Workspace`, `/Volumes` and the worker's APIs and gets 403 on Omnigent, Apps, Lakebase, Sandboxes and Tokens (not used: spec §13/§7.1 keep the full token, owner decision). `NetworkSpec` has no fields (no egress policy). OAuth token exchange (`requested_token_type=…:access_token`) narrows the owner's U2M token but rejects the Sandbox token. Details: `project-knowhow/omnigent-rest-residual-238.md`.
- **Sandbox lifecycle:** create → RUNNING ≈ 1 s (CLI or SDK); **persistence defaults to true** — always pass `StorageSpec(persistence_enabled=False)`; default inactivity timeout 600 s; 24 h per start; 200 active per user.
- **App redeploys (verified 2026-12-21, #267):** the old process keeps serving for about 2.5 min after a deploy starts, then stops; the new one takes the worker lease about 2 min later. Process memory does not survive: the GitHub token (#258) and every in-flight run's poller, so `start_leader` fails the `dispatched`/`running`/`publishing` runs a previous worker left (retryable) instead of letting them read Working until the 1 h stall window. Details: `project-knowhow/restart-recovery-267.md`.
- **Sandbox SDK (`databricks-sdk[sandbox]` 0.178):** `sandbox_id` is client-supplied (`[a-z][a-z0-9-]*[a-z0-9]`, ≤ 63, no UUIDs), so `pf-run-<id>` is the display name; `execute_command_sync` has no cwd; `download_file` follows symlinks (check `get_metadata` first). See `project-knowhow/v1-sdk-dispatcher-139.md`.
- **Exec:** `execute_command_sync` is hard-capped at **~45 s** (children survive; 512 KiB output). Use streaming `execute_command` (`databricks-sdk[sandbox]` gRPC extra, uncapped) or `nohup` + file polling for agent runs.
- **App isolation:** Sandbox-issued tokens get **401 from the app** (even all-apis). Results flow via `/Workspace/Users/<u>/.partyfact/runs/<id>/`.
- **ug in workers:** in SDK-created Sandboxes `ug claude`/`ug codex` prompt for a workspace URL (ug only auto-configures on first SSH). Call the raw agents.
- **Token helper:** `databricks auth describe --profile DEFAULT --sensitive --output json | jq -r .details.configuration.token.value` (`databricks auth token` fails on the `pat`-typed profile).
- **Claude worker:** `~/.claude/settings.json` env `ANTHROPIC_BASE_URL=https://<host>/ai-gateway/anthropic`, `ANTHROPIC_MODEL=system.ai.claude-opus-5-5`, `ANTHROPIC_CUSTOM_HEADERS=x-databricks-use-coding-agent-mode: true`, `DISABLE_AUTOUPDATER=1`; `apiKeyHelper` = the token helper; run `/usr/local/libexec/claude -p "..."`.
- **Codex worker:** `CODEX_HOME=$HOME/.pfx` (not under `/tmp`); `config.toml` `model="system.ai.gpt-5-6-sol"`, `model_provider="Databricks"`, `[model_providers.Databricks] base_url="https://<host>/ai-gateway/codex/v1"`, `wire_api="responses"`, `[model_providers.Databricks.auth] command="sh"`, `args=["-c","<token helper>"]`, `timeout_ms=5000`, `refresh_interval_ms=1800000`; run `/usr/local/libexec/codex-package/bin/codex exec --skip-git-repo-check -m system.ai.gpt-5-6-sol -c approval_policy="never" "..."`.
- **Model discovery:** `/ai-gateway/{anthropic,codex}/v1/models` (UC model-services needs `unity-catalog`, which apps cannot request).
- **App `user_api_scopes`:** valid include `ai-functions ai-gateway apps files genie model-serving postgres sandbox sql vector-search catalog.* workspace.workspace`. **Invalid:** `unity-catalog` ("not a valid scope"), `all-apis`, `*`.
- **Secrets API (SDK 0.178, verified as a user 2026-12-19, #195):** a second `create_scope` raises `ResourceAlreadyExists` (a `ResourceConflict`, not a `NotFound`); `get_secret` on a missing key **or** a missing scope raises `ResourceDoesNotExist` (a `NotFound`), so the two cannot be told apart by class; `put_secret(bytes_value=<base64>)` round-trips through `get_secret().value`; `status_code` is `None` on these errors, so match `error_code`. Whether the app SP may create a scope from inside the Apps container is unverified.
- **Device code:** enabled per workspace by an admin (*Workspace settings → Previews → Device code authorization*). Discover `device_authorization_endpoint` from `/oidc/.well-known/oauth-authorization-server` (9cefok: `/oidc/v1/device/auth`; `/oidc/v1/device/code` is wrong). Databricks variant: user code → approve → confirmation code pasted back; refresh tokens single-use, 24 h cap.
- **`ai_decide`:** `SELECT ai_decide(:text, '{"<id>": {"type": "noul", "instructions": "..."}}')`; question fields only `type`, `instructions`, `criteria`; `type ∈ {choice, noul, score}`; returns `{"response":{"answers":{"<id>":{"probability":…,"type":"noul"}}}}`. Needs a **serverless PRO** warehouse (REALTIME warehouses reject it). `DESCRIBE FUNCTION ai_decide` reports not found even though it works. Injection probe: injected README 0.99, benign 0, ~2–3 s warm. **pf-judge bands (owner decision 2026-12-19):** `>= 0.9` blocks; `0.8 <= score < 0.9` flags without blocking (output passes with an untrusted-content `additionalContext`, logged `blocked: false`); below 0.8 passes. A benign short `git log` scored exactly 0.80 live. Judge-failure fail-closed rules are unchanged. Raw JSON input errors (asks for `options.version 2.0`): send extracted text prefixed `UNTRUSTED TOOL OUTPUT:`. 1.6–1.8 s warm from inside a Sandbox.
- **Worker config isolation (verified 2026-12-21, #239):** Claude `--setting-sources=` loads only managed settings and also hides user skills (`~/.claude/skills`: 57 → 18) and the repo's `CLAUDE.md`/`AGENTS.md`; `--plugin-dir` with a plugin whose `skills` symlinks to `~/.claude/skills` brings them back as `<plugin>:<name>`. Omni sessions get the same `--plugin-dir` (#259): it is repeatable, so Omnigent's own still loads (live: 15 → 72 skills, 57 of them `partyfact-skills:`). `--strict-mcp-config` also drops a plugin's `mcpServers` (live, #259). `--setting-sources=user` applies the user `env`. `codex exec` (0.178) ignores an untrusted repo's `.codex/config.toml` (only `--trust` enables it) but loads its `AGENTS.md`. Details: `project-knowhow/headless-isolation-239.md`.
- **Hooks in workers (Claude 2.1.348, Codex 0.178):** PreToolUse `permissionDecision: "deny"` works under `claude -p --permission-mode bypassPermissions`; `type: "prompt"`/`"agent"` judges work on Pre/PostToolUse (agent judge ~35 s/run). Codex hooks are stable (enforce via `requirements.toml`); execpolicy `prefix_rule(decision="forbidden")` blocks even inside `bash -lc`; both apply under `codex exec` + `approval_policy=never`. A command hook does **not** catch the same action done via a script.
- **Locking hooks:** `sandbox-agent` (uid 10086) has passwordless sudo (`/etc/sudoers.d/sandbox-agent`) and is in the **root(0), sudo(27) and docker(106)** groups.
  - Write Claude hooks to `/etc/claude-code/managed-settings.d/50-partyfact.json` with `allowManagedHooksOnly: true`. Use a drop-in because the image's `claude` shim rewrites `managed-settings.json` on launch.
  - Then remove the sudoers file. Edits to the drop-in then fail with Permission denied, and user or project `disableAllHooks`, `--settings` hooks and user hooks are all ignored.
  - **Group removal takes effect for later exec calls** (sync, streaming and the file API). Each exec is spawned fresh by the root PID 1 `sandbox-daemon --uid 10086`, which reads `/etc/group`. Processes started before the removal keep their old groups, so launch agents only after the bootstrap sentinel.
  - `continueOnBlock` is **not** a hook field: it is logged as an unrecognized key. A plain `deny` blocks only that call, and the agent carries on.
  - File-API uploads land as `sandbox-agent` 0644 and cannot write root-owned directories. To install root files, stage them in `/tmp`, then `sudo install`.
  - The full sequence is in `project-knowhow/v1-worker-hardening-140.md`.
- **Codex enforcement (0.178):** `/etc/codex/requirements.toml` takes `allow_managed_hooks_only = true`, `[hooks] managed_dir`, `[[hooks.PreToolUse]] matcher = ".*"` plus `[[hooks.PreToolUse.hooks]] type/command/timeout`, inline `[rules] prefix_rules`, and `[otel]`.
  - **Pin `[features] hooks = true`**: otherwise a user `[features] hooks = false` or `--disable hooks` turns the managed hooks off.
  - Codex reads `/etc/codex/rules/*.rules`. The strictest decision wins.
  - execpolicy does **not** match a nested `bash -lc '…'`. The hook receives the inner command as a string (`tool_name` `"Bash"`; patches arrive as `"apply_patch"` with `tool_input.command`), so a hook regex must cover nested shells.
  - Hooks that time out are non-blocking errors, so keep each hook's timeout above its worst case.
- **Tracing:** Claude in a Sandbox exports OTel spans automatically to `/ai-gateway/otel/v1/traces`, which land in the Unity Gateway unified trace table (Beta; on 9cefok: `uaigw_fe.uaigw_schema.unity_gateway_otel_spans`). The image sets `otelHeadersHelper` and `OTEL_*` in its managed settings.
  - Codex `[otel]` works with `headers_helper` (a command that prints a JSON header map, refreshed), e.g. `trace_exporter = { otlp-http = { endpoint = "https://<host>/ai-gateway/otel/v1/traces", protocol = "binary" } }`. Spans show `service_name = codex_exec`.
  - `[otel]` in requirements.toml overrides the user's `[otel]` settings.
- **Judge model:** `system.ai.claude-haiku-5-5` via `/ai-gateway/anthropic/v1/messages` takes about 0.8–1.1 s warm and needs `Authorization: Bearer` (`x-api-key` gets 401). `ai_decide` accepts a 64 KiB named STRING parameter (3.0 s warm).
- **Judge model thinks by default (verified 2026-12-21, #250):** `system.ai.claude-haiku-5-5` often adds a `thinking` block that shares `max_tokens`. At 200 tokens, the verdict was cut off (`stop_reason: max_tokens`) in 6–8 of 10 calls for one ordinary heredoc command, which pf-guard denied as "judge unavailable". The gateway accepts `"thinking": {"type": "disabled"}`: 20/20 verdicts, at most 116 tokens, p50 1.17 s.
- **Worker toolchain (verified 2026-12-21, #250):** the image has `/usr/bin/python3` 3.12.3 but **no pip and no pytest**. Its `uv 0.13.10` is at `/usr/local/bin/uv` (`root 0555`). The root bootstrap installs hash-pinned pytest wheels with that uv, before the privilege drop. Details: `project-knowhow/judge-and-toolchain-250.md`.
- **Thinking replies on `/ai-gateway/mlflow/v1` (verified 2026-12-21, #206):** when a `system.ai` Claude model thinks, `content` is a list of typed parts (`{"type": "reasoning", "summary": [...], ...signature}` then `{"type": "text", "text": ...}`), not a string: in non-streaming `message.content` and in streaming `delta.content` alike. Read only the `text` parts. openai-agents 0.27 rejects the streaming form (`ValidationError` on `ResponseTextDeltaEvent`), so the main agent uses `GatewayChatCompletionsModel` (`backend/codaf/agentbricks/gateway.py`), which keeps only the text; `reasoning_effort: "none"` does not stop the parts and `thinking: {"type": "disabled"}` is a 400. Dropping them is safe: a turn that thought, called tools and then sent `assistant{tool_calls}` back without its reasoning parts got HTTP 200 on every later call. Details: `project-knowhow/one-conversation-206.md`.
- **Resume in a fresh Sandbox (verified 2026-12-19, #191):** restore only the session file and resume by explicit id. Claude: `~/.claude/projects/<slug>/<sid>.jsonl` (slug = the cwd with every non-alphanumeric as `-`), then `claude -p "…" --resume <sid> …` (an explicit id ignores the cwd). Codex 0.178: `$CODEX_HOME/sessions/YYYY/MM/DD/rollout-<ts>-<thread_id>.jsonl` at the same relative path, then `codex exec --json --skip-git-repo-check -s danger-full-access -m <model> -c approval_policy="never" resume <thread_id> "…"` (flags before `resume`; `-s` after it is rejected; never `--last`, which is cwd-scoped and silently starts a new thread). Details: `project-knowhow/approve-resume-191.md`.
- **UC skills and the Skills MCP (verified 2026-12-19, #187):** publish = `POST /api/2.1/unity-catalog/skills?parent=schemas/<c>.<s>&skill_id=<id>`, then `PUT /api/2.0/fs/files/Skills/<c>/<s>/<id>/<path>` (unset `overwrite` replaces), then `POST .../skills/<c>.<s>.<id>/finalize` (reads the SKILL.md frontmatter; only finalized skills reach the MCP, in about 0.1 s). The MCP at `<host>/ai-gateway/skills/?schema=<c>.<s>` (trailing slash required) is stateless JSON-RPC, answers protocol `2025-11-25`, and returns tool errors as JSON-RPC `error` on HTTP 200. Its `create/update/delete_skill` tools only print CLI commands. Default catalog: `GET /api/2.0/settings/types/default_namespace_ws/names/default`. Details: `project-knowhow/skills-mcp-187.md`.
- **Omnigent host in a Sandbox (verified 2026-12-21, #199):** `omnigent host --server https://<ws>/api/2.0/omnigent?o=<wsid> --non-interactive --no-open` with `OMNIGENT_HOST_ID` (uuid4 hex) and `OMNIGENT_HOST_NAME` registers on the Sandbox's own DEFAULT credential in 5–10 s, with no bearer file. It survives the 30-minute token rotation and a forced tunnel reconnect. Run `ug upgrade` before `prepare_worker`, because ucode writes root managed settings through `sudo`.
  - Every Omnigent API call needs `X-Databricks-Org-Id: <wsid>` **and** `X-Databricks-Omnigent-Slice-Key: <host_id>`; without them it gets 400 `wrong_replica`.
  - On 9cefok, `w.get_workspace_id()` is **not** the `?o=` id.
  - claude-native `initial_items` are seed-only. Send the task with `POST /v1/sessions/<id>/events` once `runner_online` is true.
  - The session URL is `https://<ws>/omnigent/c/<id>?o=<wsid>`. There is no Sandbox UI link that can be confirmed.
  - Set `OMNIGENT_CLAUDE_PATH` to the root claude launcher (`/opt/partyfact/bin/claude`, #217). The pin picks the binary, but Omnigent still puts an agent-writable `/tmp/omnigent-terminal-*/clipboard-bin` first on claude's PATH (seen live with the pin set), so the launcher resets PATH to root-only dirs before it `exec`s the raw claude.
  - **Keep `allowManagedHooksOnly: true`.** Dropping it lets an agent-planted PreToolUse hook rewrite a call through `updatedInput` after pf-guard approved it. It works through `~/.claude/settings.json` (mid-session too; `--setting-sources=` closes that) and through Omnigent's reused, agent-writable per-runner `--plugin-dir` (`hooks/hooks.json`, after a claude relaunch; not closed by `--setting-sources=`).
  - With it kept, claude-native sessions still run (turns, running → idle, relaunch), but Omnigent records no chat items or usage: only the terminal view.
  - `permissions.deny: ["mcp__omnigent"]` hides the Omnigent MCP tools. The Sandbox token can still reach the Omnigent REST API.
  - **Real runs (verified 2026-12-21, #217):** the wrapper inside the Sandbox does everything on the Sandbox's own DEFAULT token: `POST /v1/sessions`, `/events` messages and the owner-only `stop_session`. No owner token enters the Sandbox. The owner's token confirms a session's `host_id` with `GET /v1/sessions/<id>`. A hello-world run (create, `ug upgrade`, hardening, host, session, turn, bundle, delete) takes 59–76 s. The session web URL answers a bearer client with 303 to `/login.html` (it needs a browser sign-in) and matches Omnigent's own `conversation_url`.
  - Details: `project-knowhow/omni-sandbox-spike.md` and `project-knowhow/omni-worker-217.md`.
