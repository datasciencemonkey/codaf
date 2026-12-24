# Open terminal PR1: the view-only relay (#348)

PR1 of the Open terminal design (`docs/superpowers/specs/2026-12-23-open-terminal-design.md`,
#347): the owner watches a run's worker pane in the browser, relayed in-process from Omnigent's
own attach. Take control (PR3), the panel (PR2) and the direct Sandbox path (PR4) build on it.

Code: `backend/codaf/api/run_terminal.py` (the route, target, audit, expiry),
`backend/codaf/terminal/run_relay.py` (the relay, caps, close codes), `OmniSessions.attach_terminal`
and `signed_in` in `backend/codaf/execution/omni.py`, the frames in `backend/codaf/api/views.py`,
`MOUNTED_WHEN` in `backend/codaf/api/registry.py`, the flags in `config.py`, `databricks.yml` and
`scripts/audit_marketplace_build.py`. Tests: `tests/test_run_terminal_348.py`; the boundary in
`tests/test_app_and_route_audit.py`. Live gates: `scripts/spikes/run_terminal_spike_348.py`.

## What it does
```
browser ⇄ WS /ws/runs/{run_id}/terminal ⇄ TerminalRelay (app process)
        ⇄ wss://<ws>/api/2.0/omnigent/v1/sessions/{sid}/resources/terminals/terminal_claude_main/attach?read_only=true
```
- **Credentials.** Browser to app: the OBO upgrade, through `TrustBoundaryMiddleware` unchanged
  (owner + JWKS + Origin; its refusals stay before accept, an HTTP 403). App to Omnigent: the
  dispatcher's `OmniSessions` on the owner's secure-code credential, only in a request header.
  Nothing enters the Sandbox; the relay never lists `/resources/terminals`, so it never holds the
  `direct_attach_url` loopback bearer.
- **Target.** Only the run's newest attempt as this install recorded it
  (`codaf.sandbox_attempts.omni_host_id`/`omni_session_id`, read with `messaging.load_target`):
  the browser sends the run id, nothing else. A session id another run also has, or a chat bound
  to another attempt, is refused (`no_terminal`), as Message the worker does.
- **View-only, twice.** `read_only=true` (Omnigent drops input in its server and runner), and the
  relay sends Omnigent nothing at all: no input, no resize, no `tmux-replies` answer. So the
  viewer never resizes the pane either.
- **Frames.** Binary = pane bytes, at most 64 KiB each (Omnigent's messages are split). JSON text =
  `terminal_open` (mode, source, `closes_at`, `shared_sandbox`), `terminal_ping` (every 25 s) and
  `terminal_closed` (`kind`, `code`, `reason`), in `shared/events.schema.json` as `{event, data}`
  like the SSE frames (appended to the union: additive). Omnigent's own text frames
  (`tmux-replies`, `clipboard-write`) are dropped.
- **Bounds.** A browser frame over 64 KiB closes 1009. At most 1 MiB waits for a slow browser
  (the `terminal_open` frame too: it goes through the same queue); past that the relay stops
  reading Omnigent for up to 10 s, then closes `lagging` (4408: a reconnect repaints), and the
  close code goes out even when the `terminal_closed` frame before it cannot. 3 viewers per run,
  8 relays per app (`TerminalSlots`, one instance). Upstream: 16 MiB per message, 4 messages
  queued.
- **No redirects.** websockets follows up to 10 redirects, keeping `Authorization` on the same
  host, so a `Location` could drop `read_only=true`. The attach subclasses `connect` with a
  `process_redirect` that refuses (a 3xx is `InvalidStatus`, then `error`).
- **Lifetime.** Closes at the browser token's `exp` (4401; the token the middleware verified,
  read with `bearer_source.jwt_expiry`, capped at an hour). Every 15 s it reads the run, its
  newest attempt and the sign-in again (bounded, so a slow read never delays the `exp` close):
  run closed or attempt ended → `gone` (4410), a new attempt → `starting` (4425), signed out →
  `signed_out` (4403). App shutdown: uvicorn sends 1012.
- **Refusals after accept.** Each is a `terminal_closed` frame, then the close frame with the same
  code and reason (<= 123 bytes). Codes: 1000 closed, 1009 too_big, 1011 error, 4401 expired,
  4403 signed_out, 4404 not_found, 4408 lagging, 4409 no_terminal, 4410 gone, 4411 exited,
  4425 starting, 4429 busy, 4502 unreachable.
- **When Omnigent ends the attach.** 4404 ("terminal session ended") = Claude exited → `exited`.
  The closes that say nothing (1000 when the runner dies, 1001, 1006, 1011, 1012, 1013, 4405,
  4500), and an attach answered 404, read the worker's state (bounded to 10 s, else
  `unreachable`): the Sandbox gone or stopped → `gone`; the runner offline → `starting`; the
  runner online with no `terminal_claude_main` item → `exited`. Any other close or answer is
  `error`, never `starting`, so a change in Omnigent's undocumented route cannot make the browser
  retry forever.
- **Audit.** `emit_security_audit` `run_terminal_opened` (run, attempt, session, mode, source) /
  `run_terminal_closed` (kind, code, seconds, bytes) / `run_terminal_refused` (kind, code). Never
  a token, never what is on the screen. **Watching writes no run event:** `codaf.events` rows
  feed the Floor's "last event" and event count, so a watch would make a stalled run look active
  (and every reconnect would add rows). Take control's grants (PR3) are run activity and will be.
- **websockets logs every handshake header at DEBUG**, the `Authorization` one included. The
  attach passes a logger that never emits DEBUG (`omni._NoDebug`); a test runs the whole open with
  logging at DEBUG and finds no token.

## Two paths behind one seam (with #351)
- The route builds `TerminalBackend`s (`codaf.terminal.backends`) in order:
  - `OmniAttachBackend` (`run_relay.py`), while `OmniSessions.signed_in()`;
  - then #351's `SandboxBridgeBackend`, on this socket's own OBO token (`OboTokenCredential`,
    until the deadline), when the upgrade carries one.
  
  If Omni's open is refused as `signed_out` or `unreachable` (Omnigent refusing the token, or
  down), the route falls through to the bridge. Any other refusal ends the open. Both open
  `view`; Take control is PR3.
- The `terminal_open` frame's `source` says which path served: `omni_attach` or `sandbox_bridge`
  (label the second "pane resolved inside the Sandbox").
- `TerminalTarget.holds_other_runs` comes from `reusable.active_run_ids(conn, sandbox_id) - {run_id}`
  (the app's records). It is read at open and at every 15 s re-check; a change is a
  `terminal_state` frame (`mode`, `source`, `shared_sandbox`).
- On the bridge path the re-check does not need the secure-code sign-in. A bridge stream that
  ends without saying why reads only the Sandbox (`gone` when it is stopped or deleted, else
  `starting`); the reconnect's own open says the rest.
- **`RunView.terminal`** (`RunTerminalView`, null while the flag is off) is the button's state,
  composed like the route:

  | Field | Value |
  |---|---|
  | `can_open` / `blocked_reason` | `refusal(target)` |
  | `path` | `omni` when signed in, else `direct` |
  | `can_take_control` | false until PR3 |
  | `shared_sandbox` | `holds_other_runs` |
  | `sandbox_id` | the newest attempt's, null once it ended or was deleted (#359) |

  It costs one sign-in read per Floor page. `sandbox_id` is what `databricks sandbox ssh` takes;
  the `pf-run-*` name is not (#139 made them differ). It stays set while the terminal can't open
  (a headless worker still takes SSH). The legacy `/api/runs` `ssh_command` now uses
  `runs.sandbox_id` too, and is deprecated: nothing reads it, so it is kept, not removed.
- **Live (9cefok, `--fallback-check`):** signed in, the route served Omni's attach (1,235 B).
  Signed out of secure code, it served the real bridge in the Sandbox (1,524 B). The pane stayed
  80×24. The U2M token stood in for the browser's OBO token, because the SDK exec needs a real
  one.

## Flags
- `CODAF_ENABLE_RUN_TERMINAL`: `databricks.yml` variable `enable_run_terminal`, default `"false"`,
  `"true"` on the dev (labs) target, `"false"` on the marketplace target, wired once. The route is
  **unmounted** while it is off (`MOUNTED_WHEN = "enable_run_terminal"`; the registry skips the
  module). `load_settings` refuses it on with `CODAF_BUILD_VARIANT=marketplace`, so **the dev
  target now sets `build_variant: dev`** (it used the marketplace default before; with the
  terminal env wired explicitly to `"false"`, the variant changes nothing else at boot).
- `CODAF_ENABLE_LOCAL_TERMINAL`: reserved for the parked app-container terminal (PR5), `"false"`
  on every target (`OFF_ON_EVERY_TARGET`), and refused at boot when on, on any variant. The old
  `CODAF_ENABLE_TERMINAL` is unchanged until PR5 replaces it.
- The audit also refuses either name in the root `app.yaml`, even as `"false"` (a Marketplace
  listing boots from it).
- No new OBO scope, no new dependency (`websockets` 17.4 is already locked, through uvicorn and
  openai-agents), no banned string.

## Live gates (9cefok, 2026-12-24)
Not the deployed labs app: the Director deploys, so the backend ran **locally** (the real app
under uvicorn on 127.0.0.1, dev build with the flag on, a real embedded Postgres holding the spike
run and its attempt) against a real `pf-spike-term-*` Sandbox (persistence off, deleted in
`finally`) with an Omni worker stood up by `open_chat_spike.Spike`'s production chain. The owner's
side used the profile's U2M token as the stored secure-code token (same shape); the browser's OBO
token was a JWT-shaped stand-in (dev mode verifies no JWKS), so gate 6's `exp` is the route's own
clock, not the Apps proxy's. Versions: omnigent `0.26.0.dev0+db.20261216.51550273` (server
`0.27.0.dev0`), Claude Code 2.1.348, tmux 3.4, databricks-sdk 0.178.0. Three runs: a bare gate-1
probe before the relay was built (`--gate1`), the full run, and `--render-check` (gate 2's render
and a clean 5c). Reports: `.factory/run-terminal-348*/report.json` (git-ignored, no tokens).

| # | Gate | Result | Evidence |
|---|---|---|---|
| 1 | The stored secure-code token attaches read-only | **PASS** | Bare probe: open 0.11 s, first bytes 0.17 s, 1,377 B, then Omnigent's `tmux-replies` text frame. Through the relay: `terminal_open` 0.29 s, seed 0.36 s. Omnigent's tmux client is `attached,focused,control-mode,ignore-size` |
| 2 | With no resize frame the pane stays 80×24 and the seed renders | **PASS** | 80×24 before, during, after the attach and after typed input and a resize frame. The relayed seed (1,235 B), drawn by a terminal emulator (pyte) at 80×24, matched the pane's own `capture-pane` screen on 23 of 24 lines (6 of its 7 non-blank lines; the odd one was not inspected, since pane text is never printed) |
| 3 | `list-clients` is empty 10 s after the relay closes | **PASS** | one control-mode client while attached, `[]` 10.9 s after |
| 4 | Whether an idle attach keeps the Sandbox awake | **Measured: it does not** | Idle timeout 180 s, no exec, the relay attached and idle: RUNNING at every 30 s sample to 152 s, then the box began to stop and the relay closed `gone` (4410) at 182 s. Unlike an SSH or PTY exec session (R1), Omnigent's attach is not Sandbox activity |
| 5 | Relaunch, Claude exit and delete map to the states | **PASS** | Runner ended (`END_RUNNER_PY`): Omnigent closed, the relay read the session (runner offline) and closed `starting` (4425) 6.8 s later; a message relaunched it and the first reconnect re-seeded (2,957 B). Two Ctrl-C: Omnigent closed 4404, the relay closed `exited` (4411) 4.1 s later; a message brought Claude back and the reconnect worked. Sandbox deleted while attached (RUNNING before): `gone` (4410) 4.5 s after the delete |
| 6 | The socket closes at OBO `exp` and on sign-out | **PASS** | `exp` 20 s ahead: closed 4401 `expired` at 20.0 s. Secure-code signed out mid-stream: closed 4403 `signed_out` 13.0 s later (the 15 s re-check) |
| 7 | Foreign Origin refused; view input never reaches the pane | **PASS** | Foreign and missing `Origin`: HTTP 403 at the upgrade (the middleware, before accept). Text, binary and a resize frame sent over an open relay: the marker never reached the pane (`capture-pane -S -200`), size still 80×24 |
| + | App restart | **PASS** | uvicorn shut down with a relay open: the browser got 1012 |

Re-run on the final code (after the review fixes: no redirects, a bounded diagnosis, the open
frame through the queue): the same verdicts, 11 of 11 (`exp` close at 19.1 s, sign-out 13.0 s,
relaunch `starting` 6.7 s, Claude exit `exited` 3.7 s, idle attach stopped with the box at 182 s).
Both full runs reached 5c after gate 4's idle stop had begun, so 5c's evidence is the separate
`--render-check` run, whose Sandbox read RUNNING before the delete.

**Not covered here:** the Apps proxy itself (the deployed labs app): a real OBO token's `exp`
through the proxy, the proxy's idle timeout, and the shared Sandbox notice (no second run).

## Pitfalls
- Close before `accept()` reaches the browser as an HTTP 403 (1006): app refusals must accept
  first (R3, live). The middleware's own denials stay before accept by design.
- `websockets.connect` defaults to `max_size=1 MiB`; Omnigent's first message is the pane seed
  (`capture-pane`, history on the primary screen), so the attach allows 16 MiB and the relay splits.
- Closing a websockets client waits `close_timeout` for the peer's close frame. A relay that
  stopped reading (lagging) may never see it, so the attach uses 2 s, and the route tells the
  browser before it closes Omnigent's side.
- Starlette 1.10 turns a browser that left mid-send into `WebSocketDisconnect` (neither
  `OSError` nor `RuntimeError`): catch it, or a normal close is audited as `error`.
- Testing a WebSocket route against real Postgres: Starlette's `TestClient` runs the app in
  another loop, so the tests drive the ASGI app in the test's own loop (`_Browser`) and play
  Omnigent with a real local `websockets` server (quiet logger: its handshake logs hold the token).
- Isaac exports `DATABRICKS_WORKSPACE_ID` for another workspace: run the spike under
  `env -u DATABRICKS_WORKSPACE_ID` (AGENTS.md §6).
