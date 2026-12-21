# PartyFact v1 SDK Sandbox Dispatcher, Run-Folder Results and Reaper (#139)

Issue 5 of the build plan. Code: `backend/codaf/execution/sandbox_sdk.py` (everything that touches
the SDK), `backend/codaf/execution/sandbox.py` (dispatcher, target, reaper, component provider),
`backend/codaf/worker/loop.py` (recording, failures, reaper cadence), migration 151.

## Python SDK facts (`databricks-sdk[sandbox]==0.178.0`, live on 9cefok 2026-12-19)
- `w.sandbox` is `SandboxExt`: `create_sandbox(Sandbox, sandbox_id)`, `get_sandbox("sandboxes/<id>")`,
  `list_sandboxes()` (paginates itself), `delete_sandbox`, `execute_command_sync` (unary),
  `execute_command` (gRPC stream, needs the `sandbox` extra: grpcio + protobuf), `upload_file`,
  `download_file`, `get_metadata`, `list_directory_contents`.
- **`sandbox_id` is client-supplied and strict:** starts with a lowercase letter, `[a-z0-9-]`,
  ends with a letter or digit, ≤ 63 chars, UUID-shaped ids rejected. `pf-run-<run_id>` (run ids
  hold `_`) is therefore the **display name**; the id is a slug of it plus a random hex suffix
  (`new_sandbox_id`). List filtering by prefix uses `display_name`.
- `create_sandbox` returns PENDING; poll `get_sandbox` until `SANDBOX_STATE_RUNNING` (≈ 0.9 s live).
  A failed provision ends STOPPED: the client deletes it and raises.
- Idle timeout is `ComputeSpec(inactivity_timeout=Duration)`; persistence is
  `StorageSpec(persistence_enabled=False)` (platform default is True).
- `execute_command_sync` takes `cmd` + `args` (no shell, **no cwd**). The client runs a cwd through
  `/bin/sh -c 'cd -- "$1" || exit 125; shift; exec "$@"' pf-cwd <cwd> <argv…>`. A timeout returns
  status TIMED_OUT with no exit code: mapped to 124 (verified live).
- `execute_command` returns a `CommandProcess` (stdout/stderr iterables, `wait()`, `close()`
  closes only the client side). One EXIT event after both streams end (verified live).
- `upload_file` has no mode: the client chmods afterwards; files belong to `sandbox-agent`.
- `download_file` **follows symlinks**; `get_metadata` does not. The client refuses anything whose
  metadata type is not `SANDBOX_FILE_TYPE_FILE` and asks for `bytes=0-<max>` (verified live).
- `Config()` construction calls `/.well-known/databricks-config` (unauthenticated) every time, so
  a per-call client costs one extra GET. Accepted: the contract forbids keeping the token.
  `auth_type="pat"` stops ambient app-SP env credentials from mixing in.
- gRPC auth runs on gRPC threads, so a contextvar-based token cannot work there; build a client
  per call instead.

## Run folder
- Read with the Workspace API: `get_status` (must be `ObjectType.FILE`, size ≤ cap) then
  `download(format=AUTO)` reading at most cap + 1 bytes. Paths are passed without the
  `/Workspace` prefix (`/Users/<u>/…`). A write from inside the Sandbox to
  `/Workspace/Users/<u>/.partyfact/runs/<id>/` is readable immediately (verified live).
- The export API serves ≤ 10 MiB, so `result.bundle` is capped at 10 MiB (fails closed).
- Downloads land in a fresh `artifacts/<attempt_id>/` dir with `O_CREAT|O_EXCL|O_NOFOLLOW`, 0600.
  `result.json` / `result.bundle` problems reject the result; bad optional files are skipped.

## Launch
- `exec` caps at ~45 s, so the launcher starts with
  `sh -c 'log=$1; shift; nohup "$@" >"$log" 2>&1 </dev/null & echo $!' pf-launch <log> sh launch.sh …`
  and the dispatcher polls `result.json` plus `kill -0 <pid>` (verified live: 0 while running,
  1 after exit). **Done = result.json present AND the launcher exited** (the wrapper writes it
  last, then exits): an agent cannot end its own run early by writing result.json.
- The prompt travels as one argv item; Linux caps one at 128 KiB, so prompts over 96 KiB fail
  the launch (`MAX_PROMPT_BYTES`).
- `LAUNCH_SCRIPT` takes every value positionally, clones the public repo with
  `GIT_CONFIG_GLOBAL=/dev/null`, `core.hooksPath=/dev/null`, checks out `-b <branch> <base_sha>`,
  then `exec python3 codaf_wrapper.py --manifest … --work-dir …`. Clone/checkout failures write a
  `{"status":"failed","reason":…}` result. `tests/test_sandbox_dispatcher_139.py` runs the real
  script against a local repo.
- The agent argv (`agent_argv`) is written into the uploaded manifest as `harness_argv`, starting
  with `PreparedWorker.agent_binary`. Claude gets `--permission-mode bypassPermissions` (the mode
  the §9.1 hooks were verified under).

## Identity and failure rules
- v1 runs require secure code: `SandboxTarget.create` raises `SecureCodeSignInRequiredError`
  ("Sign in with secure code …") for a non-SECURE_CODE or unavailable credential, **before** any
  Sandbox exists. `require_prepare_worker` also runs before create, so an empty slot never
  creates a Sandbox. The worker turns any create error into `failed` with the reason.
- `HardeningFailedError` (or a `PreparedWorker` for another attempt) marks the attempt
  `hardening_failed`, deletes the Sandbox at once and fails the run (`hardening_failed: …`).
- A secure-code sign-out mid-run does not fail the attempt: polling waits (the agent runs on the
  Sandbox's own credential) until the wall-clock deadline.
- One budget, set at create (wall clock + 10 min), bounds prepare_worker, launch and polling
  (`asyncio.wait_for` per phase). The worker touches `runs.last_event_at` only for a LAUNCHED
  attempt whose poll task is alive, so the 1 h stall detector does not kill a 4 h run.
- `poll()` says alive until `start()` has returned. Reporting "ended" as soon as the state is
  terminal let the worker reconcile a hardening failure while its delete was still in flight,
  misfiling it as "no result.json". A failing delete is logged; the original error wins.
- `SdkSandboxClient.create` deletes the new Sandbox if `create_sandbox` itself errors (it may
  have been accepted) or the RUNNING poll fails: an id that is never returned can never be
  recorded or reaped. The id is client-chosen, so the delete always has a target.
- Phase budgets use `asyncio.timeout()` + `expired()`, so a `TimeoutError` raised by
  `prepare_worker` itself stays a prepare failure rather than `timed_out`.
- result.json is hostile: only a JSON object counts, exit codes go through `_safe_int`, deep
  nesting (`RecursionError`) is caught, and any per-run reconcile error moves that run to
  `needs_human` instead of aborting the tick.

## Reaper and recording
- `codaf.sandbox_attempts` (migration 151) gets one fenced upsert per Sandbox right after create
  and on every reconcile; `deleted_at` after cleanup, cancel, stop or reap. If the first upsert
  does not land (DB error, stale epoch) the Sandbox is deleted and the launch fails.
- Every 15 min (`REAPER_INTERVAL_SECONDS`, first tick included) the worker passes undeleted rows
  whose run is neither active on this worker nor `running`/`publishing` in
  `codaf.runs` (a restarted worker must not kill a live run), or older than 24 h, to
  `SandboxDispatcher.reap`, which
  re-gets each id and deletes only `pf-run-*` names, only on the secure-code credential.
  Unrecorded Sandboxes (other installs, `pe-runner`, `omni-box`, …) are never even looked up.

## Wiring and test pitfalls
- `register_components` skips a slot that is already overridden, so tests that pre-register
  `sandbox_client`/`target_resolver` keep theirs (otherwise `ComponentConflictError` at boot).
- Bootstrapping now loads this provider, so a default boot has an `SdkSandboxClient` and a
  `SandboxDispatcher`; `build_default_target_resolver` keeps its signature for `runtime.py`.
- The loop used to call `target_resolver(factory_id, factory)`; it now passes the factory's
  `execution_target`, which is what the resolver contract says.
- A fake `sleep` in polling tests must `await asyncio.sleep(0)`: `InMemorySandboxClient` never
  suspends, so a non-yielding poll loop starves the event loop.
- The image still has passwordless sudo before `prepare_worker` (`sudo -n true` → 0 live).
- Not done in v1 (follow-ups): a secure-code sign-out mid-run makes polling wait silently until
  the budget ends. (`in_app` runs, which got no target and stayed queued, are failed with a
  re-save-as-`sandbox` message since #205: `remove-in-app-205.md`.)
