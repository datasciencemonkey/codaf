# Reusable Sandboxes: a new Sandbox for each run, or reuse one (#290, backend)

The owner asked for one global Sandbox setting (2026-12-21):
- **A new Sandbox for each run.** This is the default, with no row, and is today's behaviour.
- **Reuse a Sandbox that PartyFact created and hardened.** It stays after each run, so the owner
  can go in and see what happened.

**Owner decisions:**
- The picker lists only Sandboxes PartyFact recorded as created.
- Hardening removes sudo, so it is done only to Sandboxes PartyFact made.
- No PartyFact path deletes a reusable Sandbox by itself. The owner's **Delete** button is the
  only one that does: 404 unless it is theirs, and 409 while a run is using it.
- **Never idle-stop.** `inactivity_timeout` is 0, so it runs until the platform's 24 h cap or a
  Stop.
- **Restart, re-harden, reuse (#296).** A reusable Sandbox found stopped (a Stop, the platform,
  or an agent) is started again before the next run, and the root bootstrap runs again. That
  bootstrap uses absolute paths only and reads and runs nothing from the home. The run then
  gets its own fresh folder.
- **The accepted residual.** The owner relies on the guardrails and the judge to catch
  destructive actions. In plain words: **earlier runs' home-folder files run during the image's
  boot, before PartyFact hardens the Sandbox again, so a planted file gets root once per
  restart.** The image runs `ug configure` with Python's user site on, from the home, while sudo
  is back.
  - The un-anchored security review had made this blocking, and the earlier design retired a
    restarted Sandbox instead of hardening it again.

Code:
- `execution/reusable.py`: the records, the setting and the reset script.
- `execution/sandbox.py`: `SandboxTarget.use_reusable` and `SandboxDispatcher.create_reusable`.
- `execution/worker_bootstrap/preparer.py`: `harden`, `check_reused` and `prepare_reused`.
- `worker/loop.py`: the hold, creation and the reaper exclusion.
- `api/sandboxes.py`: the routes.
- Migration 153.

Tests: `tests/test_reusable_sandbox_{client,hardening,runs,routes}_290.py`.

## Platform facts (live on 9cefok, 2026-12-21, SDK 0.178)
Probe: `pf-spike-290-probe-*`, persistence on, deleted after.
- **Stop and start.** `stop_sandbox` takes about 50 s to reach STOPPED (through STOPPING).
  `start_sandbox` returns RUNNING almost at once. Starting a RUNNING Sandbox is a 400 ("already
  active").
- **A restart keeps only the home.** `/home/sandbox-agent` is its own ext4 volume (`/dev/vde`),
  and `/` is an overlay that is reset. After a stop and start:
  - `/opt/partyfact`, `/workspace` and `/tmp` are gone;
  - `/etc/sudoers.d/sandbox-agent` and the root, sudo and docker groups are back
    (`sudo -n true` works);
  - files in the home are still there.

  So **every restart undoes the hardening and gives sudo back**.
- **Any access starts a stopped persistent Sandbox.** `execute_command_sync` started one in 2 s,
  and the SDK docs say the same of upload and download. `SdkSandboxClient.exec` refuses a
  Sandbox that is not RUNNING, so PartyFact never starts one by accident; the owner going in
  does.
- **At every boot, the image runs `/usr/bin/python /usr/local/bin/ug configure …` as
  sandbox-agent.** That python has the user site on (`~/.local/lib/python3.12/site-packages`,
  on the persisted home), so it loads `.pth` files from there. After a restart this happens
  while sudo is back, before PartyFact can do anything.
- **`kill -KILL -1` run as sandbox-agent ends every other process of that uid.** It never kills
  the caller, and root's processes are out of reach. Exec and upload still work afterwards.
- **How a restart is told apart.**
  - The API's `update_time` changes on every stop and start, and nothing inside the Sandbox can
    change it. It did not change across two runs' execs and uploads.
  - `/proc/sys/kernel/random/boot_id` and PID 1's start time change as well.
  - A restart also mints a fresh 1 h DEFAULT token (`iat` is new).
- **What is in a fresh home.** `~/.databrickscfg` is a symlink to the platform's
  `/run/lakebox/databrickscfg` (tmpfs, `0600 sandbox-agent`). The only file in a fresh home not
  owned by sandbox-agent is the root-owned `lost+found`. The home is mounted without `nosuid`.
- **Nothing in the platform deletes a persistent Sandbox on its own:**
  - The inactivity timeout only stops it (and `0` turns auto-stop off).
  - The 24 h per-start cap stops it.
  - SDK 0.178 has no TTL or expiry field.
  - `update_sandbox` changes only `display_name` and `spec.compute.inactivity_timeout`.
  - With a 60 s inactivity timeout, the probe Sandbox was still RUNNING after 6 minutes.

## Records and the setting (migration 153, the Sandbox block after 152)
- **`codaf.reusable_sandboxes`.**
  - The id is the name, `pf-box-<10 hex>`. It is chosen and recorded **before** the Sandbox
    exists (`SandboxSpec.sandbox_id`), so ownership always comes from this row.
  - `status` is `creating`, `ready`, `failed` (its guardrails could not be confirmed),
    `retired` (deleted outside PartyFact) or `deleted`. A stopped one stays `ready`. A deleted
    row stays as the audit record (`deleted_by`).
  - `hardening` (JSONB) holds the bootstrap's attempt id, its pseudo run id `box-<hex>`, its run
    folder, the warehouse id, the sha256 of the install manifest it wrote, the kernel's boot id
    and the platform's `update_time`.
  - An owner may have at most 3. They are created with persistence on and **no idle stop**
    (owner decision: `inactivity_timeout` 0, accepted live as `"0s"`). One runs until the
    platform's 24 h per-start cap or a Stop, and a stop is not a delete.
- **`codaf.sandbox_settings`.** One row per owner (proxy id = `runs.launched_by`): `mode` is
  `new_each_run` or `reuse`, plus `sandbox_id`, enforced by a CHECK. A deleted or failed box
  sends the setting back to `new_each_run` (`fall_back_from`).
- **`codaf.sandbox_attempts`.** It gains `reusable`, and its primary key is now
  `(sandbox_id, attempt_id)`, because one reusable Sandbox hosts many attempts. A partial unique
  index keeps one attempt per run Sandbox. The upsert conflicts on the pair.

## Never deleted: every path
- **`SandboxClient.delete` refuses a `pf-box-*` id** (`SandboxProtectedError`), both in the SDK
  client and in the fake. Only `delete_reusable` removes one, and only the owner's
  `DELETE /api/sandboxes/{name}` calls it. A reusable create that fails is left for the owner.
- **`SandboxTarget.cleanup` in reuse mode** never deletes. It ends every process of the run (the
  Omni host too) and clears Python's user site (`reused_reset_argv("end")`). Everything goes
  through it:
  - cancel;
  - a hardening, launch or omni failure;
  - the timeout budget (`_bounded`);
  - the worker's `stop()`, at teardown and on a lost lease;
  - the reconcile's `finally`.
- **The reaper** leaves out every row with `reusable` true, and every row whose `sandbox_id` is
  in `reusable_sandboxes`, at any age. The name check (`pf-run-*` only) and the client refusal
  are two more layers.
- **Restart recovery (#267)** only marks the attempt `lost`. Stalls only change the run's state.
- **Run delete (#266)** removes the attempt rows, with no network call. Its "Sandbox not deleted
  yet" guard skips an ended reusable attempt.

## A run in a reused Sandbox
1. **Dispatch.** The worker reads the run owner's setting.
   - **Superseded by #315** (`shared-sandbox-315.md`): runs share it, each its own worker, and
     a run that cannot join gets a Sandbox of its own; nothing waits. What follows about one
     run at a time, the hold and `waiting_for_sandbox`, and the end reset of every run, is #290
     history.
   - A run waits, queued, while another run holds the Sandbox: dispatched, running or
     publishing in it (in Lakebase or in memory), being cancelled, or the Sandbox is still
     `creating`. `RunView.waiting_for_sandbox` gives its name.
   - The queued → dispatched CAS names the Sandbox (`runs.sandbox_id`) under the Sandbox row's
     `FOR UPDATE` lock. Stop and Delete take the same lock and then look for a run in it, so
     neither lands under a starting run.
2. **Approved commands get a new Sandbox.** An attempt that carries approved commands (#191)
   gets a fresh one, because they are installed as root, once per attempt. A reused Sandbox has
   no root, and its one `approved.json` would grant them to every later run.
3. **`create`** attaches: the Sandbox must still exist, or it is retired as `GONE`.
4. **`start`** happens inside the attempt budget (`_reused_steps`).
   - **Stopped or stopping:** wait until it is STOPPED, then start it.
   - **Restarted:** the platform's `update_time` differs from the one recorded after its
     hardening (it changes on every stop and start, and root inside cannot change it), or
     `check_reused` says `restarted` (another kernel boot id, or sudo works again). Either way,
     **harden again** (`_harden_again`), with nothing read or run from the home:
     1. the reset (`start`) first: it ends what the image's boot started and clears Python's user
        site, and anything but `PF_OK` fails closed;
     2. `ug upgrade` (omni) as `/usr/bin/nohup /usr/local/bin/ug`;
     3. `harden` with the **recorded** warehouse id (discovery would run the CLI, which reads
        `~/.databrickscfg`), and `/usr/bin/nohup /usr/bin/sudo` and `/usr/bin/sudo`, never a
        PATH lookup;
     4. the new boot id and `update_time` are written to the record. The box stays `ready`.
   - **`drifted`:** this PartyFact or its settings, the warehouse id included, would install
     other root files, and sudo is gone. Stop it, start it, then harden again as above.
   - **Its guardrails changed with sudo gone:** `HardeningFailedError`. The box becomes `failed`
     and the setting falls back, unless the error was a Sandbox API hiccup.

   Then `prepare_reused` checks everything again:
   - the boot id, drift, the installed files (so `hardening_present()` holds), the preflight and
     the work dir;
   - then the reset (`start`). It ends every other process, so none keeps the groups that the
     hardening removed. It clears `~/.local/lib/python3*`, `~/.pfx/AGENTS*.md` and both skill
     dirs, failing closed if it cannot (for example if they were locked with chmod). It drops the
     setuid and setgid bits of the agent's own files, and refuses any file under the home that
     is not the agent's.
   - then the skills and the launch file, as sandbox-agent. Nothing runs as root.

   The wrapper's own `hardening_present()` gate runs again before the agent starts.
5. **Each run has its own work dir,** `~/.partyfact/<run_id>/`, and keeps it. The Omni host id
   and session are per attempt, and the app opens the session (#253). The wrapper runs under
   `python3 -I`, so it ignores Python's user site.
6. **The hooks' logs.** The root `guard.json` is the box's, so it carries `shared_sandbox: true`.
   `pf_common.log_folder` takes the run's `CODAF_RUN_FOLDER`, or, under Omnigent, where the
   hooks do **not** get the wrapper's env (live: they logged into the box's folder), the run
   named by the payload's `cwd` (`<home>/.partyfact/<run_id>/…`). Only a sibling of the box's
   run folder is taken.
7. **The end of the attempt.** The reset (`end`) runs: every process, the Omni host too, and the
   user site. After a crash, the next leader runs the same reset on each reusable Sandbox where
   a run was cut off (`_end_interrupted_in_reused`), and only if it is RUNNING.

## Routes (all reply `SandboxSettingsView`, also `AgentView.sandboxes`)
- **`PUT /api/sandboxes/setting`** with `{"mode": "new_each_run"}` (which also means "stop using
  it") or `{"mode": "reuse", "sandbox_name": …}`. It answers 404 unless the box is the owner's,
  and 409 for a failed one.
- **`POST /api/sandboxes`.** It writes the record, and the worker creates and hardens the box
  (`prepare_reusable_sandboxes`, one task each). It records the boot id and the platform's
  `update_time` after the hardening. Asking again while one is being created returns that one.
  It answers 409 when signed out, without hardening or at the cap.
  - **A creation cut off by an app restart fails.** A Sandbox already exists under the id, and
    nothing proves what ran in it.
- **`POST /api/sandboxes/{name}/stop`.** It runs the end reset first (so the next boot finds no
  Python startup files), then the stop. The box stays `ready` and selected, and the next run
  starts it and hardens it again.
- **`DELETE /api/sandboxes/{name}`.** It is idempotent, writes an audit event and makes the
  setting fall back.

Stop and delete lock the row (`FOR UPDATE`) and answer 409 while a run holds the box or it is
being created.

## Residual risks (security review, accepted and shown to the owner)
- **Runs in a reused Sandbox share one home and one uid.** A run can read and change earlier
  runs' files. It can also leave files that change how later runs' shells, git and tools behave:
  `~/.bashrc` and `~/.profile` (Claude's shell snapshot sources them), `~/.gitconfig`,
  `~/.npmrc`, `~/.ssh/config`, `~/.omnigent` and `~/.ucode`.
  - pf-guard refuses an agent's tool call that writes most of these, but not a script that does.
  - The reset clears only Python's user site, Codex's global instructions and the skill dirs.
  - A fresh `HOME` for each run would close this; that is not done.
- **`~/.databrickscfg` is a symlink.** It points to the platform's `/run/lakebox/databrickscfg`,
  and an earlier run can replace it. That breaks the judge in later runs, which then fail closed
  and deny.
- **The token stays alive.** The box holds a token with the owner's full permissions (#238) for
  as long as it runs, which is until its 24 h cap or a Stop (there is no idle stop), even after the owner signs out. PartyFact
  cannot stop or delete it while signed out: the owner can, from the workspace.
- **The files may have changed.** Files the owner sees when going in may have been changed by
  later runs. The run folder and its published bundle are the record. Treat the terminal as
  agent-controlled.
- **Accepted by the owner (#296): root once per restart.** Earlier runs' home-folder files run
  during the image's boot, before PartyFact hardens it again, so a planted file gets root once
  per restart.
  - Any run's agent (reused or not) can cause a restart with its token: stop the Sandbox, then
    any exec starts it.
  - A root process started then survives `kill -1`. It could restore the hardening byte for
    byte, and then change the hooks for later runs.
  - What still holds: the reset at each run's end (so a clean stop leaves no Python startup
    files), the home scan for files only root makes (setuid ones included), and pf-guard plus
    the judge on every tool call.
- **A Sandbox API answer is trusted.** If `update_time` ever changes for a benign reason (not
  seen in two runs about 2 min apart), the box is just hardened again.
- **The 24 h cap.** A box kept busy by back-to-back runs can hit the platform's 24 h per-start
  cap mid-run. That run fails, and the next one starts the box and hardens it again.

## Live results (9cefok, 2026-12-21, `pf-spike-290-*`, deleted in `finally`)
The `/tmp` harness drove the **real** `SandboxDispatcher.create_reusable`,
`SandboxWorkerPreparer`, `SandboxTarget.use_reusable` (omni mode, app-opened sessions),
`WorkspaceRunFolderReader` and `OmniSessions` on the public `partyfact-live-test` repo.

| Step | Result |
|---|---|
| create and harden (ug upgrade, root bootstrap, boot id, update_time) | 21.7 s, RUNNING, persistence on (that run used a 4 h idle timeout; `0`, no idle stop, was then accepted live as `"0s"`) |
| run 1, hello | `ok`, 42 s, its own Omni session, `hook_events.jsonl` in its own folder, Sandbox RUNNING after cleanup, no Omnigent process left |
| run 2, hello | `ok`, 41 s, as above; `update_time` unchanged since the hardening |
| Stop (22 s), then run 3 | refused in 0.8 s, `reusable_sandbox_retired` with the plain reason; the Sandbox stayed STOPPED (never started) and was not deleted |
| the owner goes in afterwards | the work dirs of runs 1 and 2 kept; sudo is back (`SUDO`), which is why it is retired |

- **#296, the owner's restart decision**, on `pf-spike-296-*`: see "Live: restart, harden again,
  reuse" below.
- **Earlier rounds.** The retire design was proved live: after a Stop, run 3 was refused in
  0.8 s and the Sandbox was never started. Before that, a first re-harden version also passed
  (62 s).
- **The hook-log bug.** One run showed the hook logs landing in the box's folder, not the
  run's. That was fixed (by `cwd`) and verified again.

### Live: restart, harden again, reuse (#296, 9cefok, `pf-spike-296-*`, deleted in `finally`)
| Step | Result |
|---|---|
| create and harden | 24.4 s, RUNNING, persistence on, `idle_timeout` 0 (no idle stop) |
| run 1, hello | `ok`, 41 s, `hook_events.jsonl` in its own folder, no Omnigent process left |
| Stop | 22.3 s to STOPPED |
| run 2, hello | started it, found it restarted (`update_time`), reset, `ug upgrade`, hardened again (new attempt id), then `ok`, 55.8 s (about 15 s more than a run without a restart); sudo gone afterwards (`NO_SUDO`); both runs' work dirs kept |

## Pitfalls
- The #139 test rig's `rig.resolver` is a plain function. `reap` and `create_reusable` live on
  the slot object, so set `worker._target_resolver = rig.dispatcher`; otherwise those paths
  silently never run.
- `InMemorySandboxClient` never suspends, so a box-creation task can finish inside `tick()`.
  Wait only on tasks that are still there.
