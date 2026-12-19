---
description: Installing ug CLI (unity-gateway on PyPI, Python 3.12+) in Databricks Apps and wiring headless coding agents to system.ai.* via DATABRICKS_BEARER_COMMAND over a 0600 UDS
---

# Browser Terminal `ug` CLI & `system.ai.*` Coding Agent Wiring

## Packaging & Python 3.12 Requirement
- `unity-gateway` (`ug` / `ucode` CLI) is published on PyPI (`v0.2.4+`, since 2026-12-14) and requires **Python >= 3.12** (`Requires-Python: >=3.12`).
- Because Databricks Apps runs Python 3.11 for the main app venv (`pyproject.toml` pins `>=3.11,<3.13`), never add `unity-gateway` directly to `pyproject.toml` dependencies.
- Instead, `UgTerminalProvisioner` installs `ug` via `uv tool install --python 3.12 unity-gateway` (with fallback to `uv tool install --python 3.12 git+https://github.com/databricks/unity-gateway` when PyPI is blocked/delayed) into `~/.local/bin/ug`, and prepends `~/.local/bin` + the app venv `bin/` onto every Browser Terminal PTY `PATH`.

## Zero-PAT Headless Auth (`DATABRICKS_BEARER_COMMAND` + `0600` UDS)
- `ug` natively supports `DATABRICKS_BEARER_COMMAND` (`external_bearer_configured()` in `ucode/databricks.py`), which skips interactive browser OAuth login (`ug configure --workspace <host> --model-location system.ai`) and re-mints fresh bearers on demand.
- CoDAF keeps the owner's latest `X-Forwarded-Access-Token` strictly in FastAPI process memory (`OboTokenCache`, refreshed on every authenticated owner request in `TrustBoundaryMiddleware`), serves it (with `CredentialBroker` fallback) over an owner-only `0600` Unix socket inside a `0700` dir (`TerminalBearerSidecar`), and wires `DATABRICKS_BEARER_COMMAND="<python> -m codaf.terminal.bearer_helper"` + `CODAF_BEARER_SOCKET=<sock>` into PTY sessions.
- **Critical env hygiene:** `build_safe_pty_env` continues to strip `DATABRICKS_CLIENT_ID`, `DATABRICKS_CLIENT_SECRET` (preventing SP impersonation), `DATABRICKS_BEARER`, `DATABRICKS_TOKEN`, `ANTHROPIC_API_KEY`, and `ANTHROPIC_AUTH_TOKEN` (which override `apiKeyHelper` and cause 401s in Claude Code).
- **Marketplace safety:** `CODAF_ENABLE_TERMINAL` and `CODAF_AUTO_INSTALL_UG` both default to `"false"` in `targets.marketplace` (`databricks.yml`), and `POST /api/terminal/ug/setup` stays owner-guarded (owner + JWKS + Origin + CSRF; the WebAuthn step-up went in #193).
