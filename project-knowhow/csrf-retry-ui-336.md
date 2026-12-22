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
- **A CSRF refusal** is `403` with a detail that matches `/\bcsrf\b/i`. The backend says
  "Missing or invalid X-CoDAF-CSRF token", the fake says "CSRF token missing or invalid", and
  `\b` matches after `-`. It is read from `resp.clone()`, and the original body is drained,
  because an unread reply stays open in Chrome. A 403 without that word (owner, Origin, a
  route's own refusal) is returned as it is, with no retry. The CSRF check runs in the
  middleware before the body is read, so the refused write never happened and sending it
  again is safe.
- **One retry.** On a refusal, `Http.fetch` does the following:
  1. It re-reads `/api/me`.
  2. It records the refused token as stale and the new one as `fresh`.
  3. It sends the same `init` once more with `X-CoDAF-CSRF` set to the new token, using a
     `Headers` copy so other headers keep their case-insensitive names.

  After that, a write that still carries a stale token (the session state keeps passing its
  load-time token) is sent with `fresh` straight away, with no second refusal.
- **Still refused (or `/api/me` unreadable):**
  - The reply is a synthesized `403` whose body is
    `{detail, error: {code: "restarted", message}}` with `RESTARTED_MESSAGE` ("PartyFact
    restarted. Reload the page to continue."). It carries both error shapes the modules read:
    `errorDetail` reads `detail`; skills and secure-code read `error.message`.
  - So every surface says the same plain words where it failed, for example "Not sent:
    PartyFact restarted. …".
  - `Http.restarted` turns on and `onRestarted` listeners are called once. It stays on until
    the page reloads.

## The notice
- `state/useRestarted` (`useSyncExternalStore(http.onRestarted, () => http.restarted)`) and
  `floor/RestartNotice` are mounted once in `FloorShell`, right after the TopBar. That puts it
  inside `.fp-shell` (so the `--fp-btn-*` reset applies), outside `.fp-stage` (so the agent
  panel's inert cover never reaches it), and early in the tab order.
- It shows `role="alert"` with the sentence and a **Reload** button (`location.reload()`;
  tests inject `reload`). It does not take focus, so the owner's typing is not interrupted.
- It is a card in the flow under the bar, `position: sticky` at the bar's height and z 45.
  So it pushes the page down rather than covering the Next line, which a first fixed version
  did on a phone (seen in the screenshots), stays in view while the page scrolls, and stacks
  over the overlays (40) and under the palette (50).
- Ink, not Lava: the Reload fill is `--ink` with `--surface` text in both themes, so the Next
  line keeps the one Lava action.
- It has one entry animation with `--dur-2` and `--ease-out`, and none under reduced motion. On
  a phone it is full width with the button under the words.

## Tests
- `api/http.test.ts`: the retry and its exact request order, the fresh token reused, the plain
  words after a second refusal (retried once, listeners told once), a non-CSRF 403 left alone,
  and the secure-code client recovering.
- `floor/RestartNotice.test.tsx`: the notice through the fake's `world.failures`, then Reload.
- `api/fake/scenarios.test.ts`: the fake's CSRF check is now asserted on the transport, because
  the client's retry gets past a wrong token (it re-reads `/api/me`).
- **CUJ** (`_check_csrf_restart_336` in the first-session test): `page.route` hands the page
  a stale `/api/me` token (`"0" * 64`), so the **real** middleware refuses the bubble's send.
  - Once: the requests are `POST 403`, `GET 200`, `POST 409`, and the bubble shows the route's
    own words.
  - Always stale: `POST 403`, `GET 200`, `POST 403`, then the notice. "CSRF" appears nowhere
    in the page text, and Reload brings a page whose send reaches the route.
  - The screenshots are `336-restarted-<view>-<theme>.png`. Chrome logs each refused write as
    a console error, so the check removes exactly those lines.
