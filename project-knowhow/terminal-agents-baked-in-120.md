---
description: Zero-click Browser Terminal coding agents (#120) - why ug failed in Apps (curl|sudo sh, npm -g, codex config), rootless verified installs into ~/.local, deferred ug configure on first bearer, status/UI contract, and sim-container recipe
---

# Browser Terminal: `claude` / `codex` baked in (#120)

## Why `ug configure` failed in the Apps container (verified in ucode source)
- `ucode/databricks.py::install_databricks_cli()` installs a *missing* `databricks` even with
  `--skip-preflight` (that flag only skips the version gate). The Unix installer is
  `curl -fsSL <setup-cli install.sh> | sudo sh`. Apps containers have neither `databricks` nor
  `sudo`, which is the live `sh: 1: sudo: not found ... Failed to install/upgrade Databricks CLI`.
  Discovery (`_iter_databricks_executables`) scans `PATH`, so any `databricks` >= 1.0.0 on the
  PATH ug sees skips the installer. Reproduced in a sim (see below) before and after the fix.
- ug installs missing agents with `npm install -g <pkg>` (`@anthropic-ai/claude-code`,
  `@openai/codex`, unpinned, no too-new downgrade for claude/codex in 0.2.5). The global prefix is
  root-owned. `NPM_CONFIG_PREFIX=$HOME/.local` makes npm drop the binaries in `~/.local/bin`.
- ug writes Codex config to `~/.codex/ucode.config.toml` (profile `ucode`, used by `ug codex`).
  Plain `codex` only reads `~/.codex/config.toml`, so CoDAF's fallback must be a complete config
  *with* a provider `auth` command (`[model_providers.databricks.auth] command=<ug>
  args=["auth-token","--host",<ws>]`). The #119 file had none, so codex sent no bearer.
  Codex < 0.134 uses the legacy shared `config.toml` with `profile = "ucode"`; never touch that.
- ug's Claude config is written straight into `~/.claude/settings.json`
  (`apiKeyHelper = "<ug> auth-token --host <ws>"`), so plain `claude` works once ug or the fallback
  has written it. Keep any existing `auth-token` helper verbatim.
- `UG_SKIP_OS_SETTINGS=1` (`ucode/managed_files.py`) opts out of the sudo-only machine-wide
  settings path.
- `ug configure` authenticates *before* installing agents, so with no bearer it never installs
  them. CoDAF therefore installs claude/codex itself (same npm packages) before configure.
- ug's `prompt_yes_no` raises on EOF. Run every child with `stdin=DEVNULL` so a prompt fails fast
  instead of hanging.

## What CoDAF does now (`UgTerminalProvisioner.ensure_ready`)
1. `ug` via `uv tool install --python 3.12 unity-gateway` (unchanged).
2. Databricks CLI: reuse any `databricks` >= 1.11.0 on the PTY PATH, else download the pinned
   official release (`github.com/databricks/cli/releases/download/v1.31.0/
   databricks_cli_1.31.0_linux_<amd64|arm64>.zip`), verify against
   `databricks_cli_1.31.0_SHA256SUMS`, read the `databricks` member with `zipfile`, and
   atomically write `~/.local/bin/databricks` (0755).
3. `claude` / `codex`: if missing, `npm install -g` with the user prefix. If npm is absent or
   fails, use the verified fallbacks:
   - Claude: `downloads.claude.ai/claude-code-releases/latest` gives the version,
     `<v>/manifest.json` gives `platforms["linux-x64"|"linux-arm64"].checksum`, then
     `<v>/<plat>/claude`.
   - Codex: pinned `rust-v0.178.0` `codex-package-<triple>.tar.gz`, verified against
     `codex-package_SHA256SUMS`, extracted intact with `tarfile` `filter="data"` into
     `~/.local/share/codaf/codex-<v>/`, and `~/.local/bin/codex` is a symlink to it.
     **Do not use the GitHub REST API**: the unauthenticated limit is 60/h per shared egress IP
     and it was already exhausted on the Arca.
   - The Databricks Apps runtime documents Node.js 22 + npm, so npm is the primary path.
4. Write fallback configs (non-clobbering), then run headless `ug configure --workspace <ws>
   --agents claude,codex --model-location system.ai` only if a bearer is available. Otherwise
   `phase=awaiting_bearer`, and configure retries automatically when `OboTokenCache` gets its first
   token (listener, never passed the token), when a terminal session is created, or when a bearer
   lands mid-run (re-checked after the run).
- All network and subprocess calls are injectable (`runner`, `download`, `fetch_text`,
  `cli_installer`, `agent_fallbacks`, `bearer_probe`). Unit tests must pass fakes, otherwise
  they reach GitHub.

## Gotchas found by the sim (both fixed with regression tests)
- **TLS trust:** httpx's default certifi bundle failed (`CERTIFICATE_VERIFY_FAILED`) behind the
  Arca's TLS-intercepting egress (issuer `Databricks Prd SaaS Issuing CA`, present only in the
  system store). Downloads use `ssl.create_default_context()`, the same trust as curl/uv/npm.
- **PATH:** `Path(sys.executable).resolve().parent` resolves the venv python symlink to
  `/usr/bin` and put the system bin dir (with `sudo`) ahead of the base PATH. Use
  `.absolute().parent` (the venv `bin/`).

## Status / UI contract
- `GET /api/terminal/ug/status` adds `phase` (`idle|provisioning|awaiting_bearer|ready|error`),
  `step`, `components{ug,databricks_cli,claude,codex,configured,bearer}.ready`, `error` (one line,
  at most 160 chars, raw stderr only in server logs), and `auto_provision`. The legacy keys stay.
- The bar shows "Setting up coding agents…" plus component dots while provisioning or awaiting a
  bearer, "Ready · system.ai" with chips that type `claude` / `codex` / `ug status`, and one error
  line plus Retry (the WebAuthn-guarded `POST /api/terminal/ug/setup`) on failure. While only
  `awaiting_bearer`, a "Connect now" button (same endpoint) means it is never a dead end. The SPA
  polls every 3s while installing, every 15s while awaiting a bearer, and not at all otherwise.
- The deferred configure retries even if an agent install failed (`_pending` ignores install
  errors), so a working `claude` is still wired when `codex` failed.

## Marketplace ruling
- `dev`: `auto_install_ug: "true"`. `marketplace`: `enable_terminal` and `auto_install_ug` stay
  `"false"`, and `scripts/audit_marketplace_build.py` now fails if either flips. Fetching
  third-party agent binaries at runtime needs the owner's explicit passkey-guarded "Set up coding
  agents" click on Marketplace installs.

## Fresh-container sim recipe (no network fakes)
```bash
SIM=/tmp/codaf120-sim; mkdir -p $SIM/simbin $SIM/home
for b in sh bash env uname cat ls mkdir rm cp mv chmod ln dirname basename readlink grep sed tr \
         head tail id which tar gzip; do ln -sf "$(command -v $b)" $SIM/simbin/$b; done
ln -sf /usr/local/bin/{node,npm,uv} $SIM/simbin/   # no databricks/claude/codex/sudo on PATH
env -i HOME=$SIM/home PATH=$SIM/simbin .venv/bin/python -I <script outside repo> ...
```
- Arca only: with `NPM_CONFIG_PREFIX` changed, npm's global config moves to
  `<prefix>/etc/npmrc` and the proxy registry is lost. Put
  `registry=https://npm-proxy.cloud.databricks.com/` in the sim HOME's `~/.npmrc`. The Apps
  container uses public npm.
- To prove the auth chain without real tokens, start `TerminalBearerSidecar` with
  `FakeCredentialBroker` and run the codex `auth` command plus the Claude `apiKeyHelper` from
  the written configs. Both printed `fake-databricks-token` via
  `ug auth-token` → `DATABRICKS_BEARER_COMMAND` → helper → 0600 socket.
- **Plain `codex` auth proof (no real token):** point the CoDAF `config.toml` at a local mock
  gateway and set `DATABRICKS_BEARER_COMMAND` to a script that echoes a fake value. codex
  0.175 sent `Authorization: Bearer <fake>` on both `GET .../codex/v1/models` and
  `POST .../codex/v1/responses`, so the `[model_providers.databricks.auth]` table works.
- **Plain `claude` can't be proven on an Arca:** `/etc/claude-code/managed-settings.json`
  (org policy) sets its own `apiKeyHelper` and `ANTHROPIC_BASE_URL`, which outrank
  `~/.claude/settings.json`. Don't bypass it. Verify on the live Apps container, which has no
  managed settings.
- Real-Chrome CUJ: `tests/test_e2e_terminal_agents_cuj.py` (screenshots
  `120-<provisioning|ready|error|awaiting_bearer>-<desktop|iphone>-<light|dark>.png`).
