# AGENTS.md — CoDAF (CoDA Factory) Engineering Guide

This is the **single canonical instruction file** for every coding agent and human contributor working in `datasciencemonkey/codaf`. `CLAUDE.md` and `GEMINI.md` are thin pointers to this file — edit guidance here so agent instructions never drift.

---

## 1. What This Repo Is
**CoDAF (CoDA Factory)** is an Arca-like, long-running personal AI workstation running as a single-user **Databricks App** packaged via a root **Databricks Asset Bundle (DAB)** for eventual **Databricks Marketplace** distribution.

- **Architecture spec:** `docs/superpowers/specs/2026-12-13-codaf-design.md` (v4 — authoritative).
- **Project harness learnings:** `project-knowhow/` — **read `project-knowhow/README.md` before starting any issue**, and add durable learnings there before cutting any PR.
- **Reference app:** `databrickslabs/coding-agents-databricks-apps` (CoDA).

---

## 2. Non-Negotiable Architecture & Security Invariants

Violating any of these is a build/review failure:

1. **In-Memory, In-Process GitHub REST + Git Data API Only (MVP):** `GitHubTokenVault` holds the developer's GitHub token **strictly in FastAPI process memory** (excluding `workflow` scope) and executes ALL GitHub REST and Git Data API calls **in-process via `httpx`**. NEVER write a GitHub token to disk, Lakebase, `~/.config/gh/hosts.yml`, or any subprocess env (`execve` resets dumpable and leaks `GH_TOKEN` via `/proc/<pid>/environ`).
2. **Dual ASGI Listeners & Default-Deny WebAuthn Step-Up:**
   - **Main TCP app** (`0.0.0.0:$DATABRICKS_APP_PORT`, started by `codaf.server` with shared signal handler): enumerates and rejects **ALL local network interface peer IPs** (normalizing IPv4-mapped IPv6) in prod; validates `X-Forwarded-User` + JWKS on `X-Forwarded-Access-Token` + strict `Origin` + HMAC `X-CoDAF-CSRF`. **EVERY mutating HTTP method (`POST`/`PUT`/`PATCH`/`DELETE`) and WS upgrade requires WebAuthn human-presence step-up by default** (`UV`, challenge TTL `<= 120s`, bound to `(method, path, sha256(body))`), except routes explicitly listed in the tested `WEBAUTHN_EXEMPT_ROUTES` allowlist (dev bypass ONLY when `CODAF_DEV_MODE=true`).
   - **Path A ASGI app** (`loopback_cli`): separate ASGI app pre-bound on a `0600` Unix socket inside a `0700` dir (`umask 077`, passed via `sockets=[sock]` so uvicorn cannot `chmod 0666`), stripping/ignoring all `X-Forwarded-*` headers, mounting **ONLY the 6 non-privileged Path A routes** (`list_factories`, `draft_tickets`, `request_launch`, `run_status`, `follow_run`, `ask_non_code`).
3. **Single Process, Dedicated Advisory Locks & `codaf.leader` Fencing:** Custom `codaf.server` runs one process with worker outside both apps' lifespans. Worker (`0x434F44410001`) and opt-in Omnigent supervisor (`0x434F44410002`) hold advisory locks on dedicated direct Postgres connections. Worker increments single-row `codaf.leader(id=1, epoch)` on acquire; every CAS update joins against `codaf.leader`: `UPDATE codaf.runs r ... FROM codaf.leader l WHERE r.run_id=$id AND r.state=$expected AND l.id=1 AND l.epoch=$epoch`. Halt all writes immediately if the lock connection drops.
4. **Zero-Trust Hardened `BundleChecker`:** Runs git with `GIT_CONFIG_GLOBAL=/dev/null`, `GIT_CONFIG_NOSYSTEM=1`, temp `HOME`, `-c transfer.fsckObjects=true`, `-c core.hooksPath=/dev/null` into a **bare quarantine repo** (zero checkout). Verifies bundle prerequisites == `base_sha` and `sha256(result.bundle) == result.json.bundle_sha256`. Case-insensitively denies `.github/**`, `CODEOWNERS`, `docs/CODEOWNERS`, `.gitmodules`, `.gitattributes`, `.pre-commit-config.yaml`, `.devcontainer/**`, `.vscode/**`, `.husky/**`, symlinks (`120000`), submodules (`160000`), and LFS pointers. Enforces `ticket.paths ∩ factory.allowed_paths`, secret-scans **every commit** in `base..head`, and normalizes author/committer metadata on Git Data API push.
5. **Real Build-Time Night Owl Exclusion:** Night Owl lives ONLY in a **separate top-level package `extras/codaf_night_owl/`** (NEVER under `backend/codaf/`), excluded from the Marketplace DAB target via `sync.exclude: ["extras/**"]`, and audited in `.github/workflows/ci.yml` + `scripts/audit_marketplace_build.py` from Issue #1 onward.
6. **Single `codaf` Postgres Schema — Python `>=3.11,<3.13` & Real `pgserver` Dev-Only Tests:** Every operational table lives in `codaf.*` and carries `team_id`, `launched_by`, and `factory_id`. Test against **real embedded Postgres (`pgserver==0.1.4` dev-only)** — zero SQLite shims. Active preferences enforce `UNIQUE NULLS NOT DISTINCT (scope, factory_id, pref_key) WHERE status = 'active'`.
7. **Anti-Injection Preference Store:** Accepts distillation strictly from `owner_browser` signals (never Path A, agent diffs, or tool outputs). Suggestions start `quarantined` at `factory` scope (`<= 200` chars + `raw_signal`, verbatim text shown before confirm); promotion to `global` requires WebAuthn-verified `owner_browser`. Prompt injection hard-capped at `800` tokens (`tiktoken` `cl100k_base`).
8. **Custom-Catalog A2UI v1.0 (`@a2ui/react@0.17.0`) Safety:** Canonical custom catalog `shared/a2ui-catalog.json` (parity-tested with TypeScript Zod & Python `agent_to_renderer.json` validation) — **NEVER register `basicCatalog`**. Standard v1.0 messages inside `envelope_seq` SSE envelope (`Cache-Control: no-cache`, `X-Accel-Buffering: no`, `Last-Event-ID`, 20s `: keepalive`), custom Markdown with images disabled & zero raw HTML, custom host-allowlisted `openUrl`, strict CSP (`script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; media-src 'none'; connect-src 'self' wss:; object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'`), and `invoke_codaf_action` blocked from privileged actions.
9. **Observable-Event State Machine & Untrusted Agent Input:** `result.json` written LAST is primary completion signal; never flip state from agent prose. Render `ask_human` questions strictly as plain unformatted text inside an "Untrusted Agent Question" banner.
10. **Auto-Registered Routers & Clean Public Lockfiles:** Register FastAPI routers via `backend/codaf/api/registry.py`. NEVER commit internal Databricks proxy URLs (`pypi-proxy.cloud.databricks.com` / `npm-proxy.cloud.databricks.com`) into `uv.lock` or `package-lock.json`.

---

## 3. Repository Layout

```text
databricks.yml          # Root Databricks Asset Bundle (Marketplace sync.exclude: extras/**)
app.yaml                # Root Databricks App runtime config (codaf.server dual-listener)
.github/workflows/ci.yml# CI: pytest, ruff, Marketplace audit, vitest, frontend build
backend/codaf/          # Python >=3.11,<3.13 FastAPI app, domain modules, CLI
  server.py             # Custom single-process dual-listener entrypoint (TCP + pre-bound Unix sock)
  api/                  # Auto-registered FastAPI routers (registry.py) + 6-route path_a_app.py
  auth/                 # Trust-boundary middleware, WebAuthn backend, CSRF/Origin, CredentialBroker
  bootstrap/            # Pinned tool checksums, AgentSetupAdapter (zero-PAT + ug)
  db/                   # Single-schema `codaf` migrations, LeaderLease (codaf.leader), psycopg repos
  execution/            # ExecutionTarget protocol, compiler, foreground wrapper, in_app, sandbox
  gate/                 # Deterministic TOCTOU-safe 6-check Gate
  genie/                # Genie One MCP client (read-only allowlist + hash-bound OBO write approvals)
  github/               # In-memory GitHubTokenVault, in-process httpx REST + Git Data API, parser
  a2ui/                 # Custom-catalog A2UI v1.0 validator & SSE envelope streamer
  llm/                  # Shared Unity Gateway LLMClient + mock test adapter
  memory/               # Anti-injection PreferenceStore (partial-unique active, 800-token cap)
  omnigent/             # Opt-in advisory-locked omni host supervisor (spike-gated)
  publisher/            # Hardened bare-repo BundleChecker & idempotent in-process GitHubPublisher
  terminal/             # Deny-by-default PTY env builder, cgroup guard, WS PTY manager
  worker/               # Single-writer fenced advisory-locked background loop
extras/codaf_night_owl/ # Separate plugin package ONLY (excluded from Marketplace via sync.exclude)
shared/                 # Canonical schemas (a2ui-catalog.json)
frontend/               # React + TypeScript + Vite + Vitest SPA (@a2ui/react, xterm.js)
skills/codaf/           # Packaged Path A Omnigent skill (SKILL.md)
scripts/                # Tool provisioning, Phase 0 spikes, Marketplace build audit
project-knowhow/        # Durable Markdown learnings captured before EVERY PR (project harness)
docs/superpowers/specs/ # Approved design specification(s)
tests/                  # pytest suites (real pgserver==0.1.4 Postgres + bare git repos)
```

---

## 4. Local Dev & Verification Commands

Pass internal Databricks proxies strictly via environment variables on this Arca — never write internal proxy URLs into committed lockfiles:

```bash
# Backend deps & tests (Python 3.11 + uv + real pgserver Postgres)
UV_DEFAULT_INDEX="https://pypi-proxy.cloud.databricks.com/simple" uv sync --python 3.11 --dev
UV_DEFAULT_INDEX="https://pypi-proxy.cloud.databricks.com/simple" uv run pytest -v

# Marketplace exclusion audit (must pass on every PR)
uv run python scripts/audit_marketplace_build.py

# Backend lint
uv run ruff check backend extras tests

# Frontend deps, unit tests & production build
cd frontend && npm ci && npm test -- --run && npm run build

# Real-browser Playwright CUJ verification (uses pre-installed /usr/bin/google-chrome)
CODAF_CUJ_SCREENSHOT_DIR=".factory/code-a-f/cuj-screenshots" uv run --no-sync pytest tests/test_e2e_playwright_cuj.py -v

# Databricks Asset Bundle validation
databricks bundle validate
```

---

## 5. Engineering Workflow & PR Rules

1. **Never commit or push directly to `main`.** Work in an isolated git worktree on branch `factory/code-a-f/issue-<N>-<slug>`.
2. **Strict TDD & Local Atomic Commits (Red → Green → Refactor → Commit):** Write the failing test first, observe it fail, implement minimal passing code, verify tests pass locally, and **immediately make a clean atomic local git commit** after every passing step/task so progress is never lost.
3. **Real-Browser Playwright CUJ Verification Cycles:** Whenever adding or modifying user-facing flows, API wiring, SSE/WebSocket streams, or CSP/security UI, extend and run `tests/test_e2e_playwright_cuj.py` against the live `DualListenerServer` + real `pgserver` Postgres 16.2 using pre-installed `/usr/bin/google-chrome` (see `project-knowhow/playwright-cuj-testing.md`). Fix any console error, CSP violation, or persistence bug in tight cycles until green.
4. **Maintain `.gitignore` Continuously:** `.gitignore` is initialized in Issue #1 and MUST be adapted whenever a new issue introduces generated files, caches, or build artifacts.
5. **Mandatory Learnings Step Before Cutting a PR:** Before running final verification and opening a PR, capture every durable discovery into concise topic Markdown files under `project-knowhow/` and index them in `project-knowhow/README.md`. Update `AGENTS.md` if a new repo-wide rule emerged.
6. **Fresh Verification Evidence:** Run full relevant test, lint, Marketplace audit, Playwright CUJ, and build suites after your final edit and include exact observed output in the PR description.
7. **No PR Pollution:** Never commit `.factory/`, `.human_docs/`, `.omc/`, or temporary worktree artifacts (ignored via both `.gitignore` and `.git/info/exclude`).
8. **Ready PRs, No Auto-Merge:** Link `Closes #<N>` in every PR description; never auto-merge.
