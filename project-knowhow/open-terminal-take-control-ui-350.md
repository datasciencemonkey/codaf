# Open terminal PR3: Take control, frontend (#350, #359)

The frontend half of Take control on #362's protocol (`open-terminal-350.md`), on the panel of
#349 (`open-terminal-panel-349.md`). Design: `docs/superpowers/specs/2026-12-23-open-terminal-design.md`
("UX", owner decisions 2 and 3).

## Where it lives
- `frontend/src/api/runTerminal.ts`: `terminal_control` read as `TerminalControl` (camelCase,
  `CONTROL_REASONS`), the browser's frames (`toRelay`: take_control, hand_back, confirm/cancel
  `interrupt`, discard_held), `inputFrame` (binary) and `takeControl(runId, socketId, csrf)`, the
  ticket POST. `Socket.send` takes `string | Uint8Array`.
- `frontend/src/floor/terminalModel.ts`: `CONTROL_COPY`, `TURN_WORD` and `controlSaid(was, now)`,
  which decides what a frame says once (a drop, a refusal, a held send, a Ctrl-C sent).
- `frontend/src/state/useRunTerminal.ts`: `control` (the socket's newest frame), `said`, `taking`,
  `unguarded`, and the actions. The ticket goes only on the socket it was minted for: a socket
  that reconnected while the POST was out says "take control again".
- `frontend/src/floor/RunTerminal.tsx` + `terminalControl.styles.css`: the explainer, the amber
  banner with Hand back, held input with Discard, the Ctrl-C alertdialog, the said line, the
  blocked reason. `Floor.tsx` passes `session.csrfToken` in `RunTerminalContext`.
- `terminalScreen.ts`: `input(onData | null)` and `focus()`. xterm takes keys only while
  `input` has a handler (`disableStdin` false); cleared, it is deaf again.
- Fakes: `terminal.fake.ts` speaks the whole protocol (tickets, one writer, held input while
  `busyUntil`, the Ctrl-C confirm and its 10 s timeout, `!`, the 5 min idle drop) and fills
  `RunView.terminal.sandbox_id` / `control_blocked_reason`. Run 50 of `openTerminal` is mid-turn
  for its first 45 s.

## Decisions and why
- **The frame decides, not the run view.** The button needs `socket_id`, which only the socket's
  own `terminal_control` has, so Take control shows only once that frame says
  `can_take_control`. Before it, the run view's `control_blocked_reason` is the words.
- **Explainer first** (design "UX"): what you type goes to the pane, Esc interrupts, F6 leaves
  the screen, input waits mid-turn, `!` isn't guarded, and in a shared Sandbox the control
  notice. Cancel has focus (as every asked-in-place box), so a held Enter can't skip it. It goes
  away whenever the offer does, and never comes back on its own.
- **No keyboard trap (WCAG 2.1.2; the un-anchored review's blocker).** xterm swallows Tab,
  Shift+Tab and Escape. `screenKey` (via `attachCustomKeyEventHandler`) hands them back to the
  page while watching; in control they are the worker's (Claude's completion, mode switch,
  interrupt), so F6 is kept back: it moves the keyboard to Hand back and sends nothing. The
  CUJ presses Tab and F6 in the real xterm. Escape elsewhere in the panel in control goes back
  to typing; it answers no to the Ctrl-C question and closes the explainer; in view it closes
  the panel.
- **Focus moves only while it is the panel's** (or `body`'s): a grant that lands, or the Ctrl-C
  question timing out, never pulls the keyboard out of the agent composer mid-sentence and into
  the worker's pane. Hand back, a drop or a refusal put it on Take control; Discard on the screen.
- **Held input and the Ctrl-C question sit under the screen,** not over it: the pane's composer
  and spinner are its bottom lines, and nothing may cover state. The held line scrolls into
  view once, when it appears; focus brings the question into view. Both have a phone
  `scroll-margin-bottom` so the docked composer never covers them.
- **The `!` warning** stays in the banner from the first `unguarded_command` frame until control
  ends (the frame itself is replaced by the next one).
- **A socket that drops in control** reconnects view-only (as #349 does) and says "The connection
  dropped, so control ended."; one that won't come back (4410, 4411, 1009, …) says "Control
  ended with the terminal."
- **What `type()` never sends:** xterm's own answers and focus reports (`isTerminalAnswer`: #362's
  `_REPLY` plus `CSI ? r;c R` and `CSI I`/`CSI O`, which the backend misses), so a chatty pane
  can't keep the lease alive or fill the held line; and a frame past 64 KiB (one paste is one
  `onData`), which the relay would answer with 1009 and end control: it is said instead, never
  split (splitting would break the backend's per-frame paste and Ctrl-C reading).
- **Held input that is full** comes as another `held` frame whose `held_bytes` didn't grow:
  `controlSaid` says the backend's "Held input is full" rather than "Will send".
- **"Taking control…" never sticks:** 35 s after the ticket went (past its 30 s), no grant or
  refusal says "Take control didn't answer. Try again."
- **The shared notice reads the control frame too:** the relay sends no `terminal_state` while in
  control, so `opened.sharedSandbox` can be stale after a hand back.
- **Copy SSH command** reads the typed `RunView.terminal.sandbox_id` (#361); nothing shows while
  it is null.

## Contract notes
- `terminal_control` is in `shared/events.schema.json` only (no TS is generated from it). A
  node-environment test (`runTerminal.control.test.ts`) reads the schema and fails when a field
  or a reason is added that the parser doesn't read. It must be node: in jsdom, vite's
  `fs.allow` denies `?raw` imports from outside `frontend/` ("Denied ID").

## Pitfalls
- **Chrome 156's `scrollIntoView()` returns a Promise.** An expression-bodied
  `useEffect(() => el.scrollIntoView(...))` hands React a non-function "cleanup", and the
  unmount throws `d is not a function`, which the LoadBoundary shows as "PartyFact didn't load".
  jsdom returns undefined, so only the CUJ catches it. Always give effects a block body.
- Playwright passes `(route, request)` to a `page.route` handler with a second parameter, even a
  defaulted one: bind loop state through a factory (`_ticket_route(posts)`), not a default arg.
- `page.keyboard.press("Control+c")` in a focused xterm sends `\x03` as one binary frame.
- The fake reads the turn as `unknown` right after a grant, as the backend does: a test of held
  input `advance`s once before typing.
