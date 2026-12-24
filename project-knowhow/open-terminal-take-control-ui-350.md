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
- **Explainer first** (design "UX"): what you type goes to the pane, Esc interrupts, input waits
  mid-turn, `!` isn't guarded, and in a shared Sandbox the control notice. One more click, and
  the owner sees the consequences before the keys go live.
- **Escape.** In control, Escape in the screen is the worker's (xterm stops it reaching the
  panel; the panel also never closes on it); elsewhere in the panel it goes back to typing. It
  answers no to the Ctrl-C question and closes the explainer. In view it closes the panel.
- **Held input and the Ctrl-C question sit under the screen,** not over it: the pane's composer
  and spinner are its bottom lines, and nothing may cover state. The held line scrolls into
  view once, when it appears; focus brings the question into view. Both have a phone
  `scroll-margin-bottom` so the docked composer never covers them.
- **The `!` warning** stays in the banner from the first `unguarded_command` frame until control
  ends (the frame itself is replaced by the next one).
- **A socket that drops in control** reconnects view-only (as #349 does) and says "The connection
  dropped, so control ended."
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
