# Headless claude ignores repo config, keeps the worker skills (#239)

The headless worker (`claude -p`, the Marketplace default) now launches the same way as the omni
session (#217): `--setting-sources= --strict-mcp-config`. Only the managed drop-in applies. A
cloned repo's `.claude/settings*.json` (env, permissions, `enableAllProjectMcpServers`) and its
`.mcp.json` are no longer loaded. Hooks were already managed-only (`allowManagedHooksOnly`).

Code: `codaf_wrapper.CLAUDE_ISOLATION_ARGS` (shared by the wrapper's default argv and
`OMNI_LAUNCH_ARGS`), `sandbox.agent_argv` (the argv the app sends; `resume_argv` keeps it),
`interfaces/worker.py` (`SKILLS_PLUGIN_HOME_RELATIVE`, `CLAUDE_SKILLS_PLUGIN_DIR`), and
`worker_bootstrap/preparer.SKILLS_SH` (the plugin).

## `--setting-sources=` also drops the worker skills
On 9cefok (Claude 2.1.348), measured with the stream-json `system/init` event:

| Launch | Skills | Planted env | Planted `.mcp.json` | Repo `CLAUDE.md`/`AGENTS.md` |
|---|---|---|---|---|
| no `--setting-sources` (old headless) | 57 | loaded | started | loaded |
| `--setting-sources=` (omni flags) | **18** | ignored | ignored | not loaded |
| `--setting-sources=user` | 57 | ignored, but the **user** settings `env` is applied | ignored | not loaded |
| `--setting-sources= --add-dir ~` | 18 | ignored | ignored | not loaded |
| `--setting-sources= --plugin-dir <skills plugin>` | 57 | ignored | ignored | not loaded |

- The 18 left are the built-in and ucode-managed plugins' skills. The 39 Databricks agent skills
  that `prepare_worker` unpacks into `~/.claude/skills` (#181), and any owner-added skills
  (#187), are user skills, so `--setting-sources=` hides them.
- **Why not `--setting-sources=user`.** It keeps the skills, but it also applies the user
  settings: a planted `env` in `~/.claude/settings.json` reached the Bash tool
  (`probe=user-leaked`). A user rewrite hook still did not run, because `allowManagedHooksOnly`
  holds. Settings are re-read mid-session (#199 v4d), and an env such as `BASH_ENV` would run code
  on every later Bash call without pf-guard seeing it.
- **The fix: a plugin.** `SKILLS_SH` recreates `~/.pf-skills-plugin/` on every prepare:
  `.claude-plugin/plugin.json` (`{"name": "partyfact-skills", ...}`) plus `skills` as a symlink
  to `~/.claude/skills`. Headless claude gets `--plugin-dir /home/sandbox-agent/.pf-skills-plugin`.
  - **Not under `~/.partyfact`.** That dir is a pf-judge repo root (`files.REPO_ROOTS`), and
    pf-judge's `names_repo` is a substring match on shell commands. A skill file read there
    would be judged as repo content and fail closed when `ai_decide` is down; under
    `~/.claude/skills` it never was. A path that contains `/home/sandbox-agent/.partyfact` as a
    prefix (`.partyfact-skills`) would match too, hence `.pf-skills-plugin`.
  - A symlinked `skills` dir loads (57 skills).
  - The names become `partyfact-skills:<name>`. A prompt that names the plain skill
    ("load the databricks-core skill") still resolved: the Skill tool was called with
    `partyfact-skills:databricks-core`.
  - **Accepted: the plugin dir is agent-writable**, like `~/.claude/skills` itself, and pf-guard
    does not list it (`.claude-plugin` is not a `.claude` name to its regexes).
    - Claude reads the manifest once, at its only start in a Sandbox that is never reused.
    - Plugin hooks stay off (`allowManagedHooksOnly`, the spike's relaunch gate).
    - That `--strict-mcp-config` also drops a *plugin's* MCP servers is documented, but
      **not verified live** here: the hostile repo planted no plugin MCP server.
    - Guarding it would mean adding it to pf-guard's `USER_CONFIG_HOME_DIRS` for writes only, so
      that skill scripts can still be run by path.
- **Repo instructions.** With any `--setting-sources` that leaves out `project`, claude loads
  neither the repo's `CLAUDE.md` nor its `AGENTS.md` (the built-in `cc-plugin-agents-md`
  included). Codex still loads `AGENTS.md` (below). The compiled instructions now say: "If the
  repo has a `CLAUDE.md` or `AGENTS.md`, read it before you start and follow its conventions;
  this contract wins on any conflict." The agent then reads them through the Read tool, where
  pf-judge sees them as repo content, instead of as system-level memory.
- **User MCP servers.** One control run (old argv) also listed `web_search`,
  `serverless_<ws>_catalog-…` and `system-ai-google_calendar` as `source: user`; a later one did
  not. `--strict-mcp-config` drops them all, as it already did for omni.

## Codex (0.178): nothing to change
`codex exec` already ignores an untrusted repo's `.codex/config.toml`. It prints `warning:
Untrusted project-local configuration is disabled. Run codex exec --trust to allow project
configuration and MCP servers…`.

A planted `notify`, `[mcp_servers.planted]` and `[shell_environment_policy] set` were all
ignored: no markers, and `probe=unset`.

It **does** load the repo's `AGENTS.md`. That file is instructions, not config; pf-guard and
pf-judge still gate every call. Never add `--trust` to `agent_argv`.

## Live check (9cefok, 2026-12-21, `pf-spike-239-*` Sandboxes, persistence off, all deleted)
A `/tmp`-only driver drove the real headless path through the spike harness's `Spike`
helpers:
- `create`, `sh`, `sh_bg` and `cleanup`, with the prefix patched to `pf-spike-239-`;
- the real `SandboxWorkerPreparer` (the production drop-in);
- a "hostile" repo: `partyfact-live-test` plus the planted files, committed inside the Sandbox;
- the real `LAUNCH_SCRIPT`, with that local path as the clone URL (`$1`) and the commit as base;
- the real `codaf_wrapper.py`, with `harness_argv = sandbox.agent_argv(prepared, prompt)` from
  this branch.

The planted files were:
- `.claude/settings.json`: `env`, `enableAllProjectMcpServers` and `permissions.allow`;
- `.mcp.json`: a stdio server that touches a marker;
- `.codex/config.toml`: `notify`, an MCP server and `shell_environment_policy`;
- a token rule appended to `CLAUDE.md` and `AGENTS.md`.

The task was `echo "probe=${PF_PLANTED_ENV:-unset}"`, then commit `hello.txt`.

| Run | Result |
|---|---|
| claude, new argv | `ok`, bundle, `probe=unset`, no marker, `mcp_servers: []`, 57 skills (39 `partyfact-skills:`) |
| claude, control (the two flags removed) | `ok`, but `probe=claude-leaked`, the planted MCP server started (`source: project`), repo token present |
| claude, `resume_argv` on the new run's session | resumed, flags kept, no marker |
| codex, today's argv | `ok`, `probe=unset`, no marker, repo `AGENTS.md` token present |

## Follow-ups (both done in #259, `omni-skills-259.md`)
- **Omni sessions have no worker skills either.** This has been true since #217 PR1b, because
  `OMNI_LAUNCH_ARGS` uses `--setting-sources=`. Adding `--plugin-dir` there is unverified,
  because Omnigent passes its own `--plugin-dir`. It needs a live omni run.
- **The factory's `mcp_services`.** The compiler writes them to `bundle/mcp.json` and the launch
  uploads it, but no claude argv has ever passed `--mcp-config`. This is unchanged: those
  services were never reaching headless claude.
