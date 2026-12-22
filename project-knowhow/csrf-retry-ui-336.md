# Writes after a restart (#336, frontend)

**Symptom (owner, live on dev, 2026-12-22).** The Message-the-worker bubble said "Not sent:
Missing or invalid X-CoDAF-CSRF token" after a redeploy. Two problems caused it:
- The page kept the CSRF token it read from `/api/me` at load, and the old backend minted a new
  secret on every start (fixed in be-#336).
- Every write showed the middleware's `detail` as it was: jargon with no way forward.

## The recovery lives in `src/api/http.ts`, under every write
- **`Http.fetch(path, init)`** is now the one door to `transport.fetch`. `send`/`write` are
  built on it, and three modules used to bypass it and now go through it:
  - the skills transport (`http.send`);
  - the secure-code client, which keeps its own `/api/me` copy forever (`http.fetch` from
    `connections.ts`);
  - the run transcript read.
  `boundary.test.ts` fails on any `transport.fetch(` outside `http.ts`.
- **A CSRF refusal** is `403` with exactly the middleware's detail, "Missing or invalid
  X-CoDAF-CSRF token" (`CSRF_REFUSED_DETAIL`). The fake now says the same words.
  - It has to be exact. A first version matched `/\bcsrf\b/i`, but a route's own 403 can echo
    the owner's text: `a2ui.py`'s "Action 'csrf' is privileged" would have turned the banner on
    (review finding).
  - It is read from `resp.clone()`, and the original body is drained, because an unread reply
    stays open in Chrome.
  - Any other 403 (owner, Origin, a route's own refusal) is returned as it is, with no retry. The CSRF check runs in the
  middleware before the body is read, so the refused write never happened and sending it
  again is safe.
- **One retry.** On a refusal, `Http.fetch` does the following:
  1. It re-reads `/api/me`. One read is shared by every write refused while it is in flight.
  2. It records the refused token as stale and the new one as `fresh`.
  3. It sends the same `init` once more with `X-CoDAF-CSRF` set to the new token, using a
     `Headers` copy so other headers keep their case-insensitive names.

  After that, a write that still carries a stale token (the session state keeps passing its
  load-time token) is sent with `fresh` straight away, with no second refusal. Only this
  origin's paths (`/…`, never `//…` or a full URL) carry a token or get the recovery.
- **Still refused (or `/api/me` unreadable):**
  - The reply is a synthesized `403` whose body is
    `{detail, error: {code: "restarted", message}}` with `RESTARTED_MESSAGE` ("PartyFact
    restarted. Reload the page to continue."). It carries both error shapes the modules read:
    `errorDetail` reads `detail`; skills and secure-code read `error.message`.
  - Surfaces that show the reply's own words now say it where they failed, for example "Not
    sent: PartyFact restarted. …". A few map a failure by its status to their own copy and do
    not show it:
    - GitHub start says "PartyFact didn't accept this request from the page…"
      (`connectionsText.ts`).
    - Agent actions and New conversation use their fallbacks (`agentActions.ts`).
    None of them names the header, and the notice carries the sentence.
  - `Http.restarted` turns on. It also turns on when `/api/me` cannot be read (mid-redeploy),
    in which case there is no retry.
  - The next write the server accepts (any reply that passed the CSRF check, a 409 included)
    turns it off again, so the banner never outlives the problem.
  - `onRestarted` listeners hear every change.

## The notice
- `state/useRestarted` (`useSyncExternalStore(http.onRestarted, () => http.restarted)`) and
  `floor/RestartNotice` are mounted once in `FloorShell`, right after the TopBar. That puts it
  inside `.fp-shell` (so the `--fp-btn-*` reset applies), outside `.fp-stage` (so the agent
  panel's inert cover never reaches it), and early in the tab order.
- The sentence is the `role="alert"`, alone. A control inside an alert is read out as part of
  it. **Reload** is beside it (`location.reload()`; tests inject `reload`). It does not take
  focus, so the owner's typing is not interrupted.
- It is a card in the flow under the bar, `position: sticky` at the bar's height.
  - A first fixed version covered the Next line on a phone (seen in the screenshots). In the
    flow it pushes the page down instead, and it stays in view while the page scrolls.
  - From 1180 px up it is centred over the Floor's column:
    `translate: calc(-(gap + dock) / 2) 0`. The stage grid is centred, so the column's centre
    sits half the dock and its gap left of the window's. The `translate` property composes
    with the entry animation's `transform`.
  - z 35: over the agent panel (15), under the overlays (40). At z 45 it covered a phone's
    full-screen Connections sheet and the desktop popover's title (review finding). The
    overlays are modal, so covering it until one closes is right.
  - The CUJ asserts what is on top at its centre (`elementFromPoint`).
- Ink, not Lava: the Reload fill is `--ink` with `--surface` text in both themes, so the Next
  line keeps the one Lava action.
- It has one entry animation with `--dur-2` and `--ease-out`, and none under reduced motion.
  On a phone (the 640 px breakpoint) it is full width with a 44 px button under the words.
- It is documented in `frontend/DESIGN.md` Components as a deliberate exception to "no cards"
  and to "shadow on overlays only".

## Tests
- `api/http.test.ts`:
  - the retry and its exact request order, with `Content-Type` kept;
  - the fresh token reused;
  - one shared `/api/me` read;
  - the plain words after a second refusal (retried once);
  - an unreadable `/api/me` that a later accepted write clears;
  - a route's 403 that says "csrf" left alone;
  - the secure-code client recovering. Its `liveTransport` default parameter is gone, so it
    cannot bypass the recovery.
- `boundary.test.ts` bans `[tT]ransport.fetch(` everywhere except `http.ts`.
- `floor/RestartNotice.test.tsx`: the notice through the fake's `world.failures`, then Reload.
- `api/fake/scenarios.test.ts`: the fake's CSRF check is now asserted on the transport, because
  the client's retry gets past a wrong token (it re-reads `/api/me`).
- **CUJ** (`_check_csrf_restart_336` in the first-session test): `page.route` hands the page
  a stale `/api/me` token (`"0" * 64`), so the **real** middleware refuses the bubble's send.
  - Once: the requests are `POST 403`, `GET 200`, `POST 409`, and the bubble shows the route's
    own words.
  - Always stale: `POST 403`, `GET 200`, `POST 403`, then the notice. "CSRF" appears nowhere
    in the page text, and Reload brings a page whose send reaches the route.
  - With Connections open, the sheet or popover is on top, and Escape shows the notice again.
  - The screenshots are `336-restarted-<view>-<theme>.png` and
    `336-restarted-connections-<view>-<theme>.png`. Chrome logs each refused write as a console
    error, so the check removes exactly those lines.
  - It adds 6.7 s in CI mode (desktop, light).
