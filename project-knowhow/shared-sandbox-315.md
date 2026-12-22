# Shared Sandbox: "Prefer same Sandbox when available" (#315, backend)

The backend for the shared-Sandbox half of
`docs/superpowers/specs/2026-12-22-open-chat-shared-sandbox-design.md` (#310). With the owner's
setting on (`mode: reuse`, the selected `pf-box-*`), a new run **joins** that Sandbox while it is
available, as its own worker; otherwise it gets a Sandbox of its own, deleted when that run
closes. **A run never waits**: the #290 one-at-a-time hold (`sandbox_hold`, `waiting_for`) is
gone, and `RunView.waiting_for_sandbox` is always null.

## Available (`codaf/worker/boxes.py`, `SharedBoxes.place`)
- The box is `ready`, has its hardening, and the target can reuse.
- Fewer than `SHARED_SANDBOX_CAPACITY` (4) active runs. Active = runs in it that are
  `dispatched`/`running`/`publishing`, plus `open`/`closing` chats in it
  (`reusable.active_run_ids`), plus runs this worker is cancelling or finishing there
  (`_cancelling_boxes`, `SharedBoxes.finishing`: the gap between the publish and the chat row).
- **No other run is preparing it** (`SandboxTarget.box_exclusive`): the first run into an empty
  box resets it (`kill -KILL -1`), and a restart re-hardens it with sudo back. A run that would
  join then gets its own Sandbox instead. The flag drops when the prepare ends.
- Running with less than `max(240 min, the run's wall clock)` before its 24 h cap: not available.
  The cap is counted from the platform's `update_time` (it changes on every stop and start, #290),
  parsed as RFC 3339; an unreadable one (the test fake's `t<N>`) counts as unknown, not as full.
- **Empty**: a stopped, restarted or drifted box is taken (`"take"`) and started and hardened
  again by the run, as #296 did. That is the only time it is.
- **With runs in it** (`"join"`): it must be RUNNING, on the boot it was hardened on
  (`updated_at == hardening.platform_updated_at`), not drifted (`SandboxTarget.box_drifted` →
  `SandboxWorkerPreparer.drifted`, a pure manifest comparison, no exec), and the run must be
  Claude (`can_join`: Codex reads the one `~/.agents/skills`). A drifted box with runs in it is
  hardened again only once it is empty.
- A box deleted outside PartyFact, found empty, is still "taken" so the run retires it with the
  #290 reason (the run fails, as before).

## The lock (no run joins as the last one resets)
`SharedBoxes.lock(sandbox_id)` (an `asyncio.Lock` per box, in the leader) covers two decisions:
- dispatch: `place` and the fenced queued → dispatched CAS (`_claim_queued`) that names the box in
  `runs.sandbox_id`; the dispatch waits at most `LOCK_WAIT_SECONDS` (5 s), then the run gets its
  own Sandbox;
- a run's end: "who else is active" and the exec (`end_run`).

Everything runs in the one leader process, so an in-process lock is enough.

## Each run its own worker
- **Folder and branch:** `~/.partyfact/<run>/` (repo, bundle, and `tmp/`, made by the wrapper,
  0700) and `codaf/<n>-<run>`, as before. **The launcher now `cd`s into the work dir**, so the
  launcher, its clone and the wrapper are found by their cwd.
- **Omni host:** its own `OMNIGENT_DATA_DIR` (`~/.omnigent/pf-runs/<run>`, 0700: under
  `~/.omnigent`, which pf-guard never lets the agent write or name) and a unique
  `OMNIGENT_HOST_NAME` (`omni.host_name`: `<sandbox id[:50]>-<host id[:12]>`). The #311 spike:
  a second host under one data dir exits, and a reused name takes the first host's row.
- **The run's id reaches the session's claude.** Omnigent's runner env is an **allowlist**
  (`omnigent/host/connect.py` `_build_runner_env`, image `0.26.0.dev0`): `CODAF_RUN_FOLDER` and
  `PF_REPO_DIR`, which the wrapper set since #217, never reached claude or its hooks (which is
  why #290 saw hook logs land in the box's folder). The host's
  `OMNIGENT_RUNNER_ENV_PASSTHROUGH=PF_RUN_ID,CODAF_RUN_FOLDER,PF_REPO_DIR` lists extra names; the
  runner's tmux pane inherits the runner's env (`inner/terminal.py`
  `terminal_pane_environment`, `inherit_env` true by default). Headless runs get `PF_RUN_ID`
  from `agent_env`.
- **Skills:** a joining run gets its own plugin, `~/.pf-skills-runs/<run>/` (`skills/` and
  `.claude-plugin/plugin.json`, `RUN_SKILLS_SH`), passed as `--plugin-dir` (headless argv, and
  the session's `terminal_launch_args` through `omni.launch_args`). Not under `~/.partyfact`:
  that is a pf-judge repo root, where reads fail closed. Skill names stay `partyfact-skills:*`.
  The shared dirs are refreshed only by the first run into an empty box (its reset empties
  them, and `~/.pf-skills-runs` too).
- **A joining run's prepare** (`prepare_reused(join=True)`): the same checks (boot id, drift,
  installed files so `hardening_present()` holds, the preflight, the work dir), then only its own
  skills. No reset, no shared skills, no `~/.claude/settings.json` (its content is the box's
  anyway). In the target (`_join_steps`) it never starts, restarts or hardens the box: a box that
  stopped, restarted or drifted since the dispatch fails that run (`shared_sandbox_changed`),
  and changed guardrails retire the box as before.
- **A join whose check cannot confirm the guardrails** while the platform says nothing changed
  (same state and `update_time`, but `check_reused` says `restarted`: another boot id, or sudo
  back; or it raises for changed files with sudo gone, not a Sandbox API hiccup): the runs in it
  are in an unhardened Sandbox. The target sets `box_unconfirmed`; the worker's
  `_record_box_changes` closes the box's open chats (`chats.SANDBOX_UNCONFIRMED`) and marks it
  `SharedBoxes.suspect`: no run joins it, and a run still on its first task there publishes but
  opens no chat (`ChatKeeper.can_open`) and ends alone. The next run that prepares it alone,
  once it is empty, clears the mark (`box_confirmed`: its reset ran and every check passed).
  The mark is in memory: an app restart forgets it (that run's checks still run).
- **Not that:** an API hiccup, a drift between the dispatch and the check (open chats keep the
  guardrails they started with), or the joining run's own prepare failing (its skills, say):
  only that run fails, the chats stay open.

## Ending a run (`SharedBoxes.end_run`, `reusable.run_end_argv`)
- Other runs active: `RUN_END_PY` under `/usr/bin/python3 -I` kills, as sandbox-agent, every
  process that carries `PF_RUN_ID=<run>` or `OMNIGENT_HOST_ID=<host>` in its env, or whose cwd
  is in the run's work dir. Tested for real against local processes.
- The last run: `reused_reset_argv("end")` (`kill -KILL -1`, Python's user site), as #290.
- Without the worker's view (a bare `SandboxTarget`): the run alone, never the whole box.
- Paths: the target's cleanup (finish, failure, timeout, cancel, the worker's stop), the chat's
  close (`_Link.end`, the host id from the chat's attempt row), and restart recovery
  (`_end_interrupted_in_reused`: the cut-off runs alone where an open chat is still in it).
- `RUN_END_PY` never follows a work dir an agent replaced with a link (`islink`: then it
  matches by env marks only), so ending one run cannot reach another's processes that way.
- **Accepted: concurrent ends skip the whole reset.** Two chats closing at once each see the
  other still `closing`, and the worker's `stop()` (a redeploy) sees every other run still
  `running`, so each ends alone and nothing clears Python's user site then. The next run into
  the empty box resets it at its start; a 24 h-cap restart in between boots with whatever the
  runs left in the home (the #290/#296 accepted residual, now somewhat more often).

## pf-guard's shared-Sandbox rule (`hooks/pf_guard.py`, `RunScope`)
Only with `shared_sandbox: true` in the root guard.json (every reusable box's). The run is
`PF_RUN_ID` from the hook's env, never the cwd. Without it nothing is the run's own: every
write and every shell command under the runs' folders is denied.
- **Write, Edit, MultiEdit, NotebookEdit, apply_patch** (and patch headers inside a shell):
  every target, by `normpath` and `realpath`, must be under the run's repo, run folder, tmp, or
  Claude's notes for its repo (`~/.claude/projects/<slug>/memory`). `~/.claude/plans` is shared,
  so it is denied there.
- **Shell:** denied when its cwd, or any path word in any `variants()` form, is in another
  run's folder or is a runs folder itself: `~/.partyfact`, the run folders' parent, and
  `~/.pf-skills-runs`. Words are expanded for `~`, `$HOME`, `$CODAF_RUN_FOLDER`, `$PF_REPO_DIR`,
  resolved step by step (split at `&&`, `||`, `;`, `|`, `&`, newlines) against every directory
  the shell may be in at that step: the cwd, then after each `cd`/`pushd` both with and without
  it (a `cd` can fail, and `;`, `||` or a pipe go on), except along a `&&` chain, which goes on
  only if it worked; a step's own words resolve from before its `cd` (at most 16 directories,
  else denied). Also by `realpath` (links planted earlier); `/Users/...` is also read as `/Workspace/Users/...`, and a glob whose
  fixed part is above a runs folder (`~/*`, `/home/*`) counts. A `.partyfact/<x>` or
  `.pf-skills-runs/<x>` anywhere names `<x>`; a bare `.partyfact` (prose in a commit message)
  is only resolved. A path through `/proc/<pid>/cwd|root|fd|exe` is denied (the shell resolves
  it, not the hook), and so is setting or unsetting `PF_RUN_ID`, `CODAF_RUN_FOLDER` or
  `PF_REPO_DIR` (a child agent started as another run, or without one).
- **Review round 1 found** the `cd` target taking the `;` with it (`cd ..; cd ..; cd run_b`
  passed); `&&`-only tests had hidden it. **Round 2 found** the opposite: resolving every word
  against every `cd` target in the command, its own included, denied a plain `cd ..` from the
  repo. Keep both kinds of cases: `;`, no-space, `pushd`, a `cd` that fails on purpose, and the
  everyday `cd backend && pytest -q && cd ..`.
- Two rounds of `cd x; cd ..` joined by `;` are denied (with the first `cd` possibly failed, the
  second `..` could be the run's work dir, and a third the runs' folder). Use `&&`.
- Mandatory and never approvable (`other_run_folder`), after the existing never-approvable
  checks, so those keep their own labels.
- **Not seen** (the judge reads them; the run's own bundle check shows what it changed): a
  script the agent writes and runs, a path built at run time (`$x`, `$(...)`), a link made in
  the same command (`ln -s .. up && … up/…`), `find ~` and other recursive walks from above,
  an inline script setting the run env (`os.environ['PF_RUN_ID'] = …`), and reads (the Read tool
  is not limited).
- `pf_common.log_folder` takes `PF_RUN_ID` first too, so a hook's log never follows a cwd the
  agent moved into another run's folder.

## Message the worker (#314) in a shared Sandbox
- The watcher reads "delivered" and the latest reply from
  `~/.claude/projects/<slug of the run's repo>/*.jsonl` (`messaging.TRANSCRIPT_PY`). Runs
  share one `~/.claude` (`CLAUDE_CONFIG_DIR` is unset, and each host has only its own Omnigent
  data dir), but each run's repo, and so its project dir, is its own: a run never reads a
  neighbour's transcript (`test_each_run_in_a_shared_sandbox_reads_its_own_transcript`).
- pf-guard counts another run's project dir (`-home-sandbox-agent--partyfact-<run>-repo`) as
  that run's folder, so a shell command cannot plant prompts or replies in it. Run ids that
  differ only in `_` against `-` would share a slug; PartyFact's are `run_<12 hex>`.

## The contract
`ReusableSandboxView.active_runs` (the set above, from Lakebase) and `capacity` (4) are filled.
Prose only otherwise (`check_contract_compat`: no breaking change).

## Pitfalls
- **The bootstrap script is now over one argv's 128 KiB** (134,664 bytes: pf-guard is 62 KiB
  base64'd). Production uploads it and runs `sudo /bin/bash <file>`; the #140 test ran it with
  `bash -c`, which fails with `Argument list too long`. The test now runs it from a file.
- The #139 rig's resolver is a plain function, so the shared-Sandbox decision reads the Sandbox
  client and the drift check from the target, not the resolver.
- In tests, tickets that share paths are held by the Gate (`file_overlap`) before any Sandbox
  decision: give the runs disjoint paths.

## Live CUJ (9cefok, 2026-12-22): 6 of 6 gates PASS
`uv run --no-sync python scripts/spikes/shared_sandbox_cuj.py --profile 9cefok --out
.factory/shared-sandbox-cuj-315` (about 2.5 min), run as a background process, not the
deployed app. One `pf-spike-315-ed0e1f5d` Sandbox (persistence off, idle 3600 s), deleted in
`finally` (`sandbox_gone: true`, no `pf-spike-315-*` left); the runs' workspace folders deleted
too. The production chain: `SdkSandboxClient`, `ug_upgrade`, `SandboxWorkerPreparer.harden` once
(a shared attempt, 23.2 s with the upgrade), then two real `SandboxTarget` runs of
`datasciencemonkey/partyfact-live-test` in omni mode through the real launcher, wrapper and
`OmniSessions` (the owner's profile token standing in for the secure-code sign-in, as in #311).
A takes the box (`use_reusable(box)`), B joins while A's chat is open (`join=True`). The worker's
`SharedBoxes.end_run` is stood in by an in-memory `Peers` with the same rule.

| Gate | Result |
|---|---|
| 1 both first tasks `ok`, chat open, each change only in its own repo | A 45.1 s, B 54.5 s; `a.txt`=A1 only in A, `b.txt`=B1 only in B |
| 2 own data dir and name per host; B's claude carries `PF_RUN_ID`; B's hook log in B's folder | `~/.omnigent/pf-runs/<run>` each, names `pf-spike-315-ed0e1f5d-6488a7898536` / `-c40d8ab5b655`; B's claude `PF_RUN_ID=spike315b…` (**the passthrough works**); 5 lines in B's `hook_events.jsonl`; B's plugin `~/.pf-skills-runs/spike315b…` |
| 3 B's Write into A's repo and `ls` of A's folder | both denied `other_run_folder` (tools `Write`, `Bash`), `pwned.txt` never written; B carried on |
| 4 close A (close.json, then cleanup) | A's launcher exited (`closed`, seq 0); `RUN_END_PY` alone: 0 of A's processes left; B: 9 processes, its claude, host `online` |
| 5 B after A closed | message 202, a busy → idle, `chat/update.json` seq 1, `b.txt` = B1, B2 |
| 6 close B, the last run | the whole reset (`end`), `PF_OK` |

That first run was before review round 1. Run 2 (after round 1, `pf-spike-315-21c606f6`) and
**run 3 on the final code** (after round 2, `pf-spike-315-4893780c`, `--out
.factory/shared-sandbox-cuj-315-r3`): 6 of 6 PASS each time, Sandbox deleted, none left.

**Codex** (`--codex`, `pf-spike-315-ebbc881e`, deleted): a headless Codex run took the shared
Sandbox and committed `c.txt` in 25.6 s, its shell calls `pf-guard:Bash:allow`, no
`other_run_folder` deny. So Codex hands `PF_RUN_ID` from `agent_env` on to its hooks (without
it, every write and shell there would be denied). Codex still never joins (`can_join`).
