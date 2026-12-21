# The built-in skill pack: on by default, one owner switch to turn it off (#280)

Builds on `builtin-skills-on-264.md` (chat serves the bundle), `omni-skills-259.md` and
`headless-isolation-239.md` (the `~/.pf-skills-plugin` every claude launch loads).

## The owner's decision (2026-12-21)
- "It should be their option to turn it off, not turn it on."
- "This is not for every built-in skill… It's a whole skill pack." and "It's either at the
  highest level or not."

So there is **one switch for all 57 built-in skills**: no per-skill switch and no per-group
(Databricks / Partner) switch. Owner-added skills get no switch either: they already have
Remove, and the owner put them there.

## Storage
- The table is `codaf.builtin_skills_settings` (migration 192, in build-plan issue 9's skills
  block). It is keyed by `owner_user`, carries `team_id`, `launched_by` and `factory_id` like
  `skills_settings`, and holds `enabled`.
- **No row means on.** The route upserts the row, so the same value twice changes nothing.
- `owner_user` is the bound owner's proxy id, `request.scope["state"]["owner_user"]` (the
  `X-Forwarded-User` the trust boundary matched). The chat turn's `owner_user` is the same value.

## Chat (`skills/mcp.py` `skills_tool_call`)
- The switch is read only for `list_skills` or a built-in name. A load of a UC skill does not
  read it.
- **Off:**
  - `list_skills` answers `built_in: {"status": "off", "note": …}`, and the UC half is unchanged.
  - `load_skill` and `read_skill_files` on a built-in name (folder or SKILL.md name) answer
    `Built-in skill <id> is off: the owner turned PartyFact's built-in skills off`.
- **The names stay reserved while off.** A UC skill under a built-in's name is still left out
  of the list and is never loaded.
- **A failed read fails the tool.** `_json_tool` answers `list_skills failed (<Type>)`. Chat
  never serves a skill the owner may have turned off.

## Runs: read at Sandbox prepare, on the app side
- `SandboxWorkerPreparer.builtin_skills_on(run_id)` is wired in
  `worker_bootstrap.build_prepare_worker`. It reads the switch of the owner who launched the
  run: `codaf.runs.launched_by` joined to the setting (`store.builtin_skills_enabled_for_run`).
  - **Why by run, not by `ctx.owner_workspace_user`:** the preparer only knows the owner's
    workspace userName (an email, used for `/Workspace/Users/<u>` paths). Every owner-keyed row
    uses the proxy id, and the two differ. The run row carries the right id.
  - The Sandbox never reads Lakebase.
- **Off:** the archive holds only the owner's published added skills
  (`build_worker_skills_archive(track, extra, builtin=False)`).
  - Every vendored folder name (`archive.BUILTIN_FOLDERS`) stays reserved for added skills, on
    or off and on any track. An added `databricks-apps` never takes a built-in's place.
- **A failed read fails the attempt** (`hardening_failed: couldn't read whether the built-in
  skills are on (<Type>)`). Neither choice is silently wrong: a run neither gets skills the
  owner turned off nor quietly runs without the default ones. The added-skills read stays
  lenient, because the run still gets every vendored skill without it.
- **A run already going is unchanged.** Only prepare reads the switch. A retry is a new
  attempt, so it follows the current switch. Omni sessions go through the same preparer.
- **Bug avoided in `SKILLS_SH`:** with no skill names, `find "$@" -type f` searches `.` (GNU
  find's default). It would then list whatever the image left in `~/.claude/skills`, and
  `check_skills_listing` would fail the attempt. The script now skips `find` when `$# -eq 0`.
  - An empty USTAR `.tar.gz` (Python `tarfile` with no members) extracts with GNU tar, exit 0.
    This was checked locally.
  - The plugin dir is still made, because every claude argv passes `--plugin-dir
    ~/.pf-skills-plugin`.

## API (additive contract)
- `PUT /api/agent/builtin-skills` with `{"enabled": <bool>}` returns 200 `{"enabled": <bool>}`.
  - `enabled` is a `StrictBool`, so `"no"`, `0`, a missing key or an extra key get 422.
  - It is owner-scoped through `TrustBoundaryMiddleware` (owner, JWKS, Origin, CSRF). The route
    audit covers it with no allowlist entry.
  - It needs no secure-code sign-in and makes no UC call: it is a Lakebase setting only.
  - It emits the audit event `builtin_skills_set`.
  - It lives in its own module, `api/builtin_skills.py`, so it stays clear of `floorplan.py`.
- **`GET /api/agent` `builtin`:**

  | Field | Meaning |
  |---|---|
  | `state` | `on` or `off` |
  | `can_turn_on` | true while off |
  | `can_turn_off` | new, required but nullable (additive); true while on |
  | `count` | always every skill in the pack (57) |

- Every built-in `SkillView` follows the pack: `in_use` or `off`, with `status_reason` null. The
  sheet shows `status_reason` only for `failed`. UC "off" rows are null too.
- There is no per-skill 404 any more: there is no per-skill route.

## Frontend follow-ups (fe lane)
- **Add the pack switch.** Call `PUT /api/agent/builtin-skills` from `agentAct`, then read the
  view again. The copy: "Off: new runs and the agent in chat won't use it." There is no "Turn on
  built-in skills" box.
- **Interim trap.** `SkillList` shows `BuiltinBox` whenever `builtin.state !== "on"`. Its "Turn
  on built-in skills" button is enabled by `can_turn_on`, which is now true while the pack is
  off, and it calls `POST /api/skills/publish-vendored`. That shares the pack to UC; it does not
  turn the pack on.
  - Today only a direct API call can turn the pack off, so no one reaches this.
  - The fe PR must still replace or delete `BuiltinBox` and `turn_on_builtin`
    (`builtin-skills-on-264.md` lists the rest).
- `agent.fake.ts` needs `can_turn_off`, and `npm run api:gen` picks up the new path and fields.
