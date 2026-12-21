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
    skills still run by absolute path, `ls ~/.claude/skills` works and a repo's `.claude/commands`
    can be committed. Anything
    else counts (`~/.claude/`, `~/.claude/.`, `~/.claude/$(printf settings).json`), as do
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
