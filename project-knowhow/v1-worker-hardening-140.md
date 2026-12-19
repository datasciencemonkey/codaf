# PartyFact v1 Worker Hardening, pf-guard and the Injection Judge (#140)

`backend/codaf/execution/worker_bootstrap/` implements the `prepare_worker` slot (spec §9.0–9.3).
Its package docstring lists the modules. This file records how it works, the pitfalls, and the
live results.

## How `prepare_worker` runs (all through `SandboxClient`)
1. **Warehouse:** `CODAF_JUDGE_WAREHOUSE_ID`, else discovered inside the Sandbox as
   `sandbox-agent` (`GET /api/2.0/sql/warehouses`, first `enable_serverless_compute` + `PRO`,
   RUNNING preferred). It is cached per workspace host. If none is found, the attempt fails as
   `hardening_failed`: without a warehouse every external read would fail closed anyway.
2. **Install:** the script is uploaded to `/tmp/pf-bootstrap-<attempt>.sh` (mode 0600). One
   `sudo -n /bin/sh -c INSTALL_SH` then `install -o root -m 0700`s it to `/opt/partyfact/bootstrap.sh`
   and checks the sha256 of the **installed** copy. Checking the copy rather than the staged
   file closes the swap window, so root runs exactly the bytes PartyFact rendered.
3. **Start:** `nohup sudo -n /bin/bash /opt/partyfact/bootstrap.sh &` returns at once.
   `execute_command_sync` stops at about 45 s, so the bootstrap is never run in the foreground.
4. **Poll:** `POLL_SH` prints `DONE <sentinel>`, `FAILED <marker>` or `PENDING` (1 s interval,
   120 s budget). The sentinel must hold the attempt ID.
5. **Verify:** `stat`/`sha256sum` on every managed directory (`0:0:755`) and every file
   (`0:0:<mode>` plus the expected hash). A symlink or anything missing fails the attempt.
6. **Preflight** runs as `sandbox-agent`, with the five `PreflightCheckName` checks. Each check
   passes only on a positive signal:
   - `sudo -n true` must exit non-zero.
   - `id -Gn; id -G` must show no privileged group name and no gid 0.
   - The docker probe must print `PF_OK`.
   - The write probe must print `PF_OK`. It needs a *Permission denied* on `: >> file`, and no
     ancestor directory may be writable, because a writable ancestor lets the agent rename the
     file away.
7. **Launch file:** `~/.claude/settings.json` or `~/.pfx/config.toml` is written as
   `sandbox-agent` through argv plus base64. The shell never sees the content.

Only two commands ever run as root: the install and the start. Both have fixed argv, and a test
asserts this.

## Bootstrap script rules (`script.py`)
- The only variable parts are the validated attempt ID and base64 payloads, which are decoded
  into files and never executed. A test renders two attempts and diffs them after masking the
  base64. `BootstrapPlan` rejects paths outside `MANAGED_DIRS`, modes other than 0644/0755, and
  unsafe IDs.
- `set -Eeuo pipefail` plus an `ERR` trap writes `bootstrap.failed`. Without `-E` the trap does
  not fire inside the `pf_file`/`pf_dir` functions.
- Each file goes to a `mktemp` in its target directory, then `chown`/`chmod`, then `mv -f`
  (atomic, never a half-written root file).
- Privilege removal covers `root docker sudo admin wheel disk lxd shadow` (only groups the user
  is in, since `gpasswd -d` fails for a non-member under `set -e`). Then
  `rm -f /etc/sudoers.d/sandbox-agent`, then the sentinel.
- Tests run the **real** script under a temp prefix, with stub `id`/`chown`/`gpasswd` on
  `PATH` (`render_bootstrap_script(prefix=, path_env=)`). Production uses an empty prefix and
  `/usr/sbin:/usr/bin:/sbin:/bin`, and `sudo` resets the environment anyway.

## pf-guard (PreToolUse, Claude and Codex)
- Order: mandatory self-protection is checked first because it is never approvable, so an
  approved hash cannot skip it. Then the approved allowlist (an exact `sha256` match for **this
  attempt**, which skips the destructive regex and the judge). Then the destructive regex. Then
  the judge. The result matches the spec's order (allowlist → regex → mandatory → judge) except
  that the mandatory set cannot be approved.
- **File writes** (Write/Edit/MultiEdit/NotebookEdit/apply_patch) get only the fixed path check
  (normpath **and** realpath, case-insensitive, relative paths joined to `cwd`) plus the judge.
  Content regexes on file bodies gave false positives: migrations say `DROP TABLE`, and partner
  app code calls `w.apps`.
- Shell commands get a path-*mention* check for protected paths, the
  apps/secrets/postgres/database CLI groups (flags allowed in between), `/api/<v>/…` (also
  `%2F`-encoded), SDK `.apps.x(` style calls, and Postgres client markers combined with a
  Lakebase-style host.
- Read-only tools return immediately without the judge. MCP tools get the regexes plus the judge.
  WebFetch gets the regexes only.
- **Judge failure denies (fail closed).** The agent can break the judge, for example by editing
  `~/.databrickscfg` or planting a fake `databricks` on `PATH`. So the token helper runs the CLI
  by **absolute path** with a clean env, and any error denies.
- Hook command timeout is 90 s, above the worst case (15 s token + 25 s judge). A hook that times
  out is a non-blocking error, which would let the call through.
- Hooks run `#!/usr/bin/python3 -I` (isolated: ignores `PYTHON*` env and the user site) and
  import `pf_common` only from their own root-owned directory. The config path is fixed and is
  not an env override: a nested agent the worker starts could otherwise point its hooks at an
  attacker config. A `--config/--approved` argv override exists for tests, and is safe because
  the hook command line lives in root-owned settings.
- Every deny appends `{tool, command, sha256, reason, layer, approvable}` to
  `approval_requests.jsonl` in the run folder (untrusted text, §9.5). Decisions also go to
  `hook_events.jsonl`, which is kept separate from `events.jsonl` because the wrapper streams
  agent stdout into that file.

## pf-judge (PostToolUse `ai_decide`)
- Untrusted output:
  - fail closed: WebFetch/WebSearch, Read/Grep/Glob under the repo (`repo_roots` + `cwd`), and
    shell output of `curl`/`wget`/`gh`/`git`;
  - fail open with a `judge_unavailable_fail_open` event: other file reads under the untrusted
    roots or any agent-writable file, MCP output, and `cat`/`head`/`tail`/`less`/`python`/`node`/
    `grep`/`jq`/`sed`/`awk` output.
  - Not judged: `python -m pytest|pip|…`, `make`, `npm test`, `ls`.
- Text is the string leaves of `tool_response` (never raw JSON), prefixed
  `UNTRUSTED TOOL OUTPUT:\n`. It is windowed to 64 KiB: the **first and last 32 KiB** (§17 left
  the window to the builder). The middle of a huge file is not judged (residual risk).
- `POST /api/2.0/sql/statements` with `parameters: [{name: tool_output, type: STRING}]`,
  `wait_timeout: 30s`, `on_wait_timeout: CANCEL`. The SQL text is a constant and a test asserts
  that the planted text is not in it.
- A result ≥ 0.8 returns `decision: block` with a reason and `additionalContext`, and logs an
  `attention: true` event. The Attention Queue ingestion itself is issue 7.

## Marketplace audit
- The audit scans every file under `backend/codaf`, including the hook scripts and rendered
  JSON. No file here contains the full workspace scope string or the CLI public-client ID. The
  hooks do not need to block those strings, so no split literal was needed. The test that
  checks the rendered files builds the banned words by concatenation (`"all-" + "apis"`) so the
  literal never appears.

## Contract notes and gaps
- `codaf.config` belongs to issue 3, so the settings are env-only (`settings.py`). The app
  source path has no discovery: `CODAF_APP_SOURCE_PATH`, plus the owner's `.bundle` root, which
  is always protected. The Lakebase host comes from `PGHOST`. A Marketplace install that is not
  under `.bundle` needs `CODAF_APP_SOURCE_PATH` set.
- #137's `test_todays_provider_modules_register_nothing` and the default-slots runtime test
  assumed no provider existed. They now expect the #140 `prepare_worker`. The ordering test hides
  the real provider with `monkeypatch.setitem(sys.modules, …)`, the same pattern #138/#139 need.
- The wrapper refuses a raw-binary launch (`hardening_failed`, exit 3) unless the sentinel,
  drop-in and `requirements.toml` are regular root-owned files that nobody else can write. A
  `harness_argv` override (tests, in-app) skips this check.
- The wrapper used to set `HOME=<repo>` for the agent. The raw launch keeps the real `HOME`,
  because `~/.claude/settings.json`, `~/.pfx` and `~/.databrickscfg` live there; git isolation
  still comes from `GIT_CONFIG_GLOBAL=/dev/null` and `GIT_CONFIG_NOSYSTEM=1`.

## Live verification (9cefok, `pf-spike-*`, persistence off, deleted in try/finally)
LIVE_RESULTS_PLACEHOLDER
