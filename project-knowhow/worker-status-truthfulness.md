---
description: One truthful worker signal (#107). A single heartbeat helper and 180s threshold behind /api/worker/status (online, heartbeat_age_seconds) and the stale_heartbeat attention item, PAUSED-over-OFFLINE precedence, why the 3D scene needs `offline` on the placed model (it ignores node `flowing`), warn-tone notices without touching styles.css, and the canvas-diff check for "no flow animation".
---

# Worker Status Truthfulness Know-How

Verified while building issue #107 (`backend/codaf/api/attention.py`, `factoryTopology.ts`,
`factoryScene.ts`, `FactoryCanvas3D.tsx`, `App.tsx`). Tested with pytest on real pgserver Postgres
16.2 and vitest, and in headless Chrome at 1440x900 and 1024x768, light and dark.

## Backend: one helper, one threshold
- Worker liveness comes from **`codaf.heartbeat.at`**, not `codaf.leader`. The migration always
  seeds `codaf.leader(id=1)`, and `renewed_at` moves only when the lease is acquired, so it says
  nothing about whether the worker is alive. `FactoryWorker.tick()` writes the heartbeat *before*
  it checks `paused`, so a paused worker still reports `online: true`.
- `latest_worker_heartbeat(conn)` reads the newest heartbeat row and returns the age in whole
  seconds by the database clock (`max(0, int(EXTRACT(EPOCH FROM NOW() - at)))`).
  `WorkerHeartbeat.online` is `age_seconds <= STALE_HEARTBEAT_SECONDS`. Both `/api/attention`
  (`stale_heartbeat` = `not online`) and `/api/worker/status` call it.
- The threshold is the int `180`, and the check runs on the integer age. The old code compared the
  float age with `> 180.0` but reported `int(age)`. Between 180 and 181 s it raised the item while
  the reported age read 180.
- `/api/worker/status` returns `online: null` and `heartbeat_age_seconds: null` while no
  heartbeat row exists (a fresh install, or the worker has never ticked). The UI treats null as
  unknown, never as offline. The route uses `request_db_connection(required=False)`, so pause
  state still answers without a DB.
- Tests (`tests/test_worker_status_truth.py`) check agreement by monkeypatching
  `attention.STALE_HEARTBEAT_SECONDS` to 30 and asserting that both endpoints flip together. That
  fails if either endpoint keeps its own copy of the threshold.

## Precedence (the same on every surface)
- Owner PAUSED > OFFLINE (heartbeat stale) > ACTIVE. `online === null` keeps ACTIVE, with the
  tooltip "Factory worker has not reported a heartbeat yet".
- The pill tooltip reuses the backend summary text (`Factory worker heartbeat is 9 min old —
  queued runs will not start`). `humanizeAge` in `App.tsx` mirrors `_humanize_age` (min under 2 h,
  h under 2 days, then days), so the pill, the attention card and the notices quote the same age.
- Approve & Launch and Retry notices turn `warn` when the queued run cannot start. That covers
  offline ("…queued, but the factory worker is offline (heartbeat 9 min old); it starts when the
  worker is back.") and paused ("…it starts when you resume the worker."). The notice uses the
  worker state from the last poll at click time, which is at most 15 s old.
- `applyWorkerStatus()` feeds both `refreshLiveState` and the 15 s `refreshBackgroundState` poll.
  Missing fields (an older backend, or `{}` test mocks) map to null, so existing tests and
  behaviour are unchanged.

## Topology: the scene does not read node `flowing`
- `factoryScene.ts` takes its animation (`flowTarget`) and the ring's warn colour from
  `PlacedTopology.paused`, and builds packets from `active`. Node `flowing` only reaches the
  labels. Setting `hub.flowing = false` alone would have left packets moving on an offline worker.
- Fix: `buildTopology` derives `offline = !paused && workerOnline === false` and `halted = paused ||
  offline`. All `flowing` flags use `halted`. `offline` is carried on `FactoryTopology` and
  `PlacedTopology`, and the scene rests on `atRest(model) = paused || offline`. `active` is kept,
  so packets ease to rest exactly as they do for a pause.
- `data-flow` reports motion, not the reason: it reads `"paused"` for both paused and offline.
  That keeps the SVG-fallback ring warn through the existing
  `.codaf-fabric[data-flow="paused"] .codaf-fabric-ring` rule without a CSS change.
- Queued and running run nodes keep their state tone (teal `ok`) while the worker is offline,
  because `runTone` looks at run state only. The hub and the stopped flow carry the offline
  signal. This is a possible follow-up.

## Warn-tone notices without touching `styles.css`
- `.codaf-banner` has only `ok` and `err` skins, and `styles.css` was off-limits while other
  workers were editing it. A `warn` notice renders as `codaf-banner codaf-alert is-warning`, which
  borrows the warning alert's tint. Measured colours: light `rgb(154,72,9)` on `rgb(255,251,235)`;
  dark `rgb(251,191,36)` on amber at 14%. `NoticeBanner` exposes `data-tone` for tests. A
  dedicated `.codaf-banner.is-warn` would be a cleaner follow-up.

## Real-Chrome QA notes (`/tmp/codaf-qa-107`, never committed)
- `serve.py` takes `CODAF_QA_HEARTBEAT=stale|fresh|none`. Run it without a worker so a stale
  heartbeat stays stale. Use `CODAF_QA_SEED=empty CODAF_QA_HEARTBEAT=none` for the fresh-install
  case.
- To check "no flow animation", take two screenshots of the topology `<canvas>` 1.2 s apart.
  They are byte-identical when offline and differ in the fresh-install control, which proves the
  check can detect motion. Launch with `--enable-unsafe-swiftshader` so `data-renderer` becomes
  `webgl`.
- Each Approve & Launch consumes a ticket. Seed one approvable ticket per viewport/theme pass.
- Clicking a card button scrolls the page, which pushes the top-of-workbench notice above the
  fold. Scroll to the top before the in-context capture.
- Confirmed again: SIGTERM on `serve.py` orphans the pgserver `postgres` process. Stop it with
  `pg_ctl -D <dir> stop -m fast` and delete the data dir.
