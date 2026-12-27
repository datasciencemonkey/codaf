# PartyFact v1 Interfaces and the Runtime Registration Hook (#137)

The contracts in `backend/codaf/interfaces/` are what issues 4 (#138), 5 (#139) and 6 (#140) build
against in parallel. Each module's docstring lists the invariants. This file covers how to use them
and the pitfalls found while building them.

## Registering a component (issues 4, 5, 6)
- Do **not** edit `runtime.py`. In your own module, define
  `def register_components(registry: ComponentRegistry) -> None` and call
  `registry.register("<slot>", factory)` there. `bootstrap_runtime` imports every module in
  `COMPONENT_PROVIDER_MODULES` and in a loaded part's `providers` (`developer/part.py`) once and calls that hook:
  - `codaf.auth.secure_code` (issue 4): `broker`
  - `codaf.execution.sandbox` (issue 5): `sandbox_client`, `target_resolver`
  - `codaf.execution.worker_bootstrap` (issue 6, a package): `prepare_worker`
  - `codaf.publisher.run_publisher` (#145): `publisher` (gets `ctx.github_vault`)
  - `codaf.agentbricks` (#182): `main_agent` (built last; gets `ctx.a2ui_engine`, `ctx.genie`,
    `ctx.ticket_drafter`; always built since #257; attached to the main app only)
- A listed module that does not exist yet is skipped (`ModuleNotFoundError.name` equals the module
  or a parent package). If the provider's **own** imports fail, the error propagates, so a broken
  provider never quietly falls back to the default.
- Slots are built in this order: `broker`, then `sandbox_client`, then `prepare_worker`, then
  `target_resolver`. Each factory gets a `ComponentContext` holding `settings`, `workspace_host`,
  `pool`, `cred_store`, `owner_workspace_user` and every slot built before it. The
  `target_resolver` factory therefore receives `ctx.sandbox_client` and `ctx.prepare_worker` to
  wire the dispatcher. `bootstrap_runtime` also exposes `rt.sandbox_client` and `rt.prepare_worker`.
- Each slot has one owner. Registering a second, different factory raises `ComponentConflictError`.
  Registering the same function object again does nothing.
- `registry.build` checks what the factory returns: `broker` must be a `CredentialBroker`,
  `sandbox_client` a `SandboxClient` or None, `prepare_worker` a callable or None, and
  `target_resolver` a callable. `@runtime_checkable` only checks that the attributes exist, not
  their signatures, so test against the real protocol methods as well.
- `bootstrap_runtime(broker_override=…)` (used by tests) still wins over the `broker` slot.
- `FactoryWorker` takes no `SandboxClient`; only the `target_resolver` slot reaches the worker
  loop. For the reaper (issue 5), make the resolver a callable object that captures
  `ctx.sandbox_client` and also exposes a method such as `reap()`, and have `worker/loop.py` (which
  issue 5 owns) call it through the resolver. Adding a new constructor argument would mean editing
  `runtime.py`.
- `bootstrap_runtime` calls `sandbox_client.aclose()` on shutdown, so every `SandboxClient` needs
  an idempotent `aclose()`.
- A provider hook that raises is not marked as loaded, so it runs again on the next load. A
  provider module that cannot be found is logged at WARNING and skipped.
- Test isolation: `monkeypatch.setattr(codaf.runtime, "COMPONENTS", codaf.runtime.build_component_registry())`.
  `register_component` resolves `COMPONENTS` when it is called, so the swap takes effect. To
  simulate a provider before its file exists, use
  `monkeypatch.setitem(sys.modules, "codaf.auth.secure_code", module)`.

## Default factories (no behaviour change)
- `broker`: the old `DatabricksCredentialBroker(conn=pool, cred_store, token_endpoint=<host>/oidc/v1/token,
  client_id="", obo_available=True, enable_offline_oauth=False)` (OBO only since #193 removed the offline-OAuth settings; the secure-code provider owns the slot in practice).
- `target_resolver`: refuses (#394). The developer part's provider owns the slot.
- `sandbox_client` and `prepare_worker`: None.
- `tests/test_runtime_components_137.py` compares the slot-built objects field by field against
  a copy of the pre-#137 constructor calls, and runs a real `bootstrap_runtime`. Note that
  `FactoryWorker` stores the broker as the public `.broker`, while `GenieOneClient` uses `._broker`.

## Migration blocks
- In `100 + N*10 + 1 … +9`, **N is the §18 build-plan number, not the GitHub issue number**:
  issue 4 (#138) uses 141–149, issue 5 (#139) uses 151–159, issue 6 (#140) uses 161–169, issue 7
  (Attention Queue) has 171 from #175 (`codaf.events` indexes). The `+0`
  slot and versions 6–100 are never valid. Versions 1–5 are frozen.
- `run_migrations` calls `validate_versioned_migrations` before it takes the advisory lock, so an
  unsorted, duplicate or out-of-block tuple fails at boot and in CI (`tests/test_migration_blocks_137.py`).

## Contract details that are easy to miss
- `SandboxSpec` rejects `persistence_enabled=True` and any name other than `pf-run-<id>` or
  `pf-spike-<id>`. `is_reapable_sandbox_name` is True only for `pf-run-*`.
- `SandboxClient.exec` caps `timeout_seconds` at 45 and truncates output at 512 KiB. Use
  `exec_stream`, which ends with exactly one EXIT event, or `nohup` + polling for anything longer.
  Commands are argv sequences: a bare string raises `TypeError`.
- `download` requires `max_bytes`. Remote paths must be absolute and already normalized.
- `PreparedWorker` cannot be constructed unless all 5 `PreflightCheckName` checks are present and
  passed, and `agent_binary` is the raw binary for the harness. Use `ensure_preflight_passed`, which
  raises `HardeningFailedError` (`failure_reason == "hardening_failed"`).
- The dispatcher (issue 5) owns the Sandbox lifecycle. When `HardeningFailedError` is raised, it
  marks the attempt failed and deletes the Sandbox. `prepare_worker` never creates or deletes a
  Sandbox.
- `BrokerCredentialProvider` counts broker states `RUNNING` and `EXPIRING_SOON` with TTL > 0 as
  signed in. Every other state raises `CredentialUnavailableError`, which never falls back to OBO.
  So does a broker failure in the middle of a call: the real broker raises `RuntimeError` on an
  expired session or a rejected single-use refresh, and the adapter re-raises it as
  `CredentialUnavailableError` with the cause chained.
- An empty `prepare_worker` slot (None) must fail closed. The dispatcher calls
  `require_prepare_worker(ctx.prepare_worker)`, which raises `WorkerHardeningUnavailableError`.
- The reaper needs more than a `pf-run-*` name. It deletes only `sandbox_id`s that this install
  recorded in Lakebase when it created them, because another install may share the same identity.
- `exec`, `exec_stream`, `upload` and `download` raise `SandboxNotRunningError` on a Sandbox that
  is not RUNNING. The fake enforces this too: simulate it with `client.set_state(id, SandboxState.STOPPED)`.
- `WorkerAttempt.run_folder` must equal `run_folder_path(<user>, run_id)` exactly. Hostile user
  segments are rejected. `PreparedWorker` only checks shape: it does not prove the checks ran.
- Interface files must not contain the strings `all-apis` or `databricks-cli`, not even in
  docstrings: the Marketplace audit scans all of `backend/codaf`. Write "full workspace scopes"
  instead. `tests/test_interfaces_package_137.py` enforces this.

## Worktree setup
- In a fresh worktree there is no `.venv`. `uv run --no-sync pytest` then creates an empty venv and
  fails with `Failed to spawn: pytest`. Install the locked set first with the `uv venv` +
  `uv export --frozen` + `uv pip install` recipe in AGENTS.md §4 (never `uv sync`, which
  rewrites `uv.lock` with proxy URLs).
