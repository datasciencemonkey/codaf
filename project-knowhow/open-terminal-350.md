# Open terminal PR3: Take control, backend (#350)

PR3 of the Open terminal design (`docs/superpowers/specs/2026-12-23-open-terminal-design.md`, owner
decisions at its end). A socket that is already watching a run's pane (#348) becomes the run's
one writer. The frontend half (banner, explainer, confirm dialog) follows in an `fe-` PR.

Code: `backend/codaf/terminal/control.py` (`ControlBoard`, `InputGate`, `ControlSession`), the
swap and the control hooks in `run_relay.TerminalRelay`, `OmniSessions.attach_terminal(writable=)`,
the wiring in `api/run_terminal.py`, the ticket route `api/run_terminal_control.py`, the frame
`TerminalControlView` and `RunTerminalView.control_blocked_reason` in `api/views.py`. Tests:
`tests/test_take_control_350.py`. Live gates: `scripts/spikes/take_control_spike_350.py`.

## The protocol (what the frontend needs)
1. Open `WS /ws/runs/{run_id}/terminal` as before. Right after `terminal_open` comes a
   `terminal_control` frame (`TerminalControlView`): `socket_id`, `mode` (`view`), whether a
   ticket would be granted (`can_take_control`, `blocked_reason`), `writer` (`this`/`other`/null)
   and `shared_sandbox` (the notice). The newest `terminal_control` frame is the socket's state.
2. Take control: `POST /api/runs/{run_id}/terminal/control` with `{"socket_id": ...}` (the CSRF
   header, as every POST). 200 `{ticket, expires_at}` (30 s, `Cache-Control: no-store`); 409
   with the reason in `detail` (another tab has control; direct path in a shared Sandbox; this
   tab has it); 404 for a socket that is not open on that run (or the flag off).
3. Send `{"type": "take_control", "ticket": ...}` as a **text frame on that socket**. The answer
   is `terminal_control` with `reason: granted` (or `refused` and a `message`). A fresh seed of
   the pane follows the frame: reset xterm on every mode change.
4. In control, input is **binary frames, one per xterm `onData`**. Text frames are JSON control
   only: `{"type": "hand_back"}`, `{"type": "confirm"|"cancel", "action": "interrupt"}`,
   `{"type": "discard_held"}`. Resize is never forwarded: render the pane at its size.
5. Reasons to show (`message` holds the words): `unguarded_command` (a `!` line: "Commands you
   type here aren't checked by guardrails."), `confirm_interrupt` (`pending_confirm:
   "interrupt"`: ask, then send confirm or cancel), `held` / `held_sent` / `held_dropped`
   (`held_bytes`, `held_preview`), `turn`, `idle`, `shared_sandbox`, `taken_elsewhere`,
   `released_elsewhere`, `handed_back`, `not_sent`.
6. `RunView.terminal.can_take_control` / `control_blocked_reason` is the button's state.

## Decisions and why
- **The ticket upgrades a socket in place, bound to that socket.** The POST names the socket
  (`socket_id` from its first `terminal_control`), so a ticket cannot be spent on any other
  socket, run or owner; a view socket sends nothing else, so the ticket is the first frame the
  browser sends on it. Tickets are `secrets.token_urlsafe(32)`, kept only as their sha256 in
  process memory (16 at most), popped on any redeem attempt (a wrong socket burns it), and never
  in a URL or a log. Upgrading in place keeps the view's slot, and needs no second socket.
- **The ticket route is not behind `MOUNTED_WHEN`.** The contract export runs with the flag off,
  so a flag-mounted route would be missing from `shared/openapi.json` and the frontend could not
  type it. `run_terminal_control.py` is always mounted, answers 404 while the flag is off, and
  can only name sockets the (unmounted) WS route opened, so it is inert there.
- **One writer, refused, not demoted.** The design's "new writer demotes old" was overridden by
  the brief ("a second writer is refused"). The lease drops after `control_idle_seconds` (300)
  without owner input, on hand back and when the socket closes. Other sockets of the run see
  `writer: other`.
- **The swap.** `TerminalRelay.swap(upstream, frame)` queues the state frame, then reads the new
  pane at once; the old reader stops forwarding at the swap and dies when its upstream is closed
  (in the background, so a slow close never delays the new seed). Omni: the writable attach for
  the app-recorded session; the read-only one is let go. Direct: a new bridge exec in `control`.
- **Held sends.** Omnigent types every delivery into the same composer after clearing it
  (C-u), and queues a message posted mid-turn until the turn ends, so a draft typed mid-turn
  is exactly what its delivery wipes. While Omnigent reads the session busy (polled every 2 s
  in control, Omni path only), the owner's input is held in the app (64 KiB cap) and sent once
  two readings in a row are not busy, by its own task tied to the grant (a hand back stops it
  between parts; what is typed meanwhile waits behind it). A lone Esc goes through (the
  interrupt); `blocked_on` (a question or permission) counts as `asking`, not busy, so the
  owner can answer it. The direct path has no turn reading (`turn: unknown`), so input goes
  straight through there.
- **One reading of the Sandbox.** The grant reads `holds_other_runs` fresh, and that reading is
  the route's too: the 15 s re-check hands every reading to the session, so a run that joins
  after a grant always drops direct control (the un-anchored review's blocker: two copies had
  drifted).
- **Bounds.** Control frames go through the relay's queue; past `QUEUE_MAX` the socket closes
  (`lagging`), so a browser that sends but never reads cannot grow it. 20 refused tickets end
  the socket; 5 are recorded on the run.
- **Ctrl-C guard.** A `\x03` waits for a confirm frame (10 s); bytes after it in that frame are
  dropped. Inside a bracketed paste it is text and the paste goes whole (only inside: a `^C`
  after the paste's end in the same frame is still guarded).
- **Terminal answers are dropped.** In control, xterm answers the pane's queries (CPR, DA, mode
  and colour reports) as input; tmux has already answered them, so they would land in Claude's
  composer. `InputGate` drops frames that are only such answers.
- **Audit.** `codaf.events` rows `terminal_control_granted` / `_released` / `_refused` (source
  `human`, a plain `text` for the Floor's activity line; at most 5 refusals per socket), and
  `run_terminal_control_*` security audit records. Released rows carry counts (frames, bytes,
  `!` lines, interrupts, held sends) and seconds, never content. A grant that cannot be
  recorded is not given.

## Live gates (9cefok, 2026-12-24, `scripts/spikes/take_control_spike_350.py`)
The rig is #348's: one `pf-spike-term-*` Sandbox (persistence off, deleted in `finally`) with
one Omni worker from the #311 production chain, and the backend **locally** (the real app under
uvicorn on 127.0.0.1, dev build with the flag on, a real embedded Postgres holding the run and
its attempt). The profile's U2M token stands in for the stored secure-code token and, on the
direct path, for the browser's OBO token. Versions: omnigent `0.26.0.dev0+db.20261216` (server
`0.27.0.dev0`), Claude Code 2.1.348, tmux 3.4, databricks-sdk 0.178.0. Three runs; the third is
on the final code (after the review fixes). Reports: `.factory/take-control-350*/report.json`.

| # | Gate | Result | Evidence (run 3) |
|---|---|---|---|
| 1 | Control types into Claude's pane only | **PASS** | Granted 0.1 s after the ticket frame; `PF350-TYPED` reached the run's own pane (found by its session link); C-b c and C-b : opened nothing (1 window, 1 pane); 80x24 throughout; Omnigent's writable client is `attached,focused,control-mode` (no `ignore-size`, but no size either); Ctrl-U cleared it |
| 2 | A second writer is refused | **PASS** | The second socket's first frame: `writer: other`, `can_take_control: false`; its ticket POST: 409 with the reason |
| 3 | Hand back returns to view | **PASS** | `handed_back`; Omnigent's client was read-only again (`ignore-size`) 2.3 s later; `PF350-AFTER` sent afterwards never reached the pane |
| 4 | A held send is delivered after the turn ends | **PASS** | A message posted to the session made it busy (1.2 s); 156 bytes typed in control were held (`held`), not in the pane; `held_sent` once idle twice; the session went running 1.2 s later and idle at 5.6 s; `held350.txt` = `held` |
| 5 | Direct-path control is refused once a second run is present | **PASS** | Signed out: `sandbox_bridge`; control granted alone (0.3 s, a new bridge exec in `control`); `PF350-DIRECT` reached the pane; a second active run recorded in the Sandbox: back to view (`shared_sandbox`) 12.5 s later (the 15 s re-check); its ticket POST then 409 |

- **Run 1 failed gate 4, and it changed the code.** The held text and its Enter went in one
  burst: `held_sent` came, but no turn ever started and no file was written. Claude Code takes
  a burst of keys as a paste, where Enter is a newline; Omnigent sends its own Enter apart, after
  the draft shows. Held input now goes part by part, each Enter 0.5 s after its text (run 2 and
  run 3 pass). Typed input is one frame per key, so it never hits this.
- **Not covered here:** the Apps proxy (the deployed labs app) and a real OBO token's `exp`;
  the frontend (the fe- half); a shared Sandbox with a real second Omni worker on the Omni path
  (the notice is a flag; the app's records are what decide, and gate 5 used them).

## Pitfalls
- A test helper that waits on "the browser was sent something" never wakes for what only the
  fake Omnigent or bridge receives: poll those (`_eventually`).
- The direct bridge ends a control stream by itself (`BridgeStream.ended` `shared_sandbox` /
  `other_terminal`) within 5 s of another run or terminal appearing; the relay hands that to
  the control session (`upstream_ended`), which goes back to view instead of closing.
