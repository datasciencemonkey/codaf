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
    so the launcher repeats the wrapper's gate: the sentinel exists and `sha256sum --check
    --strict` passes on `installed.sha256` (which lists the launcher too), else exit 3 and claude
    never starts. Then `exec /usr/local/libexec/claude "$@"` (the raw binary, never the ucode
    shim).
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
  - **Omnigent MCP tools.** Every `mcp__omnigent__*` tool except `OMNIGENT_READ_ONLY_TOOLS`
    (`sys_session_get_info`, `sys_list_models`: they read only this session's own facts). Tools
    such as `sys_session_list`, `sys_session_get_history` and `sys_terminal_read` are "read" tools
    too, but they read the owner's *other* sessions and terminals (private data, and a prompt
    injection path), so they are denied. For Claude the managed deny already hides the whole
    server; this rule is the harness-agnostic layer behind it (Codex, or a relaxed managed deny
    when #218 brings chat back).
  - **The agent's own config.** Write/Edit/MultiEdit/NotebookEdit/apply_patch targets (relative
    ones against the cwd; `normpath` and `realpath`), Codex patch headers inside a shell command,
    and the shell's cwd are checked against `~/.claude/**`, `~/.claude.json*` (backups too),
    `~/.omnigent/**`, `~/.local/bin/**`, `~/.ucode/**`, and the names `.claude/settings*.json` and
    `.mcp.json` anywhere. "Home" is guard.json's `user_home` (`/home/sandbox-agent`), the passwd
    home and `$HOME`: over-matching only refuses more.
  - **Shell commands** that *name* one of those paths are refused outright (a shell can write a
    file in endless ways). The check runs over pf-guard's folded variants, so `~/.cla''ude` still
    matches; a lookahead keeps hosts such as `docs.claude.com` out. Reading still works through
    the Read, Grep and Glob tools, and the deny reason says so.
  - Why these paths, with `allowManagedHooksOnly` on: user and project settings still carry
    `env`, `statusLine` commands (claude runs interactively in Omnigent's tmux) and MCP servers;
    `.mcp.json` and `~/.claude.json` define MCP servers; `~/.omnigent` is the host's own state;
    `~/.local/bin` and `~/.ucode` change what later shells and `ug` run. All are defense in depth:
    PR1b launches claude with `--setting-sources=` and `--strict-mcp-config`.
- **The app agrees.** `approvals.assess` refuses a shell command naming those paths as "Never
  approvable: … the agent's own configuration", from the same `pf_guard.user_config_mention`.

## Pitfalls
- A mention regex over all tools' JSON input would refuse a `WebFetch` of `docs.claude.com`. The
  user-config mention check runs on shell commands only; other tools get the path check on their
  write targets.
- `.claude.json` is not matched by `\.claude(?=/|$|…)` (a `.` follows), so the mention regex has
  a separate `\.claude\.json` branch.
