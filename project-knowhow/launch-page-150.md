# Home/Launch Package 4: the Launch Page (#150)

Design spec `docs/superpowers/specs/2026-12-18-partyfact-home-launch-design.md` §7. Files:
`frontend/src/home/{Launch,SignInStep}.tsx`, `secureCodeClient.ts` (+ `.fake.ts`), `handoff.ts`,
`tracks.ts` (chip order and placeholders; the `Track` type is `eventDisplay/model.ts`'s), the
Launch section of `home.css`, the `#launch` branch in `Root.tsx` and one hand-off hook in
`App.tsx`. Built on #148's event display (PR #159).

## Detector
- Launch draws `<EventDisplaySvg model={{ ...EMPTY_EVENT, track }} />` inside the Home stage's
  `.pf-stage` / `.pf-stage-detector`, so the detector sits exactly where it does on Home (§7.1).
  The wrapper carries `data-track` and, while a code is issued, `data-pulse="ring-1"`. The pulse
  CSS targets ring 1 as `.pf-det > g:first-of-type > .pf-det-ring` (the first ring group in
  EventDisplaySvg's markup); keep that in step if the SVG's structure changes.
- A fixed 820px detector centred at 66 % runs off the right edge below about 1240px, and the
  shell probe (`test_e2e_home_shell_147.py`, 901px) fails. `.pf-stage-detector` is
  `min(820px, 66vw)` for this reason; do not give Launch its own fixed-size box.

## The request hand-off (Home → Launch → Chat)
- Root swaps Home, Launch and `App` on the hash, so they are never mounted together and React
  state cannot carry the request. `home/handoff.ts` parks it outside React. Nothing goes in the URL.
- **Home → Launch:** `goToLaunch({text, track})` writes the draft to `sessionStorage`
  (`pf-launch-draft`) and sets `#launch`. Launch reads it on mount and keeps it updated as the owner
  types, so a reload of `#launch` (the owner goes to Databricks to approve the code) keeps the text.
  It holds request text only, never a credential. A bare `{text}` (no `track` key) opens on
  Connected ISV; `track: null` is "Not sure yet". **Package 3:** Home's vertex button and Enter in
  its field must call `goToLaunch`. Until Home has a field, the CUJ performs the same hand-off by
  writing the draft and setting the hash.
- **Launch → Chat:** `handOffToChat()` puts `{text, track}` in **module memory**, clears the draft,
  and sets `#workspace`. The freshly mounted `App` peeks at it in a `useState` initializer (peeking
  is safe under StrictMode's double initializer). It then starts on Chat in a new `plan_coding`
  thread: `shown.conversationId = null`, and `restoredConvRef` starts true, so the last-open thread
  is not restored over it. Once `loadState === "ready"` and the CSRF token are known, it takes the
  request (take-once) and calls the existing `handleSubmitPrompt(launchPrompt(req), "plan_coding")`.
  A `launchSentRef` guard covers StrictMode's effect replay. Because it lives in memory, a reload
  never sends a turn twice.
- `launchPrompt()` adds the track as a leading line, `Track: Connected ISV\n<text>` (§7.4). "Not
  sure yet" (track `null`) adds no line.

## Secure-code client and fake
- `createSecureCodeClient(fetch)` reads `/api/me` once, for the CSRF token and `owner_user`, and
  re-reads it after a failure. It POSTs with `X-CoDAF-CSRF` and parses every reply field by field,
  so a reply that carries `device_code` or `access_token` never reaches React state.
  `secureCodeClient.test.ts` sends exactly such a hostile reply.
- Unknown status replies map to `unavailable`. Network or non-2xx status replies map to `null`
  ("couldn't check"). Neither is ever read as signed in. A 422 maps to the code-format hint.
- `createFakeSecureCodeClient()` behaves like the IdP: three tries, then `too_many_tries`
  (restart). Use `startFailure` / `confirmFailure` for a fixed backend error, and `hold()` /
  `release()` to observe Starting.

## Sign-in step (§7.2)
- `useSignIn(client)` is the state machine. `SignInStep` renders it with `data-state`:
  `signed-out | starting | code | wrong-code | not-enabled | signed-in | expired`, plus `loading`,
  `unavailable` and `unreachable`. `data-done="true"` fills the step circle with Lava. The detector
  wrapper gets `data-pulse="ring-1"` while a code is issued.
- A dead flow (`invalid_device_code`, `too_many_tries`, `flow_expired`, `unknown_flow`) reads the
  same to the owner: signed out plus "That sign-in expired. Start again." Other `restart: true`
  failures (`store_error`, `access_denied`, `idp_error`) are signed out with the backend's own
  reason, because "expired" would be untrue. A wrong code with tries left reads "That code didn't
  match. N tries left." ("1 try left"), and the input keeps focus. A failed sign-out stays signed in
  and shows its reason.
- "Finish sign-in" stays enabled, as in the shot. An empty code is caught on the page with the
  backend's own copy ("Enter the confirmation code.") and uses no try.
- Focus: on the first status, the field if signed in, else the sign-in button (§7.4). After sign-in
  it goes to the field. Whenever a step change takes focus away (the panel unmounts, a busy button
  is disabled), `SignInStep` gives it to the step's first enabled button, or to the reason
  (`.pf-note`, `tabIndex=-1`) when the only button is disabled (not enabled). jsdom's
  `fireEvent.click` does not focus the button, so tests `.focus()` it first.
- **Passkey step-up.** Passkeys are off in v1, but `DefaultDenyWebAuthnMiddleware` still requires
  `X-CoDAF-WebAuthn` on these POSTs for an owner who enrolled one (`webauthn_active` in `/api/me`).
  The workstation gets it from `mutatingHeaders`; Launch passes `buildWebAuthnHeader` to the client,
  which hashes the exact raw body it sends. A 401/403 outside the `{error}` envelope (the
  owner/Origin/CSRF/passkey middleware or the proxy) says so; it is not shown as a network failure.
  The dev-mode CUJ bypasses that middleware, so only the unit test covers it.
- The hand-off survives a failure: if the turn is not accepted (no conversation was opened), the
  request is put back in the composer. If the workstation never loads and the owner returns to
  Launch, Launch takes the parked request back into its field.
- The readout (§7.3) is a real `<table>` captioned "This install". `/api/setup/status` reports no
  Sandboxes, judge or tracing state today, so those rows are left out. Never show sample values.

## CSS and real-Chrome findings
- Keyframe steps (`to`, `50%`) are not selectors. `homeStyles.test.ts` now drops `@keyframes`
  blocks before its "every selector contains `.pf-`" scan.
- A real verification URL (`https://adb-<16 digits>.<n>.azuredatabricks.net/device/verification`) is
  far longer than the reference's `https://<workspace>/…`. With `overflow-wrap: anywhere` it broke
  at the hyphen and took three lines, which pushed the panel into the "2 · Your request" label.
  `word-break: break-all` at 13px, plus the confirmation label on its own line, keeps the
  wrong-code panel above the label at 1440×900. At viewport heights near the 760px stage minimum,
  the panel can still reach the label; the fixed layout has no room.
- The focus ring for the request line is drawn on `.pf-field:focus-within`. The input turns off its
  own `:focus-visible` ring, otherwise two rings show.
- The global `button:disabled { opacity: .55 }` would dim a busy button. `.pf-btn[aria-busy="true"]`
  keeps the full Lava while Starting or Finishing; only "not enabled" dims.
- Bundle delta against main 9578f03 (packages 1 and 2 merged): main JS +4.71 kB gzip
  (121.61 → 126.32), CSS +1.38 kB gzip (13.52 → 14.90). With packages 1 and 2, the §8.4 budget
  of 25 kB has used about 11 kB.

## Tests
- `Launch.test.tsx`: one `it.each` table over every §7.2 state on the fake client (text, button and
  disabled state, filled circle, ring-1 pulse, focus, readout rows, no flow id in the DOM). There
  are four behaviour tests for §7.4, covering the draft, tracks and placeholders, the hand-off, and
  Copy → Copied.
- `Root.test.tsx`: Launch → a live `App` remount. The turn goes out once as `plan_coding` with
  `Track: …`, not into the stored thread, and is not resent on a later mount.
- CUJ: `tests/test_e2e_secure_code_cuj_138.py::_launch_journey` (the file with the mock IdP).
  `bootstrap_runtime(orchestrator_transport=…)` mocks the model. Chrome logs **every** non-2xx
  fetch as a console error. The journey asserts that the deliberate wrong code produced exactly
  one such error (the 400 on `/confirm`), clears the list, and then requires zero errors for the
  rest of the journey. The CSP listener is proved live with a blocked remote image. Screenshots are
  `150-cuj-*.png`.
- Pass `add_init_script` a script **body**, not `() => {…}`: a bare arrow function is evaluated
  and never called.
