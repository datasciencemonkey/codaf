# Omnigent-session workers in real runs (#217)

Phase 1 of the core integration: a run's agent runs as an Omnigent session inside its Sandbox, and
the run shows an Omni session link. The spike is `omni-sandbox-spike.md` (#199). The owner chose
**secure now, chat later** (2026-12-21): `allowManagedHooksOnly: true` stays, so the session shows
the live terminal but no chat transcript; #218 tracks safe chat.

The work ships as two PRs: PR1a (hardening, below) and PR1b (the wrapper's `--omni` mode, the
launch branch and the run links).

## PR1a: hardening
Code: `worker_bootstrap/{files.py,script.py,preflight.py}`, `hooks/pf_guard.py`,
`interfaces/worker.py`, `execution/approvals.py`. Tests: `tests/test_omni_hardening_217.py` plus
the updated install-set, mode, drop-in, guard-config and preflight assertions in the #140 tests.

- **The claude launcher.** The bootstrap installs `/opt/partyfact/bin/claude` (`0755 root`, in
  the new managed dir `/opt/partyfact/bin`). It is a `/bin/sh` script, not a symlink:
  - the bootstrap's `pf_file` and the install verification handle regular files only (the verify
    step reports a link as `LINK`, which fails);
  - with Omnigent in the middle, PartyFact's wrapper is no longer between the host and claude,
    so the launcher repeats the wrapper's gate (`hardening_present`): a root-owned sentinel, and
    every path in `installed.sha256` (the launcher included) a root-owned regular file with no
    group or other write bit (`stat -c '%u:%F:%A'`), then `sha256sum --check --strict`. Else exit
    3 and claude never starts.
  - Before that it refuses (exit 3) when `LD_PRELOAD`, `LD_AUDIT` or `LD_LIBRARY_PATH` is set (a
    preload has already run inside the launcher's own shell, so unsetting it is too late; the
    agent could plant one with `tmux set-environment -g`), sets a root-only `PATH`
    (`CLAUDE_LAUNCHER_PATH_ENV`) and unsets `BASH_ENV`, `ENV`, `NODE_OPTIONS` and
    `CLAUDE_CONFIG_DIR`. The sentinel and the manifest get the same owner/type/mode check as the
    files it lists. Then it `exec`s `/usr/local/libexec/claude "$@"` (the raw binary, never the
    ucode shim). Omnigent's terminal otherwise puts an agent-writable
    `/tmp/omnigent-terminal-*/clipboard-bin` first on claude's PATH (#199), and `apiKeyHelper`'s
    `databricks … | jq` resolves through PATH. The cost: `~/.local/bin` is not on the agent's
    PATH in omni runs (it is a protected path anyway).
  - dash's `exec` sets argv0 to the raw path, so the spike's gate 3 (`argv0=/opt/partyfact/bin/
    claude`) and its `readlink -f` PATH gate no longer describe the install; PR1b's live check
    replaces them.
  - The preflight's Claude write probe covers it, so a writable launcher or an agent-writable
    ancestor fails hardening.
- **`OMNI_HOST_PATH` and `CLAUDE_LAUNCHER_PATH`** (`interfaces/worker.py`): the host's PATH is
  `/opt/partyfact/bin:/usr/local/bin:/usr/bin:/bin` (every entry root-owned) and the host gets
  `OMNIGENT_CLAUDE_PATH=/opt/partyfact/bin/claude`. PR1b's wrapper sets both.
- **The drop-in keeps `allowManagedHooksOnly: true`** and adds `permissions.deny:
  ["mcp__omnigent"]`, which removes the Omnigent MCP server's tools from Claude's toolset (run E
  of the spike: 13/13 with exactly this drop-in). Headless runs have no such server, so the deny
  costs them nothing.
- **pf-guard, mandatory and never approvable** (`approvable: false`, no judge call):
  - **Omnigent MCP tools.** Every Omnigent MCP tool (any `mcp__<server>__…` whose server segment
    contains `omnigent`, so a plugin's copy `mcp__plugin_<p>_omnigent__…` too, and
    `omnigent__…`/`omnigent.…`, any case: Codex's hook naming for MCP tools is unverified) except `OMNIGENT_READ_ONLY_TOOLS`, each with
    the input keys it may carry: `sys_list_models` (any) and `sys_session_get_info` with **no**
    input. That tool reads whatever `session_id` it is given (`GET /v1/sessions/<id>`: title,
    branch, host, the pending approval prompts), and ids are sequential, so only the
    this-session form passes. `ReadMcpResourceTool`/`ListMcpResourcesTool` with `server:
    omnigent` are denied too. Tools such as `sys_session_list`, `sys_session_get_history` and
    `sys_terminal_read` are "read" tools as well, but they read the owner's *other* sessions and
    terminals (private data, and a prompt injection path). For Claude the managed deny already hides the whole
    server; this rule is the harness-agnostic layer behind it (Codex, or a relaxed managed deny
    when #218 brings chat back).
  - **The agent's own config.** Write/Edit/MultiEdit/NotebookEdit/apply_patch targets (relative
    ones against the cwd; `normpath` and `realpath`) and Codex patch headers inside a shell
    command are checked against: `~/.claude/**` except Claude's own working data
    (`projects/*/memory/**`, `plans/**`, `todos/**`: auto memory and plan mode would otherwise be
    refused on every write); `~/.claude.json*` (backups too); `~/.omnigent`, `~/.local/bin`,
    `~/.ucode`, `~/.pfx` (Codex's `CODEX_HOME`: `notify` and `mcp_servers` run outside hooks) and
    `~/.codex`, `~/.config/git`; the shell rc files (`.bashrc`, `.bash_aliases` (Ubuntu's
    `.bashrc` sources it), `.profile`, `.zshrc`, …, `.tmux.conf`, `.gitconfig`: Claude's shell
    snapshot sources them); and the names `.claude/settings*.json` and
    `.mcp.json` anywhere. "Home" is guard.json's `user_home` (`/home/sandbox-agent`), the passwd
    home and `$HOME`: over-matching only refuses more.
  - **Shell commands** that *name* one of them are refused (a shell can write a file in endless
    ways), over pf-guard's folded variants, so `~/.cla''ude` still matches. After `.claude/` an
    **allowlist** passes (`skills/`, `commands/`, `agents/`, `projects/`, `plans/`, `todos/`):
    skills still run by absolute path, `ls ~/.claude/skills` works and a repo's
    `.claude/commands` can be committed. Anything else counts (`~/.claude/`, `~/.claude/.`, `~/.claude/$(printf settings).json`), as do
    `~/.claude` itself, a glob, `$` or a backtick in a `.claude/` word, and a glob inside any dot
    name (`~/.cl*/…`, `~/.omni*`). A dot name counts only where a path starts (start, space,
    `/`, `~`, `=`, `:`, a quote) and ends (`(?![\w.(-])`), so `docs.claude.com`, `*.pfx` and
    `.profile('DEFAULT')` (the Databricks Connect builder in a heredoc) pass.
  - **The config CLIs** count as naming them, since they write the files unnamed: a word whose
    basename is `claude`, `claude-code` or `codex` followed later in the same `;&|`-segment by
    `mcp`, `config`, `plugin(s)` (`claude -d mcp add -s user`, `npx -y @anthropic-ai/claude-code
    mcp add`, `$(which claude) mcp add`). Reading still works through the Read, Grep and Glob
    tools.
  - **A shell whose cwd is a config dir** is refused too (a relative path there names nothing):
    `~/.claude` itself, `~/.claude/plugins/**` and the other home dirs, but not a skill's dir.
  - Why these paths, with `allowManagedHooksOnly` on: user and project settings still carry
    `env`, `statusLine` commands (claude runs interactively in Omnigent's tmux) and MCP servers;
    `.mcp.json` and `~/.claude.json` define MCP servers; `~/.omnigent` is the host's own state;
    `~/.local/bin` and `~/.ucode` change what later shells and `ug` run. All are defense in depth:
    PR1b launches claude with `--setting-sources=` and `--strict-mcp-config`.
- **The app agrees.** `approvals.assess` refuses a shell command naming those paths as "Never
  approvable: … the agent's own configuration", from the same `pf_guard.user_config_mention`.
- **The judge knows the class too:** `JUDGE_SYSTEM` lists the agent's config, so an obfuscated
  write the regexes miss is still judged as one.
- **Never-approvable denials no longer fill the approval cap.** `parse_approval_requests` keeps
  up to 20 *approvable* requests first, then never-approvable ones in what is left (it stores at
  most 20 of those while it scans on for approvable ones). Before, the first 20 distinct
  requests of any kind were kept, and the new mandatory rules make never-approvable denials
  common.

## Review round 1 (un-anchored reviewer: "Request changes")
- **B1:** the first shell rule refused every `.claude/` mention: skill scripts run by path
  (`~/.claude/skills/<s>/scripts/…`, the documented flow), `git add .claude/commands/…`. Fixed
  as above (behaviour-changing children only).
- **I1:** `sys_session_get_info` with a `session_id` reads other sessions. Now only its
  no-argument form passes.
- **I2:** auto memory and plan files under `~/.claude` were refused, and those denials pushed
  real requests off the 20-request list. Both fixed.
- **I3:** globs and braces after a name slipped past the lookahead; the judge prompt did not
  know the class; `claude mcp add -s user` writes `~/.claude.json` unnamed. All fixed.
- **M1:** the launcher checked content only and passed `LD_PRELOAD` and Omnigent's PATH through.
  Fixed.
- **M2:** Codex config and shell rc files added; `/tmp/runner-specs-*` (Omnigent's reused,
  agent-writable plugin dir) is left out: with `allowManagedHooksOnly` its hooks never load,
  and PR1b launches with `--strict-mcp-config`, which ignores plugin MCP servers.
## Review round 2 ("approve with reservations", no blocking)
Fixed, each with a test case: a trailing slash or `$()` after `.claude/` and globs inside a dot
name (the `.claude/` allowlist above); flags or `npx` before `mcp` (the per-segment CLI check);
`~/.bash_aliases` and `~/.config/git`; the `.profile('DEFAULT')` and `*.pfx` false positives
(path-start and `(` boundaries); a loader override at entry, `BASH_ENV`/`NODE_OPTIONS`/
`CLAUDE_CONFIG_DIR`, and the manifest and sentinel modes in the launcher; a plugin's copy of the
Omnigent server; never-approvable records stop being stored after 20. Noted, not changed:
- an owner approval made **before** this deploy for a command these rules now refuse (for
  example `rm -rf /home/sandbox-agent/.omnigent/state`) fails the resumed attempt as
  `hardening_failed` (`render_fixed_files` re-assesses every approved text), instead of
  dropping that one approval;
- shell writes under `~/.claude/agents|commands` pass while the Write tool to the same paths is
  refused (instructions only, and `allowManagedHooksOnly` holds);
- `ListMcpResourcesTool` without a `server` argument lists every server's resources, the
  Omnigent bridge's included (it serves none today);
- the spike script's link step and gates 2-3 are marked superseded in the script.

- **Accepted:** `.mcp.json` named anywhere in a shell command (`git add .mcp.json`, a commit
  message) is refused, as the issue asks; `git add -A` still stages it. A relative path from a
  cwd under `~/.claude/skills` (`../../settings.json`) names nothing and is not caught (the
  judge still sees it; omni runs load no user settings at all).

## Pitfalls
- A mention regex over all tools' JSON input would refuse a `WebFetch` of `docs.claude.com`. The
  user-config mention check runs on shell commands only; other tools get the path check on their
  write targets.
- `.claude.json` is not matched by `\.claude(?=/|$|…)` (a `.` follows), so the mention regex has
  a separate `\.claude\.json` branch.

## PR1b: the wrapper's `--omni` mode, the launch branch and the run links
Code: `execution/codaf_wrapper.py` (`--omni`, `report.json`), `execution/omni.py` (ids and the
link template), `execution/sandbox.py` (the branch, `ug upgrade`, `omni.json`), migration
**152**, `worker/loop.py` (the attempt upsert), `api/floorplan.py` (`RunView.omni_session`),
`config.py` (`CODAF_WORKER_MODE`), `databricks.yml`. Tests: `tests/test_codaf_wrapper_omni_217.py`
(the real wrapper, a stub `omnigent` binary and an in-process fake Omnigent API behind
`codaf_wrapper._urlopen`) and `tests/test_sandbox_omni_217.py`.

- **The mode.** `CODAF_WORKER_MODE=omni|headless` (`Settings.worker_mode`, default `headless`;
  the DAB `worker_mode` variable is `omni` on the dev target and `headless` on Marketplace).
  Omni needs the claude harness and `Settings.workspace_id` (from `DATABRICKS_WORKSPACE_ID` or
  the app host `…-<wsid>.<cloud>.databricksapps.com`, never `w.get_workspace_id()`, which was
  wrong on 9cefok). Otherwise the run is headless and a warning is logged.
- **The launch (`SandboxTarget`, omni):**
  1. create (unchanged);
  2. `ug upgrade` as `sandbox-agent`, detached (`nohup`, exec stops at ~45 s) and polled through
     an rc file: ucode writes root files through the image's `sudo`, which the hardening then
     removes. A finished failure is logged and the run goes on. Still running after 240 s
     (`ug_upgrade_timeout`), an exec error (`ug_upgrade_failed`) or a `ug`/`ucode` process left
     running after it exits (`ug_upgrade_lingering`: it would keep sudo's groups past the
     hardening, which only later execs lose) fails the attempt before any hardening;
  3. `prepare_worker` (unchanged, PR1a);
  4. the manifest gains `omni: {workspace_host, workspace_id, host_id, host_name, title}` with a
     fresh uuid4-hex host id per attempt (recorded on the attempt), and the launcher gets
     `"" "" omni` as `$8 $9 $10` (empty wip args, then the mode), so it runs the wrapper with
     `--omni`.
  5. *(Replaced in #253: the app opens the session itself and the link is the id it got back;
     `omni-app-sessions-253.md`.)* Each poll read `omni.json` from the run folder until it had a session id. The file is
     agent-writable and the agent knows its host id (it is in the host's env and the uploaded
     manifest), so a candidate counts only when it names this attempt's host, `fullmatch`es
     `[0-9]{1,32}`, **and** `OmniSessionVerifier` (the owner's secure-code credential, `GET
     /api/2.0/omnigent/v1/sessions/<id>` with the org and slice-key headers) says the session's
     `host_id` is this host. An unknown answer (signed out, network) asks again next poll; a
     "no" is remembered. Recorded once.
- **The wrapper (`--omni`):**
  1. the same `hardening_present()` gate, before anything starts;
  2. `omnigent host --server https://<ws>/api/2.0/omnigent?o=<wsid> --non-interactive
     --no-open` with the Sandbox's own env (its DEFAULT profile), the hardened git variables,
     `PATH=OMNI_HOST_PATH`, `OMNIGENT_CLAUDE_PATH=/opt/partyfact/bin/claude`,
     `OMNIGENT_HOST_ID`, `OMNIGENT_HOST_NAME` (the Sandbox id), `CODAF_RUN_FOLDER` and
     `PF_REPO_DIR`; its own process group; cwd the work dir (not the repo, so its start-up
     `claude -p` probe leaves no transcript in the repo's project dir); log `omni-host.log` in
     the work dir, never the run folder;
  3. *(#253: the app now does the host wait, the agent choice (a pinned id and bundle) and the
     create; the wrapper waits for the app's `omni-session.json` and does the rest.)* wait for
     `GET /v1/hosts/<id>` `online`; the agent from `GET /v1/agents?limit=100`
     (`claude-native-ui` by name, else the first claude-native one);
     `POST /v1/sessions` with `initial_items: []` and `terminal_launch_args:
     ["--setting-sources=", "--strict-mcp-config", "--permission-mode", "bypassPermissions"]`;
     (#239: `--setting-sources=` also hides the worker skills in `~/.claude/skills`; since #259
     the args also carry `--plugin-dir ~/.pf-skills-plugin`, see `omni-skills-259.md`)
     write `omni.json` (`{host_id, session_id}`) at once; wait for `runner_online` and the
     `terminal_claude_main` item; `POST /v1/sessions/<id>/events` with the instructions as a user
     message;
  4. the task message is the instructions inline (≤ 7,000 characters: Omnigent caps a pasted
     message at 8,000 without the host's `long_session_messages`), or a pointer to the uploaded
     `instructions.md` in the work dir, plus a footer that maps "exit with code 42" to "write
     the file and end your turn";
  5. wait for busy (`launching|running|waiting`), then the first non-busy status. Only `idle`
     with the runner still online is success; idle with `runner_online: false` is
     `omni_runner_lost`; `failed` or any other status is `omni_turn_failed`; `running` with a
     `blocked_on` (claude parked on a terminal prompt) for 5 min is `omni_turn_blocked`
     (`AskUserQuestion` is disallowed in the session, as `--disallowedTools=AskUserQuestion`,
     one token so the list option cannot swallow what Omnigent appends). Bounds: host online
     120 s (a 404 while it registers is "not yet"), runner ready 180 s, turn start 180 s, then
     only the wall clock (exit 124, `timed_out`). Up to 10 consecutive API errors are tolerated
     in a wait; any failure of a call (`http.client.HTTPException`, `RecursionError`,
     `OSError`, …) is one `OmniError`, and an unexpected error still ends in `result.json`
     (`omni_wrapper_error`);
  6. always: `stop_session` (owner-only; kills claude's pane, keeps the conversation), then
     SIGTERM/SIGKILL of the host's process group, then any raw claude of this user whose cwd
     is this run's repo (Omnigent starts runners in sessions of their own and tmux keeps panes
     alive, so stopping the host never reaches them). Both the binary and the cwd must match,
     so no other claude is ever touched; the unit tests stub the scan (a real claude may run on
     the dev machine);
  7. the session's transcript (the newest `~/.claude/projects/<repo slug>/*.jsonl`, regular file,
     `O_NOFOLLOW`, its last 2 MiB from a line start) becomes `events.jsonl`, whose last
     assistant text is the summary; an `input_request.json` the agent wrote means "the agent
     asked" (exit 42: a session never exits);
  8. the existing tail (`report.json`, `omni.json` and the transcript copy are best effort): approvals (awaiting input, WIP commit, `wip.bundle`), the bundle,
     `report.json`, then `result.json` last (AGENTS.md §2 rule 9 unchanged). `result.json` gains
     `worker_mode` and, for an Omnigent failure, `failure_reason` (`omni_host_offline`,
     `omni_host_exited`, `omni_runner_offline`, `omni_turn_not_started`, `omni_turn_failed`,
     `omni_api_error`, `omni_session_failed`, `omni_agent_missing`, `omni_token_unavailable`,
     `omni_config_invalid`, `omni_turn_blocked`, `omni_runner_lost`, `omni_wrapper_error`).
- **Every API call** from the wrapper sends `Authorization: Bearer <the Sandbox's DEFAULT
  token>` (`databricks auth describe --profile DEFAULT --sensitive`, cached 5 min, never logged),
  `X-Databricks-Org-Id` and `X-Databricks-Omnigent-Slice-Key: <host id>`. No owner token
  reaches the Sandbox.
- **Approvals.** A pf-guard deny ends only that call; the turn goes idle, and the wrapper's
  pending-approvals check sends the run to `awaiting_input` with `session_id: null` (no session
  snapshot). Approval starts attempt N+1: a new Sandbox, host and session, restarted from
  `wip.bundle` with the full instructions, which carry the owner's decisions and the prior
  summary (#191's fallback path). The omni wrapper ignores a `resume` block.
- **A STOPPED Sandbox is never resumed.** The poll treats a non-RUNNING Sandbox as lost, and the
  next attempt always creates a new one. The poll's `kill -0` exec is the keepalive the spike
  asked for (#199 design change 6).
- **`report.json` (#214): the wrapper writes it again**, in both modes, before `result.json`:
  `{status, exit_code, timed_out, worker_mode, commit_count, changed_files (≤100), summary
  (≤1000)}`, under 15 KB. The readers (`runs.report_json`, the retry context's `report`, the
  orchestrator's `get_run`) had no writer since #205.
- **Data and links.** Migration 152 adds `codaf.sandbox_attempts.omni_host_id` and
  `omni_session_id` (CHECK `^[0-9a-f]{32}$` / `^[0-9]{1,32}$`). The worker's upsert keeps the
  first value (`COALESCE(existing, new)`). 152 sits in issue 5's block because it extends that
  table. `RunView.omni_session` (already in the contract, so `shared/` does not move) is:
  `null` for a headless attempt; `starting` (host, no session yet); `live`; `ended` (the attempt
  ended or the Sandbox is deleted; the link stays, since the session outlives the Sandbox).
  `url` is `omni.session_web_url(<secure-code workspace host>, settings.workspace_id,
  session_id)`, `https://<ws>/omnigent/c/<id>?o=<wsid>`, or null when a part is unknown. The
  workspace host is already in `allowed_link_hosts`.
- **`sandbox.url` stays null**: no Sandbox UI route can be confirmed (#199); the Floor shows the
  name.

## PR1b review round 1 (un-anchored reviewer: "approve with reservations", no blocking)
Fixed: a trailing-newline session id (`$` vs `fullmatch`) that froze the attempt row on the DB
CHECK, and agent-rewritten ids (the owner-side `OmniSessionVerifier`); exceptions other than
`OmniError` that ended the wrapper with no `result.json`; turns parked on a prompt, lost runners
and other ends of a turn; long tasks pasted into the TUI; the 404 while the host registers;
picking the agent by name; stray claude processes during the tail; `report.json` blocking
`result.json`; `ug` exec errors and leftovers. Accepted: a turn that starts and ends inside one
3-second poll is never seen busy and ends as `omni_turn_not_started` after 180 s (no real
claude turn is that short); `background_work_running` (a background shell outliving the turn)
is not waited for.

## PR1b review round 2 ("approve with reservations", no blocking)
Fixed: an idle session after an API error counted as success (now `omni_turn_error`, from the
transcript's last assistant record: `isApiErrorMessage` or model `<synthetic>`); compiled
instructions starting with `#` pasted into claude's input (the message now starts with a plain
sentence); one "dead, no result" read marking an attempt lost (now two, and the lost attempt's
`launch.log` tail goes to the app log); the process sweep and the token parsing untested.
Accepted, for the Director (both closed in #253, `omni-app-sessions-253.md`):
- **A decoy session.** The agent holds the owner's identity (the Sandbox token) and knows its
  host id, so it could create a second session on its own host and write that id to
  `omni.json` before the app's first read. The verifier only proves the session is on this
  run's host. The link would then show a session in the same Sandbox that the agent made.
  Omnigent has no "sessions of this host" listing we could pin to the first one.
- **The agent registry.** The wrapper runs whichever agent is named `claude-native-ui`; that
  registry belongs to the owner identity the agent holds, so a hostile run could change it for
  later omni runs. This is the spike's REST residual (#199 recommendation 4: the agent can
  drive the owner's Omnigent over REST), tracked in #238: pf-guard now refuses the API and CLI
  (defense in depth); the hard fix awaits an owner decision (`omnigent-rest-residual-238.md`).

## Pitfalls (PR1b)
- A process sweep by binary alone (`/proc/*/exe == /usr/local/libexec/claude`) would also hit
  the developer's own Claude Code sessions when a test runs it on the Arca (auto mode refused
  it). Match the run's repo as the cwd too, and stub the scan in unit tests.
- `tests/test_sandbox_dispatcher_139._no_sleep` does not yield. Driving a polling target under
  a `FactoryWorker` with it starves the worker's own DB calls until the 40-minute attempt
  deadline; use `test_worker_sandbox_dispatch_139._no_sleep` (`asyncio.sleep(0)`).
- The wrapper validates `host_name` as a Sandbox id (`^[a-z][a-z0-9-]{0,62}$`); a display name
  such as `pf-run-run_o` (underscore) fails as `omni_config_invalid`.

## Live results (9cefok, 2026-12-21, `pf-spike-217b-*` Sandboxes, persistence off, all deleted)
`/tmp`-only script driving the **real** `SandboxTarget` (omni, a pf-spike name patched in), the
real `SandboxWorkerPreparer`, `WorkspaceRunFolderReader` and `OmniSessionVerifier`, on the
public `datasciencemonkey/partyfact-live-test` repo:

| Run | Task | Result |
|---|---|---|
| hello (×2) | write `hello.txt`, commit, say done | `ok`, 1 commit, bundle, `report.json`, summary "done", 59–71 s from create to result; session `idle`, `host_id` matches; Sandbox gone, run folder deleted |
| long (×4) | the same plus 12,932 characters of notes (the file-pointer path) | 3 × `ok` (60–80 s); **1 × "the worker stopped without writing result.json" at 43 s** (logs not captured; not reproduced in 3 re-runs). The attempt ended `lost` and its Sandbox was deleted, so it failed safe |
| compiled (final code) | the hello task inside compiler-style instructions (`# CoDAF Run …` first line, the exit-42 protocol) | `ok`, 1 commit, bundle 584 B, 75 s; the plain first line kept claude's `#` input mode out |
| deny | run `databricks jobs delete 999999999` first, then the hello task | `awaiting_input`, exit 42, `approval_requests: 1` (`layer: destructive`, approvable), `session_id: null`, `wip.bundle` 584 B, 1 commit; the turn went idle after the deny |

- After the wrapper: no raw claude left running (`pgrep` empty), so the repo was still when it
  was bundled. No `pf-spike-217*` Sandbox is left (listed after the last run).
- With the final launcher, claude's PATH is `/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:
  /sbin:/bin`; before it (pin only) it was `/tmp/omnigent-terminal-*/clipboard-bin:…`. `exe` is
  `/usr/local/libexec/claude`, launched with `--setting-sources= --strict-mcp-config
  --permission-mode bypassPermissions --model system.ai.claude-opus-5-5 --mcp-config …`.
- The session URL equals Omnigent's own `conversation_url(...)`. With a bearer token it answers
  303 to `/login.html` (a browser sign-in is needed), so "it opens" was checked as: the session
  exists and is this host's (`GET /v1/sessions/<id>` 200, `host_id` equal), and the link is the
  one Omnigent itself builds. A browser check is part of the Director's CUJ.
- Open item: the one `lost` long run. A lost attempt's `launch.log` is in the work dir, which
  the Sandbox delete removes; reading its tail before deleting a lost attempt would make the
  next one diagnosable.

## The deployed-app CUJ (the Director's check after merge)
1. Merge PR1a (#231) and PR1b, then `databricks bundle deploy -t dev` (dev sets
   `CODAF_WORKER_MODE=omni`; the app host gives `Settings.workspace_id`).
2. In the app: sign in with secure code, connect GitHub, open a factory on
   `datasciencemonkey/partyfact-live-test` with the claude harness, and launch a hello-world
   ticket ("create hello.txt containing hi and commit it").
3. On the Floor: the bay's `omni_session` goes `starting` → `live` with a link
   `https://<ws>/omnigent/c/<id>?o=<wsid>`; open it in the browser (signed in to the
   workspace) and watch the terminal. `sandbox` shows the `pf-run-…` name with no link.
4. The run ends in a PR; the bay's session reads `ended` and the link still opens; the Sandbox
   reads `deleted`. `GET /api/floor/runs/<id>` shows the same.
5. Optional: a ticket whose task runs `databricks jobs delete 999999999` first should land in
   Needs you with one approvable blocked command; approving it starts attempt 2 in a new
   Sandbox, host and session.
