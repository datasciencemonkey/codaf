# Omni sessions load the worker skills; workers load no factory MCP services (#259)

Two follow-ups from #239 (`headless-isolation-239.md`).

## 1. The skills plugin in omni sessions
Since #217 PR1b the omni session ran with `--setting-sources=`, which hides `~/.claude/skills`,
so it had none of the worker skills that `prepare_worker` unpacks. `OMNI_LAUNCH_ARGS`
(`execution/codaf_wrapper.py`) now carries `--plugin-dir /home/sandbox-agent/.pf-skills-plugin`
(the `partyfact-skills` plugin from #239) right after `CLAUDE_ISOLATION_ARGS`, like the headless
argv.

- **Omnigent's own `--plugin-dir` still loads.** claude's `--plugin-dir` is repeatable
  (`--plugin-dir A --plugin-dir B`, per `claude --help`). Omnigent appends its own after our
  `terminal_launch_args`. The live session argv (flag names only) was:
  `--setting-sources --strict-mcp-config --plugin-dir --permission-mode --disallowedTools --model
  --mcp-config --settings --append-system-prompt-file --plugin-dir`. The two plugin dirs were
  `/home/sandbox-agent/.pf-skills-plugin` and Omnigent's
  `/tmp/runner-specs-runner_token_<…>/<…>`. Its skills (`claude-native-ui:workflow`,
  `claude-native-ui:save-workflow`) were listed in both runs.
- **How to count skills in an omni session.** There is no stream-json `system/init` in
  Omnigent's interactive claude. Instead, read the session transcript
  (`~/.claude/projects/<repo slug>/<session>.jsonl`; the wrapper also copies its tail to the run
  folder as `events.jsonl`). Find its `attachment` record with `type: "skill_listing"` and
  `isInitial: true`: it has `skillCount` and the full `names` list.
- **Reading a live claude argv safely.** A watcher loop started right after `create` read
  `/proc/<pid>/cmdline` for `exe == /usr/local/libexec/claude`. The diagnostic exec printed only
  the flag names and the `--plugin-dir` values. Omnigent passes `--mcp-config` and `--settings`
  values that may carry credentials, so never print the raw argv.

- **Accepted: the plugin dir is agent-writable, and in omni claude can start again.** #239
  accepted `~/.pf-skills-plugin` being agent-writable because claude read it once, at its only
  start. Omnigent can relaunch claude in the same Sandbox, for example after a runner reconnect
  or when the owner types in the session. A relaunch reads an edited `plugin.json` or new plugin
  parts. This matches the exposure of Omnigent's own per-runner `--plugin-dir`, which is also
  agent-writable and reused (`omni-worker-217.md` M2). What such an edit can still change:
  - **Hooks: nothing.** Plugin hooks stay off under `allowManagedHooksOnly`.
  - **MCP servers: nothing.** `--strict-mcp-config` drops a plugin's `mcpServers`, verified
    below; this closes #239's open item.
  - **Only instructions:** skills, agents and commands.

  The option not taken is to guard writes to the dir in pf-guard (write targets only, so skill
  scripts still run by path).
- **Live: `--strict-mcp-config` drops plugin MCP servers** (`pf-spike-259-mcp-*`, bare Sandbox,
  persistence off, deleted).
  - A plugin's `plugin.json` declared a stdio server that only touches a marker file.
  - Raw claude was run as `claude -p … --output-format stream-json --verbose
    --setting-sources= --plugin-dir <p>`.
  - Without `--strict-mcp-config`: `system/init` listed `plugin:pf259probe:planted`
    (`source: plugin`) and the marker appeared.
  - With it: `mcp_servers: []` and no marker, while the plugin itself still loaded.

### Live check (9cefok, 2026-12-21, `pf-spike-259-*` Sandboxes, persistence off, both deleted)
A `/tmp`-only harness (the #250 pattern) drove the real omni `SandboxTarget`,
`SandboxWorkerPreparer`, wrapper, `WorkspaceRunFolderReader` and `OmniSessionVerifier`.
- It ran on the public `partyfact-live-test` repo, with track `connected_isv`, so 39 Databricks
  and 18 partner skills (57) were unpacked.
- The task: load the `databricks-core` skill with the Skill tool, write its first `# ` line to
  `skill.txt`, and commit.
- The control run uploaded a wrapper with the pre-#259 `OMNI_LAUNCH_ARGS`.

| Run | Skills listed | `partyfact-skills:` | Skill tool | Result |
|---|---|---|---|---|
| control (no `--plugin-dir`) | 15 | 0 | not called (no such skill) | `ok`, 64 s |
| fixed | **72** | **57, exactly the archive's names** | `partyfact-skills:databricks-core`, launched | `ok`, 74 s; `skill.txt` = `# Databricks` |

The other 15 names were identical in both runs, so adding our plugin dir displaced nothing. The
omni built-in set is 15 (the headless one in #239 was 18).

## 2. Factory `mcp_services`: not loaded into workers (decision)
`FactoryConfig.mcp_services` (default `["system.ai.genie_one_mcp"]`) was compiled into
`bundle/mcp.json` and uploaded into the Sandbox's work dir, outside the repo. No claude argv ever
passed `--mcp-config`, so it never reached an agent. Every claude launch keeps
`--strict-mcp-config` with no `--mcp-config` of ours. In omni, Omnigent's own `--mcp-config` is
its bridge, and the managed `deny: ["mcp__omnigent"]` hides it.

**Why not load them:**
- Workers already reach Genie One through the `databricks-data-discovery` skill and the
  Databricks CLI, where pf-guard checks the Bash call and pf-judge judges the output.
- A UC MCP server inside the worker would run the service's write tools, under the owner's
  identity, without the owner's say. The main agent treats every tool outside
  `DEFAULT_READ_ONLY_TOOLS` as a write that waits for a hash-bound owner approval (#184). In a
  worker, pf-guard (managed matcher `*`) would only run its regex layers and the model judge on
  the call's JSON input. A judged MCP call can never be owner-approved either: only plain shell
  commands are approvable (#191).
- The endpoint and its auth from inside a Sandbox were never verified. A static
  `Authorization` header in an MCP config would write the 1 h Sandbox token to disk.

**Removed:**
- the compiler's `mcp.json` and the manifest's `mcp_services` key;
- the upload of `mcp.json`;
- the now-unused `workspace_host` parameter of `RunBundleCompiler.compile` and `FactoryWorker`.

**Kept, then half removed:** the `FactoryConfig.mcp_services` field. #257's contract PR took it
out of `UpsertFactoryRequest` in `shared/openapi.json` (a value a client still sends is ignored,
never stored; `floorplan-contract-198.md`). The stored field in `codaf.db.repos.FactoryConfig`
stays, with its default, until a `be-` PR drops it.

**If this is ever wanted, it needs:**
- a generated `--mcp-config` with only allowlisted UC services, under `--strict-mcp-config`;
- a `headersHelper` running the token helper, never a static token;
- pf-guard rules for `mcp__<service>__<tool>` enforcing the read-only allowlist (writes denied,
  or routed to the #184 approval);
- a live check of `/ai-gateway/mcp-services/<svc>` from a Sandbox.
