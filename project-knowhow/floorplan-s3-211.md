# Floorplan S3: the Connections popover and the device-code moment (#211)

Spec: `docs/superpowers/specs/2026-12-20-partyfact-floorplan-design.md` §2.6, §4.2 #19/#20, §6.5.
Builds on `floorplan-s0-201.md`. Files: `frontend/src/state/useConnectionFlows.ts`,
`frontend/src/floor/{DeviceCodeCard,ConnectionsPopover}.tsx`, `floor/connections.styles.css`,
plain-words helpers in `floor/connectionsText.ts`.

## Where the state lives
- **The hook sits in `FloorShell`, above the `Overlay`.** The Overlay unmounts its children when
  closed, so a hook inside the popover would drop a GitHub flow (and its polling) the moment the
  owner closed the popover to go approve. `useConnectionFlows(session, connections)` takes the
  `useConnectionsView` state and returns both sides plus the actions; S6's inline first-run cards
  can reuse it and `DeviceCodeCard` as they are.
- **Flows are local first, then the view's.** The backend sends `databricks.flow` and
  `github.flow` since #220 (`floorplan-asks-220.md`); before that they were null, so a flow was
  the one this page started. A flow the view reports is adopted (and polled) unless the owner cancelled it
  or it ended here: a `dismissed` set of flow ids, or the view's stale pending flow comes back.
- **Writes are the existing modules.** GitHub: `api.connections.startGitHubLogin/pollGitHubLogin/
  logoutGitHub` (CSRF from the session). Databricks: `api.connections.secureCode` (it reads
  `/api/me` for its own CSRF). Cancel is local: neither backend has a cancel route, and a new start
  replaces the pending flow anyway.

## Why the old Settings page lagged after approval, and the fix
- It polled every 5 s, then awaited `refreshAll()` before showing the login: every view, including
  `/api/setup/status` with its 4 s Sandboxes probe. The Floor shows success **from the poll reply**
  (`revealed`), then re-reads **only** the Connections view (`slice.load()` then the commit) and
  clears `revealed` in the same tick as that commit, so nothing flashes back to "Not connected".
- **Back on the tab, poll now.** `visibilitychange`/`focus` polls at once if GitHub's interval has
  passed since the last request (`ghLastAsked`, a ref so it survives effect re-runs). Background
  tabs throttle timers, so this is what makes the reveal instant after approving in another tab.
  It never polls sooner than the interval: GitHub answers `slow_down` (and +5 s) if you do.
- **Blips keep polling.** Network errors, 429 and 5xx reschedule; the vault keeps the pending flow
  on those (`vault.py`). Only a definitive 400 (`access_denied`, `expired_token`, unknown flow) ends
  the flow, in plain words (`githubPollProblem`).
- **"Already authenticated" is success.** Once the vault holds a token, every poll answers 400
  "GitHub session is already authenticated; clear it first" (`vault.py`), and `/auth/start` never
  checked first (since #220 it answers 409 "GitHub is already connected." instead). A lost "authenticated" reply, a cancel racing the winning poll, or a connection
  made in another tab would otherwise strand the owner behind "Start again" until a reload. The
  hook treats it as connected, and any flow that ends with a problem re-reads the Connections view
  (that slice has no `poll`; only `refreshAll` reloads it otherwise). Found by the #211 review.
- **Don't trust `step` for behaviour.** A view flow may name any of `show_code`,
  `enter_confirmation`, `waiting`: GitHub flows are polled whatever the step, and the Databricks
  card always offers the confirmation input. Cancel is disabled while a confirmation is in flight,
  so it can't drop a sign-in the server already accepted.
- **Expiry is a timer at `expires_at`**, not a check on the next render: the steps close with
  "That sign-in expired. Start again." even when nothing else moves. `expires_at` is `now +
  expires_in` from the start reply; `api/secureCode.ts` now parses `expires_in` (`CodeFlow.expiresIn`)
  and `GitHubDeviceStart` names it. Missing, the backends' own defaults apply (900 s, 600 s).

## First-run gating
- The Next line's **Connect** (rule 4) and **Sign in** (rules 2, 5) start the flow as well as
  opening the popover, so the code is on screen as it opens and focus lands on Copy.
- On open the popover focuses the one thing needed, in the Next line's order (an ended sign-in,
  then GitHub, then the background sign-in). It waits a `setTimeout(0)`: child effects run before
  the Overlay's, which focuses the panel. When one sign-in connects, focus moves on to the other
  if it still needs the owner. The card that just connected parks focus on its own heading first
  (child effect again), so the popover treats "on a `.fp-dcc-head`" as focus lost.

## Pitfalls found in real Chrome
- **Slice sheets lose ties to `floor.css`.** A component sheet imported by a module that
  `FloorShell` imports *before* `./floor.css` lands earlier in the cascade, so the
  `.fp-shell :where(button)` reset (0,1,0) wins a tie and zeroes `padding`. Card buttons use
  `.fp-shell .fp-dcc-btn` (0,2,0). Variables (`--fp-btn-*`) are unaffected: the reset reads them.
- **The workstation skins every `<input>`** (`input:focus-visible` at (0,1,1) draws a Lava-ink
  ring; `input { min-width: 190px }`). `.fp-dcc-input` resets both.
- **Long workspace hosts** wrapped mid-word with `overflow-wrap: anywhere`; the address now carries
  `<wbr>` after each "/" and "." (`breakable()`), and `anywhere` is only the last resort.
- **No regex lookbehind in `src/`.** Vite 6 keeps esbuild's safari14 target and turns `/(?<=…)/`
  into `new RegExp(...)`, which throws a SyntaxError on Safari before 16.4 when it runs; `src/` has
  no error boundary, so the whole page blanks. `breakable()` uses a `match` instead. Check with
  `grep -E '\(\?<[=!]' dist/assets/*.js`.
- **A re-sign-in is not a disconnection.** Starting "Sign in again" while signed in drew the dot as
  pending and un-joined the hairline; runs keep going meanwhile, so the dot stays on.
- **Style guard.** `styles.test.ts` now reads `floor.css` plus every `floor/*.styles.css` (the
  `*.styles.css` name is what vitest's `css.include` serves), so each slice keeps its own sheet.

## Fakes
- `connecting` starts with both flows mid-flight **in the view** (ahead of the backend, allowed in
  `api/fake/`), so `#floor/connections?fake=connecting` shows both cards on load. The fake now
  mirrors the services: codes expire (`FAKE_CODE_TTL`, on `advance`), a wrong confirmation code uses
  one of three tries (`FAKE_CODES.confirmation` is `AB12-CD34`), GitHub polls answer the vault's own
  400 details. Adopted flows poll on the 5 s default, so the dev screen connects GitHub ~10 s in.

## CUJ
- `tests/test_e2e_floor_cuj.py` swaps `app.state.github_vault` (after `rt.attach_to`) for a real
  `GitHubTokenVault` on `httpx.MockTransport`: `/login/device/code` (interval 1), then
  `authorization_pending` until the test sets `_GITHUB["approved"]`, then a fake token and `/user`.
  Wait for a pending poll explicitly: with a 1 s interval the first one may not have fired yet.
  Reset the module-level `_GITHUB` at the start of the test (a rerun would start approved), and
  *wait* for the top bar's label: the card reveals from the poll reply one Connections re-read
  before the top bar does.
  Databricks uses the loopback `SecureCodeIdP` (`confirmation_code_for(user_code)`). Grant
  `clipboard-read`/`-write` to check Copy with `navigator.clipboard.readText()`. Never click
  "Open …": the new tab would be a foreign request.
