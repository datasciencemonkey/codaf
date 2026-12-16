---
description: Opt-in desktop notifications and a truthful urgent count (#113). countUrgentAttention drops getting_started from the (N) title and nav badge; useAttentionNotifications seeds on the first ready batch, diffs dedup keys, and builds plain copy from structured fields only; why a hidden tab must keep polling once opted in; the aria-pressed Bell with no styles.css change; Notification API pitfalls (Android illegal constructor, CSP blocks Playwright wait_for_function, background-job SIGINT).
---

# Browser Attention Notifications Know-How

Verified while building issue #113 (`frontend/src/hooks/useAttentionNotifications.ts`,
`countUrgentAttention` in `useAttentionTitle.ts`, `pollWhileHidden` in `useLiveRefresh.ts`, and the
topbar Bell in `App.tsx`). Checked with vitest and in headless Chrome at 1440x900 and 390x844, light
and dark, against the live `DualListenerServer` and pgserver.

## Urgent count
- `countUrgentAttention(items)` skips `getting_started`. The tab title (`useAttentionTitle`) and the
  sidebar Attention Queue badge both use it, so a workstation with 0 factories shows `0` and a plain
  `CoDAF — CoDA Factory` title. This closes the known side effect recorded in
  `attention-queue-truthfulness.md`.
- The queue heading (`Attention Queue (N)`) and the All chip still count cards on screen, so they
  include the Get started card. That is a count of cards, not an alarm. They live in
  `AttentionQueue.tsx`, which this issue did not touch.
- Unknown kinds from a newer backend count as urgent. Excluding a kind has to be a deliberate
  decision, never the default.

## Notification semantics (`useAttentionNotifications`)
- Alertable kinds are `awaiting_input`, `needs_human` and `failed`, keyed as `${kind}:${id}`, plus
  `stale_heartbeat`, keyed as the constant `stale_heartbeat`. An offline worker counts as one
  condition even if the worker id changes. The `tag` is `codaf:<key>`, so the OS replaces a
  duplicate toast instead of stacking it.
- On every items change, the hook replaces the seen set with the current keys and notifies only for
  keys that are new. Polls that return the same queue stay silent. An item that leaves the queue
  and comes back notifies again.
- The first batch only seeds the seen set. App's `attention` starts as `[]` while `loadState` is
  still `loading`, so the hook takes `ready: loadState === "ready"`. Without that, the first real
  fetch would look like "everything is new" and notify for every pre-existing item. Seeding happens
  once; later `error` and `ready` flips do not re-seed.
- Seen keys update even while notifications are disabled. Switching them on does not notify for
  what is already queued.
- `onFocusAttention` is held in a ref, so a click always runs App's latest `setTab("attention")`.
  The click handler calls `window.focus()`, then the callback, then `notification.close()`.

## Never put agent prose in an OS toast
- The title and body come only from structured, server-built fields: `factory_id`, `issue_number`,
  `run_id`, `attempt` and `age_seconds`. The `question` and `summary` fields hold untrusted agent
  output (invariant 9) and can carry pasted secrets. Some Linux notification daemons render body
  markup. `plain()` also strips `<>` and control characters and caps identifiers at 64 characters.
- Secret-scan pre-commit hook: a literal `ghp_…` test fixture blocks the commit. Build fake
  credentials at runtime (`"ghp_" + "A".repeat(36)`), as `tests/test_bundle_checker.py` does.

## A hidden tab must keep polling once the owner opts in
- `useLiveRefresh` makes zero requests while `document.visibilityState === "hidden"` (#96). That
  would leave notifications silent in exactly the case they exist for: the owner is in another tab.
  The new `pollWhileHidden` option (off by default) keeps the timer armed while hidden. App sets it
  to `notificationsEnabled`, so tabs that have not opted in behave exactly as before.
- Chrome still throttles hidden-tab timers (intensive throttling limits chained timers to about
  once a minute after 5 minutes hidden). Expect pings within roughly 15-60s, not instantly.

## Preference and permission (`useNotificationPreference`)
- The opt-in is stored under `codaf-notifications-enabled`, a constant in the `.ts` hook. The
  `styles.test.ts` `codaf-*` class scan only reads `.tsx` files, so it never needed a
  `storageKeys` entry.
- `enabled` starts as `stored === "true" && Notification.permission === "granted"`. If the site is
  later blocked, the Bell never claims to be on.
- `toggle()` returns `enabled | disabled | denied | unsupported` and prompts only while permission
  is `default`. `notificationToggleNotice()` turns the outcome into an ok or warn `showNotice`.
  Dismissing the prompt counts as `denied` and stores nothing.
- `new Notification()` throws `TypeError: Illegal constructor` on Chrome for Android (it requires
  `ServiceWorkerRegistration.showNotification`). The constructor is wrapped in `try`/`catch`, so a
  missed toast never breaks the poll. iOS Safari exposes `Notification` only to installed PWAs, so
  the Bell explains that notifications are unsupported there.

## Bell styling with zero `styles.css` changes
- `.btn-icon` has no `.is-active` skin, but the global `button[aria-pressed="true"]` rule already
  applies the accent fill (plus its `:hover:not(:disabled)` partner). The Bell uses
  `aria-pressed={enabled}` with a fixed `aria-label="Desktop notifications"`: a toggle button
  should keep a constant name and expose its state through `aria-pressed`. The `title` changes with
  the state, and the icon switches between `BellIcon` and `BellOffIcon` (bell with a slash).
- Measure the pressed fill only after the `--dur-fast` background transition and with the pointer
  moved off the button. A read taken straight after the click returned a mid-transition colour
  (`rgb(244,227,226)` in light) or the hover skin.
- At 390px the Bell adds 40px to the topbar. The page `scrollWidth` and the topbar
  `scrollWidth/clientWidth` stayed at 390/390. The dev-only "Dev bypass" pill makes the topbar
  title ellipsize to "Attention …"; the full heading sits directly below it.

## Real-Chrome QA harness (`/tmp`, never committed)
- Seed `CODAF_QA_SEED=empty CODAF_QA_GITHUB=0`, plus a heartbeat at `NOW() + interval '2 hours'`.
  The backend clamps a future row to age 0, so the worker stays online for the whole run with no
  real worker. To produce a "new urgent item", age the heartbeat to `NOW() - interval '10 minutes'`
  through psycopg. One poll later the `stale_heartbeat` item, the badge `1` and the Worker offline
  ping all appear.
- `context.grant_permissions(["notifications"], origin=BASE)` makes `Notification.permission`
  `granted` in headless Chrome. Use CDP `Browser.setPermission` with `setting: "denied"` to
  exercise a blocked site. An init script that subclasses `window.Notification` records each toast
  (title, body, tag) and keeps the instance, so the test can call `onclick` (headless shows no OS
  toast to click).
- The strict CSP (`script-src 'self'`, no `unsafe-eval`) breaks Playwright's
  `page.wait_for_function("…")` polling with an `EvalError`. Poll with `page.evaluate("() => …")`
  in a Python loop instead.
- Headless contexts always report `visible`. To simulate a hidden tab, define
  `document.visibilityState` as `hidden` and dispatch `visibilitychange`. Delete the own property to
  restore visibility.
- A server started with `nohup … &` from a non-interactive shell ignores SIGINT. Use SIGTERM, then
  `pg_ctl -D <dir> stop -m fast` for the orphaned pgserver.
