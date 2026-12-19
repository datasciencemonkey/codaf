---
name: expert-review-panel
description: Run a 4-expert frontier-model (Fable-class) parallel review of CoDAF across Security, Design & UI, Backend API, and AI/ML Modality, emit 10 high-leverage improvements per expert, file them as GitHub issues tagged `ai-expert-review:<expert-type>`, and queue top-leverage items into the factory.
---

# CoDAF Multi-Expert Frontier Review Panel

Use this project skill whenever you want a deep, multi-perspective audit of CoDAF's current codebase grounded in its three core MVP tenets: **Style, Function, and Security**.

## Core Tenets (Non-Negotiable)
1. **Style (Maximum Adoption Leverage):** Visual craft, ergonomics, clarity, responsive polish, and rich A2UI rendering (verified visually via real headless Google Chrome Playwright screenshots; pair with `frontend-design` and `impeccable`/`stageshow` when installed).
2. **Function:** Seamless connection to **Omnigent** (`omni host` / Path A Unix socket), **Databricks Sandboxes** (git-bundle handoff), **Genie One + Unity Gateway MCPs**, and the **Anthropic SDK Tool Runner Orchestrator** (`claude-opus-5-5`).
3. **Security:** Databricks Apps & Marketplace-acceptable posture (zero PATs by default, memory-only in-process GitHub API excluding `workflow` scope, owner + JWKS + Origin + CSRF on every mutating route, strict CSP, bare-repo `BundleChecker`, quarantined preference learning).

## Execution Steps

### 1. Ensure GitHub Labels Exist
```bash
gh label create "ai-expert-review:security" --color b60205 --force
gh label create "ai-expert-review:design-ui" --color 5319e7 --force
gh label create "ai-expert-review:backend-api" --color 0052cc --force
gh label create "ai-expert-review:ai-ml" --color 0e8a16 --force
```

### 2. Spawn 4 Independent Frontier-Model Subagents in Parallel (`model="fable"`)
Dispatch ALL FOUR read-only subagents concurrently in one turn using `Agent(model="fable", subagent_type="general-purpose")`:

| Expert Slug | Persona & Scope | Key Files to Inspect |
|---|---|---|
| `security` | Databricks & Databricks Apps Security Expert — Marketplace compliance, trust boundaries, auth/CSRF/CSP, secret handling, `BundleChecker`, Lakebase grants | `databricks.yml`, `app.yaml`, `backend/codaf/config.py`, `server.py`, `runtime.py`, `auth/`, `publisher/bundle_checker.py`, `github/`, `terminal/`, `a2ui/`, `genie/`, `memory/`, `scripts/audit_marketplace_build.py` |
| `design-ui` | Staff Product Designer & UI Craft Expert — maximum adoption leverage, visual hierarchy, A2UI component richness, empty/loading/error states, terminal polish, accessibility (inspect live Chrome Playwright screenshots!) | `frontend/src/**`, `shared/a2ui-catalog.json`, `.factory/code-a-f/cuj-screenshots-v2/*.png` |
| `backend-api` | Staff Backend & Databricks Apps FastAPI Architect — REST/SSE/WS contracts, psycopg connection pooling & concurrency, full worker dispatch loop, idempotency, Path A reliability | `backend/codaf/app.py`, `server.py`, `runtime.py`, `api/**`, `db/**`, `worker/`, `execution/`, `omnigent/` |
| `ai-ml` | Principal Databricks AI/ML Product Architect — user interaction modality, feedback/preference loops, native Anthropic SDK Tool Runner (`claude-opus-5-5`, adaptive thinking, caching) vs. multi-call Genie One/MCP vs. Omnigent/Sandbox delegation, evals & cost | `backend/codaf/llm/`, `genie/`, `a2ui/`, `memory/`, `github/service.py`, `execution/compiler.py`, `skills/codaf/SKILL.md` |

### 3. Output Contract Per Expert
Require each expert to return **strictly 10 ranked, concrete, codebase-grounded improvements** (`1.`–`10.`), each with:
- **Title** (<= 85 chars)
- **Severity / Impact** (`Critical` / `High` / `Medium`)
- **Affected Files** (exact repo-relative paths)
- **Problem / Critique** (grounded in actual code/screenshots read)
- **Proposed Fix & Acceptance Criteria** (2–4 testable bullets)

### 4. File All 40 Improvements as GitHub Issues
For each of the 40 emitted items, create a GitHub issue labeled `ai-expert-review:<expert-slug>` (checking existing open issues first to avoid duplicates when re-running the panel).

### 5. Triage & Feed Into the Factory
1. Rank the highest-leverage cross-pillar items (prioritizing Critical/High items across **Style**, **Function**, and **Security**).
2. Execute them through **Simple Factory v2**: isolated git worktree → strict Red-Green-Refactor TDD with atomic local commits → real headless Google Chrome Playwright CUJ + screenshot review → `project-knowhow/` learnings capture → CI-green PR.
