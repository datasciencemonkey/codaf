# CoDAF (CoDA Factory) — Design Specification (v4)

> **Superseded in part (2026-12-18).** The product is now **PartyFact**, specified in [`2026-12-18-partyfact-design.md`](2026-12-18-partyfact-design.md). Where the two conflict, **PartyFact wins**. Superseded areas: the in-app browser terminal / `xterm.js` (now behind a flag, OFF), passkeys / WebAuthn step-up (dropped), `ug configure` and the `ug` agent setup mode (workers run raw agents in Sandboxes), the Night Owl plugin (replaced by the in-app "Sign in with secure code" button), the CLI-based Sandbox adapter (now SDK), the `user_authorization` scope list (see PartyFact §11), and the `in_app` worktree execution target (removed in #205: every run goes to a Sandbox; PartyFact §12). Everything else here still stands.

**Date:** 2026-12-13  
**Repository:** `datasciencemonkey/codaf`  
**Reference App:** `databrickslabs/coding-agents-databricks-apps` (CoDA)  
**Source Draft:** `.human_docs/CoDAF_design_spec_v1.pdf` (hardened through Genie One / CLI v1.31.0 verification and three Opus cross-model architecture reviews)

**Status conventions:**
- **Decided:** Build as written; changing requires owner agreement.
- **Assumed:** Design depends on this; mapped to a Phase 0 spike (`S1`–`S9`). If a spike fails, stop and escalate rather than working around it silently.
- **Open:** Not yet settled (`O1`–`O6`); built behind an adapter so the recommended answer can change without a rewrite.

**Terminology:**
- **Industry:** One developer's single-user CoDAF Databricks App instance (owning one Databricks owner identity, one in-memory GitHub session, and one set of Factories).
- **Factory:** One versioned project configuration inside an Industry (intent, repo/branch, skills, `mcp_services`, execution target, caps).
- **Ticket:** One GitHub issue (source of truth in GitHub).
- **Run:** One isolated execution attempt against a Ticket on a Sandbox *(the `in_app` worktree target was removed in #205)*.

---

## 1. Intent and the Why

Databricks customers and AI practitioners want an **Arca-like, long-running personal AI workstation running on Databricks Apps** — eventually installable cleanly from the **Databricks Marketplace** — where one unified control plane handles both **coding** and **non-coding** work across projects and learns human-confirmed preferences over time.

Two platform gaps block that workflow today:
1. **The 24-hour ceiling:** U2M device-code sessions and individual Databricks Sandboxes cap at 24 hours, cutting off unattended multi-day work and persistent Omnigent compute when a developer steps away.
2. **Custom plumbing & fragmented surfaces:** CoDA proved running coding agents inside a Databricks App, but relies on 10+ hand-rolled agent setup scripts (`setup_claude.py`, `setup_codex.py`, `gateway_models.py`, etc.), defaults to PATs (which Marketplace Apps prohibit), only serves terminal coding, and lacks a cross-project control plane or shared preference store.

**CoDAF** rebuilds CoDA on **Databricks-native tooling** (`databricks` CLI `>= 1.31.0`, `ug` where supported, Databricks Sandbox, Lakebase Postgres, Genie One MCP, DABs) as a single-user Databricks App that:
- Ships **Marketplace-clean by default** (OBO interactive + Device-Code U2M offline, zero PATs; optional **Night Owl** mode — device-code refresh-token rotation that keeps terminal CLIs and agents running unattended until the 24 h device-code session cap, zero PATs — lives in a **separate top-level plugin package `extras/codaf_night_owl/`** excluded from the Marketplace DAB target via `sync.exclude` and audited in GitHub Actions CI from Issue #1 onward). *(Night Owl and `extras/` were removed in #160; secure-code sign-in, PartyFact §6.2, replaces it.)*
- Provides **one unified entry point** across projects with an explicit user mode switch: **Coding tasks** go through ticket drafting, WebAuthn-verified human approval, a deterministic 6-check Gate, and isolated execution (Databricks Sandbox; the trusted `in_app` worktree was removed in #205) with hardened zero-trust git-bundle PR publishing via **in-process GitHub REST + Git Data APIs**; **Non-coding tasks** route to **Genie One MCP** + configured Unity Gateway MCPs and render dynamically via **A2UI v1.0 (`@a2ui/react`)** using a custom restricted catalog.
- **Propagates human-confirmed preferences** across coding and non-coding work without allowing untrusted agents to poison `/global` context.

---

## 2. Goals, Non-Goals, and Anti-Goals

### Goals (MVP — Phase 1)
- **Single-app DAB deployment** at repo root (`databricks.yml`, `app.yaml`, Python `>=3.11,<3.13`, lockfiles referencing public registries only, checksum-verified tool provisioning, GitHub Actions CI from Issue #1, README prerequisite checklist).
- **Default-deny, enforceable security boundaries:** Default-deny WebAuthn step-up on ALL mutating TCP routes & WS upgrades (with a tested route-audit exemption list), rejection of ALL local interface peer IPs on the TCP listener, **100% in-process GitHub REST + Git Data API** (zero `GH_TOKEN` in subprocess `/proc/<pid>/environ`, zero `workflow` scope), separate 6-route Path A ASGI app on a pre-bound `0600` Unix socket inside a `0700` dir, and hardened `BundleChecker`.
- **Native CLI-first bootstrap:** `databricks >= 1.31.0` and `ug` behind `AgentSetupAdapter` with a designed zero-PAT default path alongside `ug` mode.
- **Single-schema Lakebase Postgres operational board** (`codaf` schema; tested against real embedded Postgres via `pgserver==0.1.4` dev-only on Python `3.11`/`3.12`) with single-row `codaf.leader` epoch fencing, dedicated-connection advisory locks, explicit App-SP-only DML grant model (verified in Spike S8), and idempotent PR publishing.
- **Vertical-slice, spike-gated delivery:** Build all spike-independent Phase 1A issues locally (with clean `CredentialBroker`, `LeaderLease`, and `WebAuthnCredentialStore` protocols in #1) while the `9cefok` IP ACL is closed; run Phase 0 Spikes (`S1`–`S9`) before implementing spike-gated Phase 1B issues.

### Non-Goals for MVP (Phase 1)
- Multi-user / shared-team app instances (every operational row carries `team_id`, `launched_by`, and `factory_id`).
- Non-GitHub issue trackers (Jira, Linear) or Omnigent-managed sandboxes (Path B).
- Exposing an Apps-hosted MCP server to Genie One.
- Per-factory Lakebase projects or per-factory Postgres schemas.
- Agent Bricks Managed Memory Beta (deferred to Phase 2; MVP uses `codaf.preferences`). *(Superseded: PartyFact §5 adopts Agent Bricks memory and runtime for the main agent.)*
- Automated CI-failure/review follow-up loops, custom Sandbox container images + serverless egress policies, GitHub App bot PR authoring, and MLflow/OTEL trace pipelines (**Phase 2**). *(Tracing is in scope for PartyFact v1, §9.4.)*

### Anti-Goals (Failure Conditions)
- Shipping Night Owl plugin code inside the Marketplace build artifact (enforced by `.github/workflows/ci.yml` + `scripts/audit_marketplace_build.py` from Issue #1 onward).
- Writing a GitHub token to disk, Lakebase, or any subprocess environment (`/proc/<pid>/environ`).
- Allowing unguarded mutating routes on the TCP app or allowing Path A Unix-socket calls to reach privileged routes.
- Allowing unapproved or agent-authored text to activate preferences or bypass human ticket approval.
- Treating agent prose as run state, or rendering stock A2UI `basicCatalog` / raw HTML / remote images.

---

## 3. Trust Domains & Honest Security Model *(Decided, with Spikes S7–S9)*

| Trust Domain | Principal / Identity | Can Reach | Security Controls & Honest Boundaries |
|---|---|---|---|
| **1. Owner Browser (`owner_browser`)** | App owner verified via Apps proxy `X-Forwarded-User` (stable ID) **+** `X-Forwarded-Access-Token` verified against workspace JWKS *(S7)* | All UI & API routes; all mutating HTTP methods & WS upgrades | **Local-interface rejection:** TCP listener enumerates **all local network interface IPs** at startup (normalizing IPv4-mapped IPv6 `::ffff:x.x.x.x`) and rejects peers matching any local interface IP in prod (switching to a positive Apps-proxy source-range allowlist once S7 discovers it; *honest fallback:* if S7 shows the proxy runs as a sidecar in the same network namespace, peer IP gives no separation and **default-deny WebAuthn** is the primary control). Strict `Origin` validation on all WS upgrades & mutating HTTP + HMAC-bound `X-CoDAF-CSRF` header (issued via `GET /api/me`). **Default-deny WebAuthn step-up:** EVERY mutating HTTP method (`POST`/`PUT`/`PATCH`/`DELETE`) and WS upgrade on the TCP app requires a single-use WebAuthn assertion (user verification `UV` required, challenge TTL `<= 120s`, bound to `(method, path, sha256(body))`, RP ID = app hostname, sign-count regression check, TOFU first-key registration only when 0 credentials exist & dev mode off; adding subsequent keys requires an existing key; recovery resets via owner DB/re-deploy runbook). Non-privileged exemptions live in an explicit allowlist enforced by an automated route-audit test in #1 (`draft_preview`, `quarantined_pref_suggestion`, non-privileged `a2ui/event`, `github/device-flow/poll`, WebAuthn challenge/registration). Dev bypass allowed ONLY when `CODAF_DEV_MODE=true` |
| **2. CoDAF App Process (Dual-Listener ASGI)** | Single Python process (`codaf.server`), App SP (`DATABRICKS_CLIENT_ID`/`SECRET`) | App SP → Lakebase `codaf.*` ONLY; In-memory `gh` token → **in-process `httpx` GitHub REST + Git Data API ONLY**; Single-refresh Databricks broker | `prctl(PR_SET_DUMPABLE, 0)` at startup *(S9 verifies non-root UID)*. Runs two `uvicorn.Server` instances on one asyncio loop with `capture_signals` overridden as no-op and one shared signal handler; worker runs outside both apps' lifespans. Main TCP app binds `0.0.0.0:$DATABRICKS_APP_PORT`; separate **6-route Path A ASGI app** binds a pre-bound Unix socket in a `0700` dir created with umask `077` (`sockets=[sock]`, preventing uvicorn's `0666` chmod; *honest note:* `0600` adds nothing against same-UID co-tenants — the real protection is that privileged routes do not exist on the Path A ASGI app and `X-Forwarded-*` headers are stripped). **Does not** auto-merge PRs (in-memory token technically can; human merge discipline + Phase 2 GitHub App bot enforce separation) |
| **3. Owner-Equivalent Agents (Sandbox `DEFAULT`, Browser PTY, `in_app` Worktrees, Opt-In Omnigent Host)** | Same Linux UID (in-container) OR developer's Databricks `DEFAULT` U2M identity (Sandbox) | **Honest boundaries:** (a) Same-UID co-tenants (`in_app`, PTY, opt-in Omnigent) share the OS trust domain with the app process (and if app source/site-packages are writable by runtime UID per S9, a hostile co-tenant could tamper & restart to capture the next GitHub login; running `gh auth login` manually in the PTY would also write `hosts.yml`). Therefore `in_app` was strictly trusted-only (cap 2; removed in #205) and Omnigent host is **opt-in / off by default**. (b) A Sandbox holding the developer's `DEFAULT` Databricks token is **owner-equivalent toward Databricks** unless Spike S7 confirms a least-privilege **agent service principal** can run Sandboxes | **Layered defense:** (1) GitHub token lives strictly in FastAPI memory and runs 100% in-process via `httpx` (zero `GH_TOKEN` in subprocess `/proc/<pid>/environ`, zero disk/Lakebase writes) — so Sandboxes have **zero GitHub credentials**. (2) Default-deny WebAuthn step-up blocks a prompt-injected Sandbox from calling CoDAF mutating routes (`approve`, `factories`, `preferences`, `setup`, `terminal`, `Night Owl`) using its owner bearer token. (3) **Explicit Postgres grant model (Spike S8):** App SP owns `codaf.*` and is the ONLY principal with DML on `codaf.*`. *Honest caveat:* WebAuthn credentials (`codaf.webauthn_credentials`) and approvals (`codaf.tickets.approved_by`) are only as strong as S8 — if Lakebase `databricks_superuser` cannot be revoked from the developer role, a Sandbox holding the developer identity could still write `codaf.*` directly until S7's least-privilege agent SP separates Sandbox identity. (4) Cross-run workspace folder tampering (`/Workspace/Users/<dev>/codaf/runs/`) is mitigated by `result.json` carrying `bundle_sha256` (echoed on stdout), `BundleChecker` lineage/path/secret verification, and human PR review |
| **4. GitHub Actions CI Runners** | Repo `GITHUB_TOKEN` + repo/env secrets | Runs workflows on pushed PR branches | `BundleChecker` denies (case-insensitively) `.github/**`, `CODEOWNERS`, `docs/CODEOWNERS`, `.gitmodules`, `.gitattributes`, `.pre-commit-config.yaml`, `.devcontainer/**`, `.vscode/**`, `.husky/**`, symlinks, submodules, and LFS pointers. GitHub OAuth token **omits `workflow` scope** (GitHub refuses `.github/workflows/**` writes server-side). **README CI prerequisites (mandatory):** because same-repo branch PR workflows DO receive repo secrets and execute agent-edited build/test scripts (`conftest.py`, `package.json`, `Makefile`), factory repos MUST have **read-only default `GITHUB_TOKEN`**, **ZERO repo- or org-level secrets reachable by branch `pull_request`, `push` (non-default branches), `pull_request_target`, or `workflow_run` workflows**, no untrusted self-hosted runners, and deployment secrets gated behind **GitHub Environments with required human reviewers** |

### Why All GitHub Operations Run In-Process (`httpx`) *(Decided)*
- Passing `GH_TOKEN` to `gh` or `git` subprocesses exposes `/proc/<pid>/environ` after `execve` (which resets dumpable to `1`) and risks writing `~/.config/gh/hosts.yml`.
- **MVP (`Decided`):** `GitHubTokenVault` runs the GitHub device flow in-process via `httpx` (supporting GitHub App user-to-server device tokens with fine-grained repo access, 8h expiry, and zero `workflows` permission where configured, or classic OAuth device flow excluding `workflow` scope) and executes ALL GitHub REST + **Git Data API** operations in-process (uploading only changed blobs against parent `base_tree`, squashing or replaying verified commits with normalized owner author/committer metadata, checking open PRs for idempotency, and routing repos requiring signed commits cleanly to `needs_human` with an actionable message). Zero subprocesses ever receive `GH_TOKEN`.

---

## 4. Credential Matrix, Auth State Machine & Build-Time Night Owl Separation *(Decided)*

### 4.1 Operation → Identity Matrix

| Operation | Principal / Identity | Works in `INTERACTIVE_OBO_ONLY`? | Notes |
|---|---|---|---|
| UI reads, Factory/Preference reads, Attention Queue view | `owner_browser` (Apps proxy + JWKS) + App SP (Lakebase) | Yes | `user_api_scopes` (v1, per PartyFact §11): `ai-gateway`, `genie`, `sandbox`, `workspace.workspace`, `files`, `sql` (+`vector-search` only if that MCP ships). `unity-catalog` and `all-apis` are not valid app scopes |
| All mutating TCP routes & Terminal WS (except explicit tested allowlist) | `owner_browser` **+ Default-Deny WebAuthn step-up** (+ `Origin` & HMAC `X-CoDAF-CSRF`) | Yes | Single-use challenge TTL `<= 120s`, `UV`, bound to `(method, path, body_hash)` |
| Non-coding A2UI turns (Genie One MCP & configured UC MCPs) | `owner_browser` OBO token (`x-forwarded-access-token`) — *Assumed (S1)* | Yes | Explicit **read-only tool allowlist** (`genie_ask`, `genie_poll_response`, `genie_get_query_result`, `genie_cancel_response`, `view_ask`, plus configured read tools). Any non-allowlisted write tool creates an Attention Queue approval bound to **SHA-256 of `(tool_name, canonical_args)`** and executes strictly inside the approving WebAuthn-verified `owner_browser` request's **fresh OBO context** |
| LLM Orchestrator turns (ticket drafting, A2UI synthesis, Genie summarization) | `LLMClient` → Unity Gateway via OBO (interactive) or `CredentialBroker` (background) | Yes (interactive) | Tracks token/cost telemetry; mock provider for tests |
| Background worker, Databricks Sandbox lifecycle, Workspace run-folder download | **`CredentialBroker`** (DB-serialized single refresh owner) or optional `extras/codaf_night_owl` plugin | No (pauses background launches cleanly) | Runs OIDC device-code flow directly via `httpx` (never writing plaintext `~/.databricks/token-cache.json`); serializes refreshes via `SELECT ... FOR UPDATE` + monotonic `version` on `codaf.credentials`; persists encrypted blob (carrying `key_id` for `CODAF_CRED_KEY` rotation) BEFORE returning access token; retains rotated token in memory + retries DB write on transient DB failure; on `invalid_grant`, re-reads `codaf.credentials` with backoff before transitioning to `PAUSED_AUTH`. Short-lived access token handed to CLI subprocesses (`sandbox create`) and `in_app` harnesses via ephemeral `apiKeyHelper` script (`in_app` and its scoped token removed in #205) *(Superseded: PartyFact §6.4 background identity matrix.)* |
| GitHub issue sync, branch push, PR create | **In-memory `GitHubTokenVault`** (100% in-process `httpx` REST + Git Data API; no `workflow` scope) | Yes (once device-flow authenticated in session) | Supports `github.com` or `GH_HOST` |
| Path A `codaf` CLI / Omnigent skill calls | `loopback_cli` over pre-bound `0600` Unix socket → dedicated **6-route Path A ASGI app** | **Read-only (`factories list`, `runs status`, `runs follow`) only**; `draft_tickets`, `ask_non_code`, `request_launch` require active `CredentialBroker` (return `503 auth_required` in `INTERACTIVE_OBO_ONLY` since Path A has no browser OBO token!) | Exposes ONLY 6 non-privileged routes (`list_factories`, `draft_tickets`, `request_launch`, `run_status`, `follow_run`, `ask_non_code`). `runs/{id}/input`, `/prefer`, approvals, Night Owl, credentials, and terminal do NOT exist on this ASGI app |

### 4.2 Auth State Machine & Real Build-Time Night Owl Separation *(Decided)*

Global auth states: `UNAUTHENTICATED` → `INTERACTIVE_OBO_ONLY` | `RUNNING` → `EXPIRING_SOON` → `PAUSED_AUTH` (the optional `extras/codaf_night_owl` plugin adds no global state: it is a terminal bearer mode with its own `off` / `enabling` / `active` / `paused_auth` states, and pauses for one re-login at the 24 h device-code session cap).

- **Warning threshold:** Fires `EXPIRING_SOON` at **`T - (max_enabled_factory_wall_clock_limit + 2h)`** (e.g. T-6h for 4h limit).
- **Runway check:** Evaluated per-factory in **Gate Check #6** (`broker.remaining_ttl >= factory.wall_clock_limit`), NOT a global auth state. *(Superseded: PartyFact §6.4 defines Gate #6 for signed-in and signed-out runs.)*
- **At expiry (`PAUSED_AUTH`):** In-flight Sandboxes continue on their own 24h credential; in-flight `in_app` runs finish current turn or transition to `paused_auth` *(`in_app` removed in #205)*; **stall detection is suspended during `PAUSED_AUTH`**.
- **Night Owl build-time exclusion *(Decided)*:** Lives strictly in a **separate top-level package `extras/codaf_night_owl/`** (with its own `pyproject.toml`, discovered ONLY via Python `entry_points` group `codaf.auth_plugins` when installed in dev environments). The Marketplace DAB target excludes `extras/**` via `sync.exclude` (and Spike S9 verifies Marketplace packaging format — if Marketplace consumes a git repo directly rather than DAB sync, maintain a clean release branch/tag with `extras/` stripped). `.github/workflows/ci.yml` + `scripts/audit_marketplace_build.py` run from **Issue #1 onward** and fail if any Night Owl plugin or PAT-minting code appears in the Marketplace artifact. A dev deploy loads it with `build_variant=dev`, `auth_plugin_paths=extras/codaf_night_owl`, `enable_offline_oauth=true` and `oauth_client_id=<custom OAuth app>`; that app needs device-code authorization enabled by Databricks support and the scopes `model-serving ai-gateway genie files offline_access`. *(Superseded by PartyFact §6: device code uses the public `databricks-cli` client with `all-apis offline_access`, no custom OAuth app; a workspace admin enables it under Workspace settings → Previews → Device code authorization; it moves into core as the "Sign in with secure code" button. Night Owl, `extras/codaf_night_owl/` and `codaf.auth_plugins` were removed in #160.)*

### 4.3 Native Bootstrap, DAB Root Layout & Public Lockfiles *(Decided)*

- **DAB layout at repo root:** `databricks.yml` and `app.yaml` live at the **repo root** (Databricks Apps source root must contain `app.yaml` and `backend/`). `sync.include` explicitly includes `frontend/dist/**` (since `frontend/dist/` is gitignored), while `sync.exclude` excludes `extras/**`, `tests/**`, `frontend/src/**`, `frontend/node_modules/**`, `.venv/**`.
- **Toolchain pins:** Python `>=3.11,<3.13` (matching verified `pgserver==0.1.4` cp311/cp312 x86_64 wheels; keep `pgserver` strictly in `[dependency-groups] dev`), Databricks CLI `>= 1.31.0`.
- **Public lockfiles:** Never commit internal `pypi-proxy.cloud.databricks.com` or `npm-proxy.cloud.databricks.com` URLs into `uv.lock` or `package-lock.json` (pass internal mirrors strictly via `UV_DEFAULT_INDEX` / local `.npmrc` at install time; export hash-pinned `requirements.txt` if Databricks Apps runtime requires it per S9).
- **`AgentSetupAdapter`:** Supports (1) **Zero-PAT Default** (broker OAuth token via ephemeral `apiKeyHelper` for `in_app` (removed in #205), or Sandbox built-in AI Gateway auto-config) and (2) **`ug` Mode** (`ug configure`/`mcp`/`skills`/`usage` when interactive OAuth or dev-variant Night Owl plugin is active). *Removed in #200: nothing called it; the Browser Terminal configures `ug` itself (`codaf.terminal.ug_wiring`).*

---

## 5. Architecture & Core Subsystems

### 5.1 Approaches Considered *(Decided: Approach 1)*

| Approach | Summary | Trade-offs | Verdict |
|---|---|---|---|
| **1. Clean FastAPI + React / A2UI v1.0, Native CLI-First** | Single root-DAB Databricks App: single-process dual-listener ASGI (`codaf.server`), React/TS SPA with `@a2ui/react@0.17.0` custom catalog & `xterm.js`, single `codaf` Postgres schema, in-process `httpx` GitHub REST + Git Data API, native `databricks`/`ug`. | Cleanest Marketplace package, real security boundaries, async SSE + PTY fit, zero 106KB Flask debt. | **Selected** |
| **2. Fork CoDA Flask + SocketIO Monolith** | Strip `setup_*.py` from CoDA and bolt Lakebase, Sandbox, A2UI onto `app.py`. | Terminal works Day 1, but fights async SSE, A2UI, dual listeners, and Marketplace exclusion. | Rejected |
| **3. Split AppKit (Node/React) + Python Compute App** | Two deployed Databricks Apps. | Doubles install footprint and auth complexity. | Rejected |

### 5.2 Single-Schema Database Model, Single-Row Leader Fencing & Complete Run State Machine *(Decided)*

**Single `codaf` Postgres schema** (Lakebase Postgres in prod; real embedded Postgres via `pgserver==0.1.4` dev-only on Python `3.11`/`3.12` in tests; migrations run under an advisory lock). Every operational row carries `team_id`, `launched_by`, and `factory_id`:

- `codaf.leader` (`id INT PRIMARY KEY CHECK (id = 1), epoch BIGINT NOT NULL DEFAULT 0, holder TEXT, renewed_at TIMESTAMPTZ`) — **single authoritative fencing row**.
- `codaf.factories` (`factory_id PK, team_id, launched_by, owner, name, config JSONB, config_version, created_at, updated_at`) — 5 required fields: `intent`, `repo` + `default_branch`, `skills`, `mcp_services` (`list[str]`, default `["system.ai.genie_one_mcp"]`; stored, but no worker loads it since #259, `project-knowhow/omni-skills-259.md`), `execution_target` (`sandbox`; `in_app` was removed in #205 and `POST /api/factories` refuses it with 422).
- `codaf.intake` (`intake_id BIGSERIAL PK, team_id, launched_by, factory_id, source, body, state, created_at, claimed_at, resolved_at`) — claimed via `SELECT ... FOR UPDATE SKIP LOCKED`.
- `codaf.tickets` (`(factory_id, issue_number) PK, team_id, launched_by, title, body_hash, depends_on INT[], paths TEXT[], gate_state, approved_by, approved_at, approved_body_hash, approved_paths TEXT[], approved_depends_on INT[], est_usd, updated_at`) — mirror; GitHub always wins; approval bound to exact `body_hash` + `paths` + `depends_on` (prevents approval TOCTOU!).
- `codaf.runs` (`run_id PK, team_id, launched_by, factory_id, issue_number, attempt, parent_run_id, target, sandbox_name, command_id, session_id, base_sha, bundle_sha256, run_folder, harness, state, fencing_epoch BIGINT DEFAULT 0, exit_code, bundle_check JSONB, pr_url, pr_number, ci_state, usd_spent, summary, last_event_at, started_at, ended_at, sandbox_deleted_at`)
- `codaf.events` (`event_id BIGSERIAL PK, at, team_id, launched_by, factory_id, run_id, source, type, data JSONB`) — append-only (`source IN ('github','sandbox','run_folder','worker','human')`).
- `codaf.messages` (`msg_id BIGSERIAL PK, team_id, launched_by, factory_id, run_id, direction, body, at, answered_at`)
- `codaf.credentials` (`key PK, key_id TEXT NOT NULL, ciphertext BYTEA, version BIGINT NOT NULL DEFAULT 1, updated_at`) — Databricks token cache ONLY (rejects GitHub keys).
- `codaf.heartbeat` (`worker_id PK, fencing_epoch BIGINT, at, signin_expires_at, auth_state`)
- `codaf.preferences` (`pref_id PK, team_id, owner, scope ['factory'|'global'], factory_id NULL, pref_key, value_text VARCHAR(200), raw_signal TEXT, status ['quarantined'|'active'|'superseded'], source_type, source_ref, created_by, expires_at NULL, created_at, updated_at`) — with **partial unique index** `CREATE UNIQUE INDEX uq_codaf_prefs_active ON codaf.preferences (scope, factory_id, pref_key) NULLS NOT DISTINCT WHERE status = 'active'` so quarantined suggestions coexist cleanly with active rows, and activating/promoting atomically marks any prior colliding active row `superseded` inside one transaction!
- `codaf.webauthn_credentials` (`cred_id PK, owner_user, public_key BYTEA, sign_count BIGINT NOT NULL DEFAULT 0, created_at`)

**Real Leader Fencing & Idempotency:**
- Worker (`0x434F44410001`) and optional Omnigent supervisor (`0x434F44410002`) each hold a session advisory lock on a **dedicated direct (non-pooled) Postgres connection** (verified in S8).
- Upon acquiring worker lock: `UPDATE codaf.leader SET epoch = epoch + 1, holder = $worker_id, renewed_at = NOW() WHERE id = 1 RETURNING epoch`.
- Every run transition joins on `codaf.leader` so a deposed leader is **immediately fenced on every row** (even untouched rows!):
  ```sql
  UPDATE codaf.runs r
  SET state = $new, fencing_epoch = $epoch
  FROM codaf.leader l
  WHERE r.run_id = $id AND r.state = $expected AND l.id = 1 AND l.epoch = $epoch
  ```
- If the dedicated advisory-lock connection drops, the worker **immediately halts all writes and side effects** until re-acquired.
- Deterministic sandbox naming `sandbox_name = f"codaf-{run_id}"`; idempotent PR lookup by branch before creating PR.

**Complete Run State Transition Table:**

| From | To | Observable Trigger |
|---|---|---|
| `queued` | `dispatched` | All 6 Gate checks pass (including TOCTOU `body_hash` re-check) + target provisioned |
| `dispatched` | `running` | Wrapper started & handle recorded |
| `running` | `awaiting_input` | Wrapper exits sentinel `42` AND `input_request.json` (+ session snapshot + `wip.bundle`) written to run folder |
| `awaiting_input` | `running` | WebAuthn-verified `owner_browser` submits answer → worker launches fresh target from snapshot + `wip.bundle` (`claude -p --resume`) *(PartyFact §12: authenticated `owner_browser`, no WebAuthn.)* |
| `awaiting_input` | `needs_human` | Input wait timeout (`input_timeout`, default 2h) exceeded without response |
| `running` | `paused_auth` | Databricks auth expires while `in_app` run active (stall detection suspended) *(`in_app` removed in #205)* |
| `paused_auth` | `running` / `publishing` | Owner re-authenticates (Databricks broker or in-memory GitHub session restored) |
| `running` | `publishing` | `result.json` (written LAST, status=`ok`, carrying `bundle_sha256` & `bundle_bytes`) AND `result.bundle` verified matching `bundle_sha256` |
| `publishing` | `in_review` | `BundleChecker` passes + in-process Git Data API push + PR created (or existing PR found) + sandbox deleted |
| `publishing` | `paused_auth` | In-memory GitHub session absent or Databricks auth expired during publish |
| `publishing` | `needs_human` | `BundleChecker` fails, repo requires signed commits, or permanent GitHub API rejection |
| `publishing` | `failed` | Exhausted transient network/API retries during push/PR creation |
| `in_review` | `done` | GitHub API reports PR **merged** (branch deletion is best-effort cleanup, never blocks `done`) |
| `in_review` | `closed_unmerged` | GitHub API reports PR closed without merge or issue closed `not_planned` |
| `running` | `needs_human` | Stall window exceeded (only while NOT in `PAUSED_AUTH`) or policy block |
| `queued` / `dispatched` / `running` | `failed` | Non-zero exit (not `42`), sandbox disappeared/stopped, wall-clock timeout, or app restart during `in_app` run (that recovery went with `in_app` in #205; since #205 a queued run that still names `in_app` fails with a re-save-as-`sandbox` message) |
| `needs_human` / `failed` | `queued` | WebAuthn-verified `owner_browser` clicks Retry → new run (`attempt + 1`, `parent_run_id`) |
| Any non-terminal (incl. `needs_human`) | `cancelled` | WebAuthn-verified `owner_browser` clicks Cancel/Abandon → kills command & deletes target |

### 5.3 Deterministic 6-Check Gate & Hardened `BundleChecker` *(Decided)*

**6-Check Gate (strict order):**
1. **Human Approval (TOCTOU-safe):** `tickets.approved_by` MUST be set via WebAuthn-verified `owner_browser`, AND the ticket's live GitHub `body_hash`, `paths`, and `depends_on` MUST still match `(approved_body_hash, approved_paths, approved_depends_on)`. If the issue was edited after approval, re-approval is required. *(Superseded in part: "WebAuthn-verified" becomes an authenticated `owner_browser` request, PartyFact §12; the TOCTOU checks stand.)*
2. **Dependencies:** All `Depends on: #N` issues closed with `state_reason == "completed"` OR merged PR.
3. **File Overlap:** Normalized POSIX prefix/fnmatch intersection; explicit `shared_manifests` policy (`pyproject.toml`, `uv.lock`, `frontend/package.json`, `package-lock.json`, `tests/conftest.py`, serialized by default).
4. **Concurrency:** Below `factory.max_concurrency` and `industry.max_concurrency` (default 10). *(The hard cap of 2 `in_app` runs went with the `in_app` target, #205.)*
5. **Spend Cap:** `estimated_usd + today_spend <= daily_cap` (defaults: `$5`/ticket, `$25`/day factory soft cap, `$50`/day industry cap). Hard cap enforced by Unity Gateway user budgets (verified block vs alert in S5/S6).
6. **Auth Runway:** `broker.remaining_ttl >= factory.wall_clock_limit` (default `4h`, strictly `< 24h`). *(Superseded: PartyFact §6.4.)*

**Hardened Zero-Trust `BundleChecker`:**
- Runs git with `GIT_CONFIG_GLOBAL=/dev/null`, `GIT_CONFIG_NOSYSTEM=1`, temp `HOME`, `-c transfer.fsckObjects=true`, `-c core.hooksPath=/dev/null` into a **bare quarantine repo** (zero working-tree checkout).
- Verifies bundle prerequisites equal `run.base_sha` and verifies `sha256(result.bundle) == result.json.bundle_sha256`.
- Inspects every commit in `base_sha..head` via `git diff-tree --raw --numstat`, matching deny-list **case-insensitively**: denies `.github/**`, `CODEOWNERS`, `docs/CODEOWNERS`, `.gitmodules`, `.gitattributes`, `.pre-commit-config.yaml`, `.devcontainer/**`, `.vscode/**`, `.husky/**`, symlinks (`120000`), submodules (`160000`), LFS pointers, and unauthorized executable flips.
- Enforces `ticket.paths ∩ factory.allowed_paths`, `max_file_bytes` (`1 MB`), `max_bundle_bytes` (S6), and secret-scans **every commit diff** in `base_sha..head`.

### 5.4 Sandbox Execution Contract & Session-Snapshot Resume *(Decided, with Spikes S5/S6)*

- **Foreground wrapper (`codaf_wrapper.py`):** Runs in foreground, launches harness inside named `tmux`, tails `events.jsonl` to stdout, enforces `wall_clock_limit`, creates `result.bundle`, computes `bundle_sha256` + `bundle_bytes`, writes `result.json` **LAST** (atomic primary completion signal, also echoing `bundle_sha256` on stdout), and exits with harness's real exit code.
- **Session-snapshot `ask_human` resume (Claude-only MVP):** `ask_human` hook writes `input_request.json` + Claude session snapshot + `wip.bundle` and exits sentinel `42`, allowing immediate Sandbox teardown. When `owner_browser` answers in Attention Queue (rendered strictly as plain unformatted text inside an **"Untrusted Agent Question"** banner), worker spawns a fresh target hydrated from snapshot + `wip.bundle` and runs `claude -p --resume <session_id>`. Issue #6 includes a **local smoke test against the real `claude` CLI** verifying snapshot portability, `--resume` across `tool_use`, and exit code `42`. *(Extended: PartyFact §9.5 adds Codex resume and hook-denial approvals.)*
- **`in_app` token refresh** *(removed in #205 with the `in_app` target)*: `InAppWorktreeTarget` supplied an ephemeral `apiKeyHelper` script reading short-lived access tokens from `CredentialBroker` so 4-hour runs refresh cleanly past 1h without exposing refresh tokens.
- **Retention & compute budget:** Prune Workspace run folders > 14 days; app container (`2 vCPU / 6 GB`): max 2 PTYs (+ max 2 `in_app` worktrees until #205), 1 GB scratch cap, cgroup v1/v2 guard (verified in S9).

### 5.5 Explicit Mode Control, Custom-Catalog A2UI v1.0 (`@a2ui/react`) & Safe Preferences *(Decided)*

- **Explicit User Mode Switch:** `Ask Genie (Non-Code)` vs `Plan Coding Task` toggled explicitly by the user.
- **Real A2UI v1.0 (`@a2ui/react@0.17.0` + `@a2ui/web_core`) — Custom Catalog & Security Overrides:**
  - **Canonical custom catalog:** `shared/a2ui-catalog.json` (v1.0 `catalog_definition.json`) is the single canonical source defining CoDAF's custom components (`Container`, `Row`, `Column`, `Card`, `Text`, `Markdown`, `Badge`, `Metric`, `Table`, `CodeBlock`, `DiffPreview`, `Progress`, `Alert`, `Form`, `Input`, `Select`, `CheckBox`, `Button`) and custom host-allowlisted `openUrl` function (`@call: 'openUrl'`). **NEVER register `@a2ui/web_core/catalogs/basic/v1` (`basicCatalog`).** Python validates outbound messages against `agent_to_renderer.json` + `shared/a2ui-catalog.json`; TypeScript Zod definitions parity-test against `shared/a2ui-catalog.json`.
  - **Standard v1.0 messages in CoDAF SSE envelope:** Server streams standard A2UI v1.0 messages (`version: "1.0"`, `createSurface`, `updateComponents`, `updateDataModel`, `{'@path': '/x'}`) wrapped in `{envelope_seq, surface_id, message}` over **SSE-only** (`GET /api/a2ui/stream/{surface_id}` with `Cache-Control: no-cache`, `X-Accel-Buffering: no`, no gzip, `Last-Event-ID` → `envelope_seq` resume, and `: keepalive\n\n` every 20s). Client submits actions via `POST /api/a2ui/event` with `expected_seq`.
  - **Renderer security & CSP:** Custom Markdown disables images & raw HTML; custom `openUrl` allowlists GitHub + configured workspace URL only; `invoke_codaf_action` allowlists safe non-privileged actions (`draft_ticket_preview`, `run_genie_followup`, `save_preference_suggestion` — tagged `source_type='llm_suggested'` storing human prompt as `raw_signal`). Strict HTTP CSP:
    `default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; media-src 'none'; connect-src 'self' wss:; object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'`
    *(`'unsafe-inline'` on `style-src` ONLY is an explicit documented call required by `@a2ui/react/styles` injected `<style>` and `xterm.js` DOM renderer, with `script-src 'self'` strictly locked; verified in Playwright in #8).*
- **Anti-Injection Preference Store (`codaf.preferences`):**
  - Distills strictly from `owner_browser` signals (`/prefer` absent on Path A); suggestions start `quarantined` at `factory` scope (`<= 200` chars + `raw_signal`, verbatim text shown at confirmation); active uniqueness enforced by `UNIQUE NULLS NOT DISTINCT (scope, factory_id, pref_key) WHERE status = 'active'`; global promotion requires WebAuthn-verified `owner_browser`; hard **800-token** injection cap (`tiktoken` `cl100k_base` / fallback `len//4`, preserving active `factory` entries first).

---

## 6. Open Questions & Risk Register

### Open Questions
| # | Question | Status | Recommended Answer |
|---|---|---|---|
| O1 | Unified Control Plane chat/A2UI surface vs separate terminal chat? | **Decided** | Unified Control Plane A2UI workspace (+ opt-in Omnigent chat). |
| O2 | Do Databricks Apps keep a single uvicorn worker alive with zero traffic? | **Assumed (S1)** | Test in S1; heartbeat alert + optional Databricks Job liveness ping if idle containers sleep. |
| O3 | Write actions via Unity Gateway MCPs? | **Decided** | Explicit read-only tool allowlist; non-allowlisted writes require WebAuthn-verified hash-bound approval executing in approving request's fresh OBO context. |
| O4 | Private repo `git bundle` snapshot vs read-only token for huge repos? | **Open (S6)** | `git bundle` snapshot default; measure in S6. |
| O5 | Marketplace policy on 24h device-code refresh tokens, Sandbox PATs & Marketplace packaging format (git repo vs DAB sync)? | **Assumed (S1/S9)** | Verify in S1/S9 + Marketplace review; OBO interactive mode always works with zero PATs. |
| O6 | Can `ug --header` attribute per-factory spend in Unity Gateway usage? | **Open (S5/S6)** | Measure in S5/S6; rely on Unity Gateway user budgets. |

### Key Risks & Mitigations
| Risk | Impact | Mitigation |
|---|---|---|
| Beta platform dependencies | API/region shifts | Phase 0 spikes (`#10`) gate Phase 1B (`#13`, `#14`, `#15`, `#16`); runs need a Sandbox-supported (AWS) region: the `in_app` fallback for other workspaces was removed in #205 |
| `9cefok` IP ACL blocks Arca (`98.83.8.254`) | Live spikes/deploys blocked from Arca until allowlisted | Build all 11 Phase 1A issues (`#1`, `#11`, `#3`, `#4`, `#12`, `#2`, `#5`, `#6`, `#7`, `#8`, `#9`) locally with `pgserver` + bare git repos + Vitest now; run `#10` & Phase 1B revalidation once allowlisted |
| Owner-equivalent Sandbox identity (`DEFAULT` profile) | Sandbox can call App APIs or Lakebase if unmitigated | Default-deny WebAuthn step-up, in-process memory-only GitHub API, App-SP Lakebase grants (`S8`), and Spike `S7` evaluating least-privilege agent SP |
| Solo-repo PR self-approval contradiction | GitHub forbids self-approval on own PRs | README requires CI checks + human merge in MVP; Phase 2 GitHub App bot enables formal approval |

---

## 7. Build Order & Acyclic Issue Decomposition (Spike-Gated)

**Auto-registered routers (`backend/codaf/api/registry.py`)** prevent `app.py` merge conflicts; every PR ships a verifiable slice, passes `.github/workflows/ci.yml` + Marketplace exclusion audit, and commits durable learnings to `project-knowhow/*.md` before opening the PR.

### Phase 0 — Live Verification Spikes (`#10`, label: `[mvp, phase-0-spike]`, blocked on `9cefok` IP ACL)
- **Issue #10 — Spikes `S1`–`S3`, `S5`–`S9`** *(S4 resolved via Genie One on 2026-12-13)*:
  - `S1`: Device-code OAuth `client_id` (`databricks-cli` vs custom app integration), 24h refresh & `invalid_grant` reuse semantics, restart survival, idle App liveness (O2), Sandbox PAT requirement (O5), OBO→Genie One MCP.
  - `S2`/`S3`: `omni host` reconnect across refresh/restart; `follow_run` streaming timeout.
  - `S5`/`S6`: `databricks sandbox create --persistence-enabled=false`, Sandbox credential lifetime when created from a 1h token, `--idle-timeout` scope (per-sandbox vs global), Workspace Files write path from Sandbox, `ug` headless vs Sandbox auto-config, foreground wrapper `connect_command`, whether Unity Gateway budgets block or only alert, `ug --header` spend tags, bundle size limit.
  - `S7`: Apps proxy peer IP / sidecar network namespace behavior, WebAuthn on `*.databricksapps.com` origin, SSE/WS buffering & idle timeout through proxy, JWKS verification of `X-Forwarded-Access-Token`, least-privilege agent SP for Sandboxes.
  - `S8`: Lakebase `codaf.*` grant enforcement against `databricks_superuser`, direct vs pooled connection for advisory locks, App SP token refresh on long-lived connections, scale-to-zero behavior.
  - `S9`: App container Linux UID (non-root check for `prctl`), cgroup v1 vs v2, whether app source & site-packages are writable by runtime UID, user namespaces/bubblewrap, egress to `github.com`/release hosts, executing downloaded binaries, static `tmux` source, `uv.lock` vs `requirements.txt` in Apps runtime, and Marketplace packaging format (git repo vs DAB sync).

### Phase 1A — Buildable Immediately Locally (`[mvp, codaf:planned]`, zero hidden spike deps)
1. **Issue #1 — Root DAB Scaffold, Dual-Listener Trust-Boundary Shell, Default-Deny WebAuthn Backend, `CredentialBroker`/`LeaderLease` Protocols, CI & Marketplace Audit** *(Revalidate post-S7/S8/S9 in #13)*
2. **Issue #11 — Pinned Tool Provisioning (Checksums), `AgentSetupAdapter` (Zero-PAT + `ug`) & README CI/Security Checklist** *(depends on #1; revalidate post-S5/S6/S9 in #13)*
3. **Issue #3 — WebSocket `xterm.js` Browser Terminal (Default-Deny WebAuthn/Origin, Env Allowlist & Cgroup Guard)** *(depends on #1, #11; revalidate post-S9 in #13)*
4. **Issue #4 — Single-Schema Lakebase Postgres Board (`codaf` + `codaf.leader` + Partial-Unique `codaf.preferences`), `LeaderLease` Impl, `pgserver` Harness, Anti-Injection `PreferenceStore` & `LLMClient`** *(depends on #1; revalidate post-S8 in #13)*
5. **Issue #12 — In-Process GitHub Ticket & Git Data API Service (`httpx`, Zero-Subprocess `GitHubTokenVault`, No `workflow` Scope)** *(depends on #1, #4)*
6. **Issue #2 — `CredentialBroker` Core (DB-Serialized Refresh, `invalid_grant` Backoff, `key_id` Ciphertext, T-(wall_clock+2h) State Machine) & Separate `extras/codaf_night_owl/` Plugin** *(depends on #1, #4)*
7. **Issue #5 — Single-Writer Fenced Worker (`codaf.leader` Join), TOCTOU-Safe 6-Check Gate, Hardened `BundleChecker`, `ExecutionTarget` Protocol & Idempotent In-Process Publisher** *(depends on #1, #2, #4, #11, #12)*
8. **Issue #6 — `InAppWorktreeTarget` (`apiKeyHelper` Token Refresh), Run-Bundle Compiler, Foreground Wrapper (`result.json` Last + Real `claude` CLI Snapshot Resume Smoke Test) & SSE Stream** *(depends on #2, #4, #5, #11)*
9. **Issue #7 — Explicit-Mode Genie One MCP Client (Allowlist + Hash-Bound Fresh-OBO Write Approvals) & Custom-Catalog A2UI v1.0 (`@a2ui/react`) Engine + Renderer** *(depends on #1, #4, #12)*
10. **Issue #8 — Cross-Project Control Plane SPA (Attention Queue, Plain-Text Untrusted `ask_human` Banner, WebAuthn Step-Up UI, A2UI Workspace, Factories, Live Runs, Terminal, Preferences, Playwright CSP Check)** *(depends on #2, #3, #6, #7)*
11. **Issue #9 — Pre-Bound Unix-Socket 6-Route Path A ASGI Wiring, `codaf` CLI & Packaged `skills/codaf/SKILL.md`** *(depends on #1, #5, #6, #7)*

### Phase 1B — Spike-Gated Issues (`[mvp, spike-gated]`, execute once `#10` passes on `9cefok`)
12. **Issue #15 — Live Databricks Device-Code OIDC Wiring & Short-Lived CLI Token Handoff** *(Gated on #2, #10 S1)*
13. **Issue #14 — `SandboxTarget` Execution Adapter (CLI Create + SDK Lifecycle + Session-Snapshot Resume)** *(Gated on #5, #6, #10 S5/S6/S7, #15)*
14. **Issue #16 — Opt-In Advisory-Locked Omnigent Host Supervisor (`omni host`)** *(Gated on #9, #10 S2/S3, #15)*
15. **Issue #13 — Live End-to-End `9cefok` DAB Deploy, Phase 1A Spike Revalidation, Smoke Test & Marketplace Artifact Audit** *(Gated on #8, #10, #14, #15)*

---

## 8. What's Left to the Builder

- Visual theme tokens, spacing, and styling for the Control Plane SPA and custom A2UI catalog components.
- Exact secret-scan regex ruleset (covering AWS/Databricks/GitHub/generic high-entropy tokens across every commit diff).
- Exact AEAD cipher (`AESGCM` or `Fernet`) with `key_id` prefix for `codaf.credentials` encryption using `CODAF_CRED_KEY`.
- Exact prompt templates for ticket drafting and A2UI v1.0 catalog generation.
