# Built-in skills are on by default: chat reads them from the app bundle (#264)

Builds on `skills-mcp-187.md` (the Skills MCP, reserved names), `skills-asks-233.md` (the view
fields) and `partner-skills-181.md` (the vendored trees and the worker archive).

## Why they were "off"
Every run already unpacked all 57 bundled skills (`skills/archive.py`). The chat agent was the
exception: `list_skills`, `load_skill` and `read_skill_files` read only through the Skills MCP,
pinned to the owner's UC schema. So `GET /api/agent` said "off" until the owner chose a catalog
and published the 57 into it.

## What chat does now (`skills/builtin.py`, `skills/mcp.py` `skills_tool_call`)
- **A built-in name is served from the bundle and never looked up in UC.** It can be the folder
  name or the SKILL.md name. 18 partner skills have a SKILL.md name that differs from the folder
  (`u2m` is `databricks-isv-u2m`), and `reserved_skill_names()` already reserved both. It is now
  `builtin_names()`.
- **Reads go through the worker archive's walker** (`archive.vendored_skill_files`, formerly
  `_skill_files`). It reads regular files only, and a symlink anywhere in the skill fails the
  whole read. Each file is at most `MAX_SKILL_FILE_BYTES`, and the skill must have a SKILL.md.
  The agent's path is checked by `check_path` and then only used as a key among the walked
  files, so it never reaches the filesystem. A read that fails answers "Built-in skill <id>
  could not be read" and logs the exception type. The worker archive would fail on the same
  tree. The walk runs in `asyncio.to_thread`; the largest skill (`databricks-pipelines`) is
  about 1 MB.
- **The caps are the MCP path's.** `read_skill_files` takes 1 to `MAX_PATHS` (10) paths, all or
  nothing. Images are named and shown as `(binary file, not shown)`. Results go through the same
  `_json_tool` cap.
- **`list_skills` returns three keys:**
  - `unity_catalog`: `{skills}`, `{status: not_configured, note}`, or `{error}`, so a UC failure
    is reported and does not hide the built-ins.
  - `built_in`: one `- <id>: <description cut to 100 chars>` line per skill.
  - `note`.

  The UC entries under a reserved name are dropped (`_without_builtins`), together with their
  continuation lines, and the `Found N skill(s)` header is recounted.
  **Assumption:** the MCP's list text is `- <catalog>.<schema>.<id>: <description>`, as FakeUc
  writes it. The live format was not re-checked. If it differs, nothing is dropped, but loading
  still serves the built-in.

## Size measurements (the vendored trees at #264)
- **The list cap.** All 57 full descriptions are 26 KiB of JSON and first sentences are 9.6 KiB,
  both over the 8 KiB `MAX_TOOL_RESULT_BYTES`. `cap_tool_result` cuts JSON mid-string, so the
  model got broken JSON and lost the UC half. Lines of 100 chars are 7.3 KiB, and
  `list_skills` alone gets `LIST_SKILLS_MAX_BYTES` (16 KiB), so a 1024-char UC description still
  fits (the test parses the tool's real output).
- **Known limit, same as the MCP path:** `load_skill` keeps the 8 KiB cap. 45 of the 57
  SKILL.md files are over 8 KiB (median 13 KiB, max 47 KiB), so chat sees only their first
  8 KiB. The worker CLIs read the full files. A follow-up could add an offset or page
  parameter, or raise the cap for `load_skill`.

## The Agent view (`api/floorplan.py` `agent`)
- `builtin`: `state` is `"on"`, `can_turn_on` false, and `blocked_reason` and `failed_reason`
  null, signed in or not, with or without a catalog, and whatever the publish task or
  `vendored_status` says.
- Every built-in `SkillView` is `in_use`.
- `destination` is still the saved `catalog.schema` (or null).
- A UC row under any reserved name (folder or SKILL.md name) is left out of "From Unity
  Catalog", because chat never loads it.
- Only prose changed in `shared/openapi.json` (field descriptions). The compat check passes;
  `Literal["off", "turning_on", "on"]` keeps its members, because removing one is breaking.

## `POST /api/skills/publish-vendored`: kept
- Removing a path from `shared/openapi.json` is breaking (AGENTS.md §5 rule 11), so a `be-` PR
  cannot do it.
- The frontend still calls it (`agentActions` `turn_on_builtin`).
- It is still the one way to put the bundled skills in the owner's UC schema for other Skills
  MCP clients (e.g. `ug` or Genie Code on `<catalog>.partyfact_<user>`).
- It no longer changes `builtin.state`. To retire it: a `contract-` PR drops the path, then the
  route, `publish_vendored`, `vendored_bundles`, the `vendored_*` columns' writer and their
  tests in `test_skills_api_187.py` / `test_skills_publish_187.py`.

## Frontend follow-ups (fe lane)
- `SkillList` hides `BuiltinBox` whenever `state === "on"`, so with this backend the "Built-in
  skills are off." / "Turning them on adds N skills to …" box, the "Turn on built-in skills"
  button, its blocked reasons ("Sign in with a code first.", "Choose where skills are stored
  first.") and "Couldn't turn on built-in skills. Try again." never show. Delete them, together
  with `turn_on_builtin` in `agentActions`, `turnOnFailed` in `useAgentView`, AgentSheet's
  "Built-in skills are on. The agent in chat can read them now." line, and their tests.
- `BUILTIN_NOTE` ("Runs get these whether or not they're on … On, the agent in chat can read
  them too.") is no longer true. Say instead that every run and the agent in chat use them.
- `agent.fake.ts` (`builtinOnAt`, the `review` seed with built-ins off) and its scenarios should
  start with the built-ins on.
- `npm run api:gen` picks up the new field descriptions.
