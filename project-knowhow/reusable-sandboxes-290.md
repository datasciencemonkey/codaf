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
  - `status` is `creating`, `ready`, `failed` or `deleted`. A deleted row stays as the audit
    record (`deleted_by`).
  - `hardening` (JSONB) holds the bootstrap's attempt id, its pseudo run id `box-<hex>`, its run
    folder, the warehouse id, and the sha256 of the install manifest it wrote.
  - An owner may have at most 3. They are created with persistence on and a 4 h idle timeout
    (a stop is not a delete).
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
1. **Dispatch.** The worker reads the run owner's setting. A run waits, queued, while another
   run of that Sandbox is dispatched, running or publishing (in Lakebase or in memory), or while
   it is `creating`. `RunView.waiting_for_sandbox` gives its name.
2. **Approved commands get a new Sandbox.** An attempt that carries approved commands (#191)
   gets a fresh one, because they are installed as root, once per attempt. A reused Sandbox has
   no root, and its one `approved.json` would grant them to every later run.
3. **`create`** attaches: the Sandbox must still exist (`reusable_sandbox_gone`). The attempt row
   has `reusable = true`.
4. **`start`** happens inside the attempt budget:
   - If the Sandbox is stopped, it is started (a STOPPING one is waited for first).
   - `check_reused` re-renders the box's root files with **this** PartyFact and its settings,
     and answers one of:
     - `intact`: everything matches;
     - `missing`: sudo is back, because a restart reset it;
     - `drifted`: another version hardened it, and sudo is gone;
     - otherwise `HardeningFailedError`: the box is marked `failed` with a plain reason, and the
       setting falls back.
   - `drifted`: stop, wait, start, and then treat it as missing.
   - `missing`: the reset (`start`) runs first, then `ug upgrade` (omni), then
     `harden(reused=True)` with a new shared attempt. The new hardening is written to the record.
   - `prepare_reused` checks everything again: the manifest sha, the installed files, the
     preflight and the work dir. Then comes the reset (`start`):
     - it ends every other process;
     - it removes `~/.local/lib/python3*`, `~/.pfx/AGENTS*.md` and both skill dirs;
     - it refuses a setuid or setgid file under the home.

     After that it installs the skills and writes the launch file, as sandbox-agent. Nothing
     runs as root.
5. **Each run has its own work dir,** `~/.partyfact/<run_id>/`, and keeps it. The Omni host id
   and session are per attempt, and the app opens the session (#253).
6. **The hooks' logs.** The root `guard.json` is the box's, so it carries `shared_sandbox: true`.
   `pf_common.log_folder` then takes the run's `CODAF_RUN_FOLDER`, which the wrapper sets for
   the headless agent and the omni host. It takes it only if it is a sibling of the box's run
   folder. This way approval requests and hook events land in each run's own folder.

## Routes (all reply `SandboxSettingsView`, also `AgentView.sandboxes`)
- **`PUT /api/sandboxes/setting`** with `{"mode": "new_each_run"}` (which also means "stop using
  it") or `{"mode": "reuse", "sandbox_name": …}`. It answers 404 unless the box is the owner's,
  and 409 for a failed one.
- **`POST /api/sandboxes`.** It writes the record, and the worker creates and hardens the box
  (`prepare_reusable_sandboxes`, one task each). Asking again while one is being created returns
  that one. It answers 409 when signed out, without hardening or at the cap.
- **`POST /api/sandboxes/{name}/stop`.** It runs the end reset first, then the stop.
- **`DELETE /api/sandboxes/{name}`.** It is idempotent, writes an audit event and makes the
  setting fall back.

Stop and delete lock the row (`FOR UPDATE`) and answer 409 while a run holds the box or it is
being created.

## Live results
See "Live results (9cefok)" below.

## Pitfalls
- The #139 test rig's `rig.resolver` is a plain function. `reap` and `create_reusable` live on
  the slot object, so set `worker._target_resolver = rig.dispatcher`; otherwise those paths
  silently never run.
- `InMemorySandboxClient` never suspends, so a box-creation task can finish inside `tick()`.
  Wait only on tasks that are still there.
