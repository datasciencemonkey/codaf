# Test dedupe: merge and trim duplicate tests (test-suite PR 3)

Owner request 2026-12-19: the suite is too big, so simplify it. Only tests changed; product code
did not. The rule is AGENTS.md §5 rule 10. The split and markers are in `test-split-chrome-xdist.md`
and `remove-night-owl-160.md`. The audit was a read-only pass against ac76bc6. Every finding was
re-checked on main f87d13f before acting on it.

## Where each rule lives now (assert it here, link to it from anywhere else)
- **Slot ownership** (which provider module owns which slots, re-registering is a no-op, and a
  test override is kept): the `SLOT_OWNERS` table in `test_interfaces_components_137.py`. To add
  a provider, add a row and add the module to its part's `providers` (`developer/part.py`).
  `test_the_ownership_table_lists_every_provider_module_in_load_order` fails until both agree.
  `codaf.auth.secure_code` is the one provider whose hook does not keep an override
  (`keeps_override=False`). `test_runtime_components_137._stub_secure_code_provider` exists
  because of it.
- **Banned strings and symlinks under `backend/codaf`**: the real audit.
  `test_security_cycle5a_scoped_oauth` runs `audit_repo(REPO_ROOT)`, and each ban has a case in
  `test_marketplace_exclusion`. Don't re-grep one directory in another test.
- **Migration numbering**: `test_migration_blocks_137` validates every version. An issue file
  pins only its own `version -> name` (applied migrations are never renumbered), for example in
  `test_sandbox_attempts_migration_139::test_sandbox_attempts_table_shape`.
- **Raw agent binaries**: `test_codaf_wrapper_raw_binaries_140` (wrapper constants equal
  `AGENT_BINARIES`, plus the literal argv).
- **Empty `prepare_worker` slot fails closed**:
  `test_sandbox_dispatcher_139::test_create_fails_closed_without_prepare_worker_before_any_sandbox`.
  At the worker layer it takes the same create-failure path as the signed-out launch test.
- **Stale-heartbeat threshold** (180 s, whole seconds, 180 online and 181 offline):
  `test_worker_status_truth::test_the_stale_threshold_is_three_whole_minutes`, a unit test on
  `WorkerHeartbeat.online`. The API tests check that the two surfaces agree. They do not
  re-check the threshold edge.
- **GitHub transport errors**: one table,
  `test_github_sync_resilience::test_transport_failures_map_to_fixed_token_free_statuses`. It has
  one row per call site that wraps httpx errors (REST client, device-flow start, token poll,
  `/user`) and covers both families (timeout gives 504, anything else gives 502). The typed
  exception's own message is checked by `test_client_wraps_httpx_transport_errors_with_token_free_messages`.
- **Stylesheet rules**: one `frontend/src/styles.test.ts`. Add a selector to an existing list
  (the hover-specificity list, the overflow-wrap table) before writing a new `it`.

## Audit findings that did not hold (kept on purpose)
- `test_worker_publish_145`: its no-commits, GitHub-not-connected and unreachable-origin tests
  are **not** copies of the `test_run_publisher_145` tests.
  - no-commits is the worker's wrapper-reported `status == "no_commits"` branch
    (`worker/loop.py`). It never calls the publisher.
  - not-connected is the only worker-level check that a publisher reason becomes the run summary.
  - unreachable-origin is the dispatch-time base pin that leaves the run queued and retries it.
    That is a different code path from the publisher's fetch failure.
- `test_worker_sandbox_dispatch_139`:
  - hardening failure is the worker's `HardeningFailedError` -> `failed` / `hardening_failed:`
    mapping, plus the persisted `sandbox_attempts` row.
  - the reaper test is the only check of the 15-minute cadence and of `deleted_at` in Lakebase.
  - Only the missing-prepare_worker test was a true copy.
- `test_runtime_components_137`: its bootstrap tests check wiring (what `bootstrap_runtime`
  builds), not ownership, so nothing was taken from it.
- `test_backend_cycle5b_supervision_and_readiness` also seeds a 10-minute heartbeat. It was left
  alone (cycle5b is on the do-not-touch list).

## Cleanup A (#200): what moved, and the survey "duplicates" that were not
- **Moved, not deleted.** The `SandboxClient` fake is `tests/fake_sandbox.py`
  (`from tests.fake_sandbox import ExecCall, InMemorySandboxClient`); nothing test-only ships in
  `backend/codaf`. Idempotency-Key lives on with the attention routes, so its proofs moved when
  `/api/intake` went: concurrency is a 10-transaction test on `reserve_or_replay_idempotency`
  (`test_backend_cycle5b_idempotency_and_cas`), the 422 body mismatch uses ticket approve, and
  the exact replay is `test_delivery_loop_launch::test_browser_approve_idempotency_key_replays_the_launched_run`.
- **The PTY bearer command** is asserted in `test_terminal_ug_wiring.py` only: the builder at the
  env test, the `ug configure` env in the provisioner test.
- **Kept on purpose:**
  - terminal off: `test_marketplace_exclusion::test_every_target_boots_with_the_terminal_off`
    checks each DAB target's env; `test_marketplace_terminal_off.py` checks what "off" does at
    runtime (no metadata service or bearer sidecar) and in the API (`disabled`, 503s).
  - `test_delete_is_idempotent_and_hides_the_sandbox` in `test_interfaces_sandbox_137` and
    `test_sandbox_sdk_client_139`: one contract, two implementations (the fake and the SDK
    client), so two code paths.
  - `/api/health`: `test_app_and_route_audit` owns the route and its pre-claim opening. The
    others use it as a liveness probe or positive control for something else: CSP headers, the
    real TCP listener, surviving a worker crash, and the locked boot (`serve_app`'s separate
    no-runtime path).

## How to find the next duplicate
- grep for the asserted constant or call (`is_overridden`, `STALE_HEARTBEAT_SECONDS`, the literal
  path). Then read the product code to see whether two tests run **different branches**. Similar
  setup is not enough. Five of the audit's "duplicates" were different branches.
- In a parametrize, keep one input per branch of the function under test. Cases that only
  differ inside one regex or one `isinstance` add nothing.
- When you merge `it`s or tests, keep every assertion. Pass the selector or slot as the expect
  message (`expect(x, selector)`) so a failure still names the element.
