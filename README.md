# CoDAF (CoDA Factory)

An Arca-like, single-user personal AI workstation and software delivery factory running on **Databricks Apps**, packaged via a root **Databricks Asset Bundle (DAB)** for clean **Databricks Marketplace** distribution.

- **Architecture Specification (v4):** [`docs/superpowers/specs/2026-12-13-codaf-design.md`](docs/superpowers/specs/2026-12-13-codaf-design.md)
- **Canonical Agent Instructions:** [`AGENTS.md`](AGENTS.md)
- **Engineering Learnings Harness:** [`project-knowhow/README.md`](project-knowhow/README.md)

---

## Prerequisites & Workspace Checklist

Before deploying CoDAF into a Databricks workspace:

1. **Workspace Previews & Region:**
   - Enable **Databricks Sandbox** (AWS supported regions; `in_app` fallback covers other workspaces for small trusted tasks).
   - Enable **Workspace Device Code Authorization** (for 24h offline U2M CLI sessions; OBO interactive mode still works if disabled).
   - Enable **Lakebase Postgres** and create the app's database instance (`codaf-db` by default).
   - Optional: enable **Managed Omnigent** if opting into Agent Mode (`CODAF_ENABLE_OMNIGENT_HOST=true`).
2. **Databricks CLI & Python Floor:**
   - Databricks CLI **`>= 1.31.0`** (`databricks sandbox` + `--use-device-code`).
   - Python **`>=3.11,<3.13`** (matches verified `pgserver==0.1.4` dev wheels).
   - `ug` (Unity Gateway CLI) is **optional / dev-only**; the Marketplace build operates cleanly in zero-PAT mode without requiring `ug`.
3. **Marketplace vs. Dev Build Variants:**
   - Default **`marketplace` target** in `databricks.yml` uses `sync.exclude: ["extras/**"]` so zero optional Night Owl plugin code ships in Marketplace artifacts (enforced by CI via `scripts/audit_marketplace_build.py`).
   - Dev-only **Night Owl** (unattended terminal auth: device-code refresh tokens, at most 24 h per sign-in, then one re-login) lives strictly in the separate package `extras/codaf_night_owl/` and loads via `codaf.auth_plugins` only on a dev deploy with `build_variant=dev`, `auth_plugin_paths=extras/codaf_night_owl`, `enable_offline_oauth=true` and `oauth_client_id=<custom OAuth app>`. That app needs device-code authorization enabled by Databricks support and the scopes `model-serving ai-gateway unity-catalog genie files offline_access`; Setup & Auth shows which of these are missing.
4. **FEVM Arca IP Allowlist (Databricks-Internal Dev Only):**
   - FEVM workspaces block Arca egress IPs by default (`FEVM-514`). Never disable IP ACL or edit `fevm-managed-allowlist-DoNotModify`. Add a separate `/32` `ALLOW` list for Arca's 4 egress IPs from your laptop on VPN.

---

## Mandatory GitHub Repository CI & Security Checklist

Because CoDAF pushes agent-produced branches to the factory repository (after passing `BundleChecker`), every target factory repository **MUST** satisfy these security controls before enabling automated runs:

- [ ] **Read-only default `GITHUB_TOKEN`:** Set *Settings → Actions → General → Workflow permissions* to **Read repository contents and packages permissions**.
- [ ] **Zero repo- or org-level secrets reachable by branch workflows:** Workflows triggered on `pull_request` (same-repo branches), `push` (non-default branches), `pull_request_target`, or `workflow_run` execute agent-modified test/build scripts (`conftest.py`, `package.json`, `Makefile`). Never expose repo-level or org-level secrets to them.
- [ ] **Environment-gated deployment secrets:** Place all deployment/cloud secrets behind **GitHub Environments with required human reviewers** so no branch workflow can read them without explicit human approval.
- [ ] **No untrusted self-hosted runners** on factory repositories.
- [ ] **Solo-repo merge ruleset guidance:** GitHub forbids approving your own pull request. For single-developer MVP repos where CoDAF opens PRs via the owner's in-memory GitHub OAuth session (explicitly excluding `workflow` scope), require **passing CI status checks + human click-to-merge** on the default branch (do not configure a self-contradictory "required 1 reviewer" rule without a separate Phase 2 GitHub App bot).

---

## Local Development & Verification

```bash
# Backend tests (real embedded Postgres 16.2 via pgserver==0.1.4)
uv run --no-sync pytest -v

# Lint & Marketplace exclusion audit
uv run --no-sync ruff check backend extras scripts tests
uv run --no-sync python scripts/audit_marketplace_build.py

# Frontend tests & production build
cd frontend && npm test -- --run && npm run build
```
