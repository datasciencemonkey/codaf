# Launch Readout: Sandboxes, Injection Judge and Tracing (#163)

Design spec `docs/superpowers/specs/2026-12-18-partyfact-home-launch-design.md` §7.3 and §11.
Code: `backend/codaf/execution/sandbox_sdk.py` (`SdkSandboxClient.reachability`),
`backend/codaf/api/setup.py`, `runtime.py` (`attach_to`), `frontend/src/home/installStatus.ts`,
the readout in `Launch.tsx` and the `.pf-stage-launch` / `.pf-readout-launch` rules in `home.css`.

## `/api/setup/status` fields
Since #278 `AgentView.install` carries `sandboxes` and `injection_judge` too, read by the same
helpers (`api/setup.py` `sandbox_reachability`, `injection_judge`), with `checked_at` as ISO
8601. The route has no frontend caller now (`backend-followups-278.md`).
- `sandboxes`: `{state, checked_at, error}` or `null` (no SDK client in this build, e.g. tests that
  build the app without `bootstrap_runtime`). `state` is `reachable`, `unreachable` or
  `needs_sign_in`. `error` is the SDK error's **type name only** (`PermissionDenied`,
  `TimeoutError`): messages can echo request detail, and `_call` already redacts the token.
- `injection_judge`: `{warehouse_id, block_threshold, flag_threshold}` or `null` (no
  `SandboxWorkerPreparer`). `warehouse_id` is `prepare_worker.settings.warehouse_id`
  (`CODAF_JUDGE_WAREHOUSE_ID`, read at boot), `null` when unset: the worker discovers the first
  serverless PRO warehouse inside the Sandbox (`v1-worker-hardening-140.md`). The bands are the
  `files.INJECTION_*_THRESHOLD` constants that go into `guard.json`, so the page shows what workers
  enforce. Config only: no warehouse call.
- `unified_tracing`: always `{"state": "unknown"}`. There is no cheap read of the workspace's
  Unity Gateway tracing setting, and the trace table name differs per workspace (9cefok:
  `uaigw_fe.uaigw_schema.unity_gateway_otel_spans`). Do not guess one. Add a state only with a
  real source behind it.
- `runtime.attach_to` now puts `sandbox_client` and `prepare_worker` on the main app's state.

## Sandboxes reachability (cached, never a create)
- Every `SdkSandboxClient._call` can record an outcome. A success, or `NotFound` on a call that
  maps it (`get`/`delete`/`exec` of a gone Sandbox: the API answered), records `reachable`.
  `_out_of_reach` decides which failures record `unreachable`: transport errors (anything not a
  `DatabricksError`), `PermissionDenied`, `Unauthenticated`, `NotImplemented` and the 5xx outage
  types. Any other API error (`BadRequest`, a conflict on a stopping Sandbox) is an answer and
  leaves the cache alone. Errors our own code raises inside `fn` are not recorded.
- `reachability()`:
  - Signed out (credential unavailable): `needs_sign_in`, **no call**, whatever is cached (v1 has
    no OBO Sandbox path; spec §19).
  - Fresh (at most **`REACHABILITY_MAX_AGE_SECONDS` = 300 s** old): the last outcome.
  - Stale: the last outcome **at once**, while one background probe refreshes it. The workstation
    reads `/api/setup/status` inside `refreshLiveState`, which action flows await, so it must
    never wait on a probe.
  - Nothing yet: wait for the probe, at most `REACHABILITY_PROBE_TIMEOUT_SECONDS` = 4 s. The
    probe task is `asyncio.shield`ed, so a caller's timeout does not cancel it and its answer is
    cached for the next read.
- The probe is `next(iter(api.list_sandboxes(page_size=1)), None)`: a single
  `GET /api/2.0/sandboxes?page_size=1` (the SDK generator fetches page 2 only if iterated). It is
  single-flight: concurrent callers share one task. Any list failure records `unreachable` with
  the error type (failing to list is "could not list", whatever the reason). Any token failure is
  returned rather than raised, because a stale read never awaits the task.
- A stale answer can be of any age on the first read after a quiet spell. It carries
  `checked_at`, and the reaper's 15-minute SDK calls keep it recent in practice.
- **Never put a deadline around `access_token()`.** It may run a single-use refresh at the IdP;
  cancelling it mid-POST loses the rotated token and pauses the sign-in (review finding). The
  probe fetches the token unbounded and bounds only the list call.
- A token failure while the provider still says available (a transient `REFRESH_FAILED`) reports
  `unreachable` / `CredentialUnavailableError`, not `needs_sign_in`.
- The CUJ's mock workspace (`tests/secure_code_idp.py`) answers `GET /api/2.0/sandboxes` and
  records every Sandboxes call; the CUJ asserts the set is only that GET.

## Launch rows and copy (§7.3, §11)
- `installStatus.ts` parses each field on its own; an unknown state or shape drops that row.
- Sandboxes: "Reachable", "Not reachable (<ErrorType>)" ("(timed out)" for `TimeoutError`),
  "Checked after the secure-code sign-in" signed out (not "Enabled"/"Not enabled": a failed call
  does not prove the feature is off).
- Injection judge: "Configured warehouse <id> · blocks ≥ 0.9, flags 0.8–0.9", or "Warehouse
  auto-discovered in the Sandbox · …". Tracing: "Unknown: not checked by this app".
- **Deviations from the spec's §7.3 table** (its values were the reference's sample values):
  "Enabled / Not enabled" became reachable / not reachable / checked after sign-in (a failed call
  does not prove the feature is off); "Warehouse found / No warehouse" became the configured id
  or auto-discovery plus the bands (the app does not check the warehouse); "On / Not enabled on
  this workspace" became "Unknown" (nothing cheap can read it).
- Launch reads the status once the sign-in state is known and again when signed-in flips, so
  the Sandboxes row moves from the sign-in note to the probe result after sign-in.
- Home: its readout is the illustrative run (§6.2), and "Before you start" stays text only. None
  of the new fields confirms a prerequisite as Ready / Not found (comment in `HomeSections.tsx`).

## Layout: six rows plus the signed-out hint
- The reference (`shots/launch-*-1440-*.png`) draws six one-line rows but **no** signed-out hint
  (§7.4's "You can chat now…" line). With the hint, the judge's two-line value and the bottom
  anchor, the caption overlapped the hint at 1440×900.
- Desktop fix: `.pf-stage-launch` is a grid,
  `grid-template-rows: calc(55.5% + 46px) auto minmax(10px, 1fr) auto 34px`. `.pf-under` (row 2)
  and the readout (row 4) are grid items with `justify-self: start`, so the chips sit exactly where
  the absolute rule (and Home) puts them, checked by element boxes against main at 1440×900 and
  1280×760. The readout sits 34px from the bottom when there is room and 10px under the hint
  when there is not, eating its bottom margin first. The other stage children stay absolute.
- The rows also tighten with the viewport height: `font-size: clamp(12.5px, calc(6.17px +
  0.833vh), 14.5px)` and `padding-block: clamp(2px, calc(2.083vh - 13.83px), 7px)`, the reference
  size from 1000px tall. Measured gap from the chips block to the caption is 10px everywhere from
  1440×1080 down to 1280×760, and the bottom margin is 34px at ≥ 1000px, 23.6px at 900px and
  8.8px at 760px.
- At 901–1100px wide the chips wrap to two or three lines (main's three-row readout already
  overlapped them at about 760px tall). There `.pf-stage-launch` is `overflow: clip visible`, so the
  stage clips only sideways: the readout runs below the stage and the page scrolls to it (37px at
  1024×760, 12px at 1024×1000). Pushed down, the rows can sit over the detector's rings and its
  rotated BUILT-ON label (1024×760), so on desktop the Launch readout and its caption have an
  opaque `--pf-ground` background. The CUJ's hit test cannot see a drawing behind text, so check
  a capture. The last grid track is `minmax(0, 34px)`. This scroll is a deliberate departure from
  §7.1's "no content below the stage", only in that band.
- Scanned 901–1920px wide × 760–1000px tall (throwaway script): every readout cell is visible
  after scrolling to it, the chips-to-caption gap is 10px, and nothing scrolls sideways. The
  Launch CUJ checks visibility at 1024×760.
- Values wrap at their " · " separators first: each part is an `inline-block` `.pf-keep` span,
  with the separator kept at the end of the earlier part. `textContent` is unchanged. Row names are
  `nowrap`.
- The capture and measurement scripts were throwaway Playwright scripts against `frontend/dist`
  with routed `/api/*` replies, kept outside `tests/`.
