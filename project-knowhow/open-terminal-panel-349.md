# Open terminal PR2: the panel on a run (#349, frontend)

PR2 of the Open terminal design (`docs/superpowers/specs/2026-12-23-open-terminal-design.md`,
#347): "Open terminal" on a focused bay opens the worker's own pane, view-only, over #348's relay
(`open-terminal-348.md`). Take control is PR3.

## Where it lives
- `frontend/src/api/runTerminal.ts`: the one module that reads the relay's wire (frames, close
  codes, the socket path). `http.ts` gained the `Socket` type, `Transport.openSocket` (optional,
  so test transports need nothing) and `Http.socket`; `boundary.test.ts` now keeps `new
  WebSocket(` inside `src/api` too (the parked `terminal/TerminalView.tsx` is the one exception).
- `frontend/src/floor/terminalModel.ts`: `terminalOffer` (reads `RunView.terminal`), the phases,
  their words and next steps (`PHASE_COPY`, `nextSteps`), `afterClose` and `sshCommand`.
- `frontend/src/state/useRunTerminal.ts`: the socket's life (reconnects, watchdog, hidden tab).
- `frontend/src/floor/terminalScreen.ts` (hardened options, link check, the lazy loader) and
  `terminalXterm.ts` (the only module that imports xterm and its CSS: its own 333 kB chunk).
- `frontend/src/floor/RunTerminal.tsx` + `terminal.styles.css`: the slot and the panel, mounted
  once in `RunDetail` under the watch line. `Floor.tsx` provides `RunTerminalContext` (the Next
  line's sign-in for `signed_out`); `RunBay` passes `onRetry` for Re-run.
- Fakes: `api/fake/terminal.fake.ts` (the relay in memory and `RunView.terminal`), the
  `openTerminal` scenario (own, shared, starting, direct, unreachable and headless runs).

## The wire as #348 speaks it (PR #354)
- Binary frames: the pane's bytes. Text frames: `{event, data}` JSON, `terminal_open` (`mode`,
  `source`, `closes_at`, `shared_sandbox`), `terminal_ping` (every 25 s) and `terminal_closed`
  (`kind`, `code`, `reason`) just before every close. **The browser sends nothing**: no input, no
  resize, no pong. Omnigent's own text frames (`tmux-replies`, `clipboard-write`) never arrive.
- **No pane size on the wire.** Omnigent's pane stays 80x24 while no client resizes it (#348
  gate 2), so the screen draws at 80x24 and scales its font to the width it has.
- How the panel reads each close (`afterClose`): 4401 expired reconnects at once and silently (a
  second 4401 before the pane is back: "Reload the page"); 4425 starting is tried again on its
  own schedule (2, 3, 5, 10, 15 s, 40 tries) as "Worker starting…", which is how a starting worker
  auto-attaches; 1012, 4408 lagging and any dropped connection (< 4000) back off 1-30 s, then Try
  again; a socket silent for 60 s is closed (4000) and treated as a drop. 4403 signed_out (Sign
  in), 4404, 4409, 4410 gone (See results, Re-run), 4411 exited (Watch again, Open in Omni), 4429,
  4502 and 1000/1009/1011 are said once. An app code this build doesn't know is never retried;
  the relay's own `reason` is shown for it.
- A hidden tab stops after 15 minutes and starts again when it is back.

## RunView.terminal (#354) and the SSH command
- The slot reads `RunView.terminal` (`can_open`, `blocked_reason`, `path` omni|direct|null,
  `can_take_control`, `shared_sandbox`): null (the flag off, or no pane any more) shows nothing,
  `can_open` false a disabled button with the backend's reason beside it (`aria-describedby`).
  Take control stays hidden until PR3, whatever `can_take_control` says.
- "Pane resolved inside the Sandbox": from `terminal_open.source == "sandbox_bridge"` once
  attached, from the view's `path == "direct"` before.
- The shared-Sandbox notice: the view's `shared_sandbox` or the frame's.
- **Copy SSH command needs `sandbox_id`, which the contract doesn't have** (the backend ask):
  `databricks sandbox ssh` takes the id, and `RunView.sandbox.name` is the `pf-run-*` display name
  (#139 made them differ; the legacy `/api/runs` `ssh_command` still uses the name). `sshCommandOf`
  reads `terminal.sandbox_id` ahead of the contract and validates it against the platform's id
  grammar, so nothing shows until the backend sends it; the CUJ hands it.
- Regenerating `schema.ts` here also brought #346's `via`/`mcp_client` (the contract had them;
  nobody had run `api:gen`): the fakes and `readChatFrame` fill them (null from an older backend).

## Hardening (R3 §5.7, must-have 11)
- No xterm addon at all (the image addon needs `wasm-unsafe-eval`; the clipboard addon turns an
  agent's OSC 52 into a clipboard write). `terminalScreen.test.ts` greps `terminalXterm.ts` for it.
- `disableStdin: true` also stops the terminal's own answers (DA, CPR, OSC 10/11), live in the CUJ.
- `linkHandler` takes http(s) only (`terminalLink`); the panel shows the real host and opens it in
  a new tab with `noopener,noreferrer` only on Open link. `onTitleChange`, `onBell` and `paste`
  are never wired; `windowOptions` stays `{}`; CSP unchanged (the CUJ sees 0 violations).

## Testing pitfalls
- **xterm can't run in jsdom** (`matchMedia`, then canvas `getContext`). The panel tests
  `vi.mock("./terminalScreen")` with a recorder; the real screen is covered by the CUJ.
- An `ArrayBuffer` from jsdom's `TextEncoder` fails `instanceof ArrayBuffer` (another realm):
  `parseFrame` checks the tag.
- The panel's text is also in its live region: `getByText` finds two. Query the overlay
  (`{ selector: ".fp-term-state p" }`) or match exactly.
- CUJ: `page.route_web_socket` plays the relay. `ws.on_message(list.append)` fails (Playwright
  wraps the handler; a builtin has no `_pw_impl_instance_`): pass a lambda.
- CUJ layout checks flag xterm's hidden glyph-measuring span (`.xterm-char-measure-element`,
  parked at `left: -9999em`): the terminal step drops only that entry.
- Pre-existing, not this PR's: the S3 step's string `wait_for_function` (line ~927) hits the CSP's
  eval ban when it has to poll (flaky, passes on a re-run); in the full screenshot matrix
  `_check_runs_surface_209` fails once the seeded run reads "quiet 1m".
