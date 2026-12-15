---
description: Keeping a pinned CoDAF tab live (#96). The visibility-aware useLiveRefresh poll, draft-safe background refresh, stale-response guard, Reconnecting chip, unread tab title, and how to test it with fake timers and two real-Chrome contexts.
---

# Live Pinned-Tab Refresh Know-How

Verified while building issue #96 (`frontend/src/hooks/useLiveRefresh.ts`, `useAttentionTitle.ts`,
`refreshBackgroundState` in `App.tsx`) against the live `DualListenerServer` + pgserver in headless Chrome.

## Poll design
- Chain `setTimeout` calls instead of using `setInterval`, because the backoff changes the delay
  (`15s -> 30s -> 60s`, capped, reset on the first success). Re-arm the timer when a refresh
  **starts** as well as when it settles: a refresh that never settles then cannot stall the loop,
  because each tick sees `inFlight` and skips.
- Hidden tab means zero requests. Clear the timer on `visibilitychange` to hidden, have `schedule()`
  refuse to arm while hidden, and do not re-arm when an in-flight refresh settles after the tab hid.
  The hook stays idle until the tab is visible again and then refetches straight away.
- Switching back to a tab fires `visibilitychange` and `focus` together. Single-flight plus a 1s
  coalesce window measured from the last refresh **start** keeps that to one request.
- The hook does not fire on mount (`App` already runs the full `refreshLiveState`). It is gated with
  `enabled: isLiveMode && loadState === "ready"`, so test renders that pass `initialAttention` never poll.

## Draft-safe background refresh
- `refreshBackgroundState` fetches only `/api/attention`, `/api/runs` and `/api/worker/status` and sets
  only `attention`, `runs` and `paused`. It never touches `loadState`/`loadError`/`refreshing`, so a
  blip cannot swap the page for the error banner or the skeleton loader.
- A network error or 5xx **rejects**, which is what drives `reconnecting`. 4xx slices are skipped quietly.
- Drafts survive because `AttentionQueue` keys answers by `item.id` and items keep stable ids across
  refreshes. Replacing the `attention` array does not remount the inputs, and in real Chrome even the
  caret focus stays put. `FactoryCanvas3D` already keys its scene on `runsKey`, not on array identity.
- Stale-response race: a poll that started before an action's `refreshLiveState` can land after it and
  bring back the approved ticket. `liveStateGenRef` is bumped at the start of every full refresh, and a
  background result whose generation changed is dropped. `App.liveRefresh.test.tsx` covers this.
  Known residual: `handleTogglePause` sets `paused` without a full refresh, so a poll in flight during
  that click can briefly show the old worker state until the next tick (15s at most).

## Testing
- Vitest fake timers: drive time with `await act(async () => { await vi.advanceTimersByTimeAsync(ms) })`.
  RTL `waitFor` hangs under Vitest fake timers. Stub `fetch` with plain `{ ok, status, json }` objects
  instead of undici `Response`. Override `document.visibilityState` with a configurable getter and
  `delete` the own property in `afterEach`.
- Put App-level live tests in their own file (`App.liveRefresh.test.tsx`) so parallel workers editing
  `App.test.tsx` do not conflict.
- Real Chrome: separate Playwright contexts on `#attention` both report `visibilityState === "visible"`
  in headless mode. Approving a ticket in context B updated context A's badge, heading and title from
  6 to 5 within one poll (about 8.5s) with no clicks, and the typed draft and its focus stayed intact.
- `page.route("**/api/attention", r => r.abort())` brings up the chip within one tick. After `unroute`,
  it clears at the next backed-off attempt (30s after one failure). The aborted request logs one
  Chrome `net::ERR_FAILED` console error. That is expected during an induced fault and appears in no other case.
- `.codaf-pill` has `overflow: hidden`, so the overflow probe's `scroll-overflow` check (which only
  looks at `overflow: visible`) skips pills. Measure `scrollWidth <= clientWidth` on the chip itself.
  "Reconnecting…" measured 115/115px at both 1440 and 1024.
