# Open terminal PR4: the direct path, `pf-term-bridge` (#351)

Owner decision 1 (2026-12-23, `docs/superpowers/specs/2026-12-23-open-terminal-design.md`): when Omnigent is down or the owner is signed out of secure code, the run terminal runs directly on the Sandbox. It offers view everywhere and Take control only in a Sandbox that holds just that run.

## What is built
- **The bridge** is `backend/codaf/execution/worker_bootstrap/bin/pf_term_bridge.py`, installed root-owned 0755 at `/opt/partyfact/bin/pf-term-bridge`.
  - It is in `render_fixed_files`, so it is in the install manifest, the preparer's verify step and the claude launcher's `intact()`.
  - It uses the standard library only and runs as `sandbox-agent`. Its protocol is in its docstring.
- **The app side** is `codaf.terminal.sandbox_bridge.SandboxBridgeBackend`. It is built per socket, on `OboTokenCredential`, which holds the socket's OBO token until its `exp`.
  - It opens the bridge with `SdkSandboxClient.open_pty`: SDK `execute_command(pty=PtySize(80, 24), text=False)`, with no `envs`.
  - The argv is `/bin/sh -c LAUNCH_SH pf-term-bridge <sha256> <path> <mode> <run_id> <session_id>`.
  - `LAUNCH_SH` refuses unless the bridge is a root-owned regular file nobody else can write, with PartyFact's sha256 (`outdated`). Only then does it `exec /usr/bin/python3 -I`.
- **The seam** is `codaf.terminal.backends`: `TerminalBackend.open(TerminalTarget, mode) -> TerminalUpstream`.
  - The upstream is exactly what #348's `TerminalRelay` reads from Omnigent's `ClientConnection`: `async for` gives `bytes`, then `close_code`, then `await close()`.
  - `close_code` is `4404` when the pane ended (Omnigent's own code for "Claude exited", which the relay maps to `exited`), `1000` when the stream was closed, and `None` when it was cut (the relay then diagnoses).
  - `send_input` is the Take control path (PR3).
  - Refusals raise `TerminalRefusedError(kind, reason)` with the relay's close kinds, plus the new `view_only`.
  - `TerminalTarget.holds_other_runs` comes from the app's records: `bool(await reusable.active_run_ids(conn, sandbox_id) - {run_id})`. When it is set, control is refused before any exec.

## How the bridge works, and why
- **Pane lookup on every start.** A pane counts as the run's when all three hold:
  - its server's `@omnigent-conversation-link` names the session id;
  - the pane's process works under `~/.partyfact/<run_id>/`;
  - it, or a child, carries `PF_RUN_ID=<run_id>`.

  Exactly one pane may match. Otherwise the bridge refuses with `no_pane` (mapped to `exited`) or `ambiguous` (a decoy).
- **Control asks more.** The bridge requires one live tmux server in the Sandbox (`/tmp/omnigent-terminal-*/tmux.sock` and `/tmp/tmux-<uid>/*`), with one pane, and no process of another run. Another run's process is one working in that run's dir, or one carrying that run's `PF_RUN_ID` when the run has a dir.
  - Every process here is the agent's uid, so this check is defence in depth. The app-side `holds_other_runs` is the anchor the agent cannot forge.
- **A sizeless tmux control client never resizes the pane.** The bridge runs `tmux -u -S <sock> -C attach-session -t $N -f ignore-size,pause-after=5` on pipes, so the client has no terminal and never sends `refresh-client -C`.
  - tmux 3.4 does not count a control client with no size, even though `list-clients` reports it as `80x` (live) and tmux gives it 80x24 by default.
  - Pitfall: Omnigent's pane is 80x24 too, so a test on an 80x24 pane cannot tell a counted client from an ignored one.
  - The tests use a 100x30 pane, and the live gate first sizes the pane with a sized control client (`refresh-client -C 100x30`; the size sticks after that client leaves).
  - Mutation check: a bridge that sends `refresh-client -C 200x60` fails the view test.
- **Seed.** `display-message -p '<mark> #{pane_width} …'`, then `capture-pane -p -e -N`, both through the same control client.
  - Pane output before the capture's `%end` is dropped, and output after it is forwarded, so nothing is doubled.
  - The block order on the client is the order of events. The attach's own answer is an empty `%begin`/`%end` block.
- **Input.** In view mode nothing is typed. In control mode each `in <hex>` line becomes `send-keys -t %N -H <pairs>` on the control client's stdin.
  - Pane and session ids are validated (`%\d+`, `$\d+`), and the hex is `[0-9a-f]{2}` pairs.
  - `send-keys` with no `-K` skips every key table, so C-b c and C-b : type literally. Tested locally with tmux's default prefix still bound, and live.
- **The protocol is ASCII lines, and the PTY is set raw.** An `out <base64>` line carries at most 48 KiB, and `evt <json>` lines carry status. Any echo before `setraw`, and `\r\n` endings, are ignored by the app.
- **Lifetime.** The bridge exits:
  - on stdin EOF or EIO;
  - on `bye`;
  - on SIGHUP or SIGTERM;
  - on `%exit` (the pane's server went);
  - 15 s after the last line from the app.

  The app pings every 5 s. Its tmux client reads stdin from the bridge and has `PR_SET_PDEATHSIG`, so it never outlives the bridge.
  - A PTY command has no end-of-file in the SDK (`CommandStdin.close()` raises for a PTY), and `CommandProcess.close()` leaves the command running (R1). So the dead-man timer is what ends the bridge after a crash, a redeploy or a cut stream.

## Live gates (9cefok, 2026-12-24, `scripts/spikes/term_bridge_spike_351.py`)
The rig was one `pf-spike-term-*` Sandbox (persistence off, deleted in `finally`) with the #311 production chain and two Omni workers A and B sharing it (#315). The app side ran on a token exchanged down to the **`sandbox` scope alone**. Versions: tmux 3.4, Omnigent 0.26.0.dev0, claude 2.1.348, SDK 0.178. Every gate passed in all three runs (Sandboxes `pf-spike-term-8808290d37-*`, `-96322df6cd-*` and `-f11b9c89e4-*`, all deleted). The second run added the pre-sized pane to gate 3. The third ran the bridge with the review fixes and held control open past its 5 s re-check.

| Gate | Result |
|---|---|
| Installed root-owned 0755 with PartyFact's sha256 | `root:root:755`, sha matches |
| Control refused in the shared Sandbox | the bridge refused (`shared_sandbox` → `view_only`, 0.5–0.9 s); the app refused before exec |
| View in the shared Sandbox: seed, and no resize from a 200x60 exec PTY | pane sized to 100x30 by a sized client first, then 100x30 during and after; `ready` 100x30; opened in 0.35–0.55 s; client flags `attached,focused,control-mode,ignore-size,pause-after=5,UTF-8` |
| No orphan 10 s after a clean close (`bye`) | `list-clients` empty, no bridge process |
| Dead man: stream dropped with no `bye` and no pings (SDK `close()` only) | bridge and client gone 13.2 s, 14.4 s and 14.3 s after the drop (15 s after its last line) |
| Control with A alone (B ended by `stop_run` plus `run_end_argv`) | `PF351-TYPED` reached Claude's prompt; C-b c and C-b : opened no window (1 → 1); Ctrl-U cleared it; size unchanged; still open 7 s later, past the re-check |

- **Not verified:** a real Apps OBO token (the exchanged token's `client_id` is `databricks-cli`; R1 has the same gap), and the stream's behaviour at the token's `exp` (R1: the gRPC stream is reset 0.57 s after `exp`; the relay closes at `exp` with 4401 first).
- **Not built here:** the WebSocket route switching to this backend when Omnigent is unreachable or the owner is signed out. That is the relay's join (#348 and PR3). The audit of control grants, the ticket and the lease are PR3.

## Review fixes (un-anchored review, no blockers)
- **Control is re-checked, not only checked at open.** A reusable Sandbox can take another run at any time. A control bridge runs `alone()` again every 5 s and ends with `shared_sandbox` or `other_terminal`. `TerminalTarget.holds_other_runs` is a point-in-time read, so the relay must re-read it on its 15 s re-check and drop control (PR3).
- **Control's refusal has its own words.** Another run's process gives `shared_sandbox`. Another tmux server or pane, such as an agent's dev server in tmux, gives `other_terminal`. Both map to `view_only`, with words that say which.
- **`%exit` is not always "Claude exited".** On `%exit`, or at the client's EOF, the bridge asks tmux for `#{pane_dead}`. A dead pane or a gone server means `pane_exited` (close 4404). A live pane means `detached`, a cut that the relay diagnoses. Omnigent's `pane-died` hook sends `%exit detached` when Claude exits, so the reason text alone cannot tell the two apart.
- **Falling behind keeps the line in flight.** `Out.drop_backlog()` keeps the first queued line, which may already be half written to the app, and drops the rest before repainting. `clear()` cut that line in half and garbled the repaint. A unit test fills a pipe to prove it.
- **Both directions are buffered.** Commands to tmux go through an `Out` on its stdin; the bridge ends with `tmux_stuck` only past 1 MiB. On the app side, SDK `stdin.write` (a queue of 16 with no timeout) runs on the stream's own daemon writer thread, behind a 64-line queue. A stalled stream refuses input (`unreachable`) and `close()` never hangs (tested).

## Pitfalls
- tmux sockets have a ~104-byte path limit, so tests put their box under a short `/tmp/pf351-*` dir, not pytest's `tmp_path`.
- Closing a PTY master fd while another thread is blocked in `read()` on it does not hang up the slave. The read holds the file open. Stop the reader first (the tests' `hang_up()`).
- A `pgrep -f <path>` run through `bash -c` matches its own shell. Use a `[p]f-term-bridge` pattern.
- Ending one run in a shared Sandbox needs `reusable.run_end_argv` (PF_RUN_ID, host id, cwd) as well as the host's process group. tmux daemonizes out of the host's group.
- CI installs tmux for the fast suite (`ci.yml`). On CI the tmux tests fail, not skip, when tmux is missing.
- A new bridge changes the install manifest, so reusable Sandboxes hardened before it read as drifted and are retired (design §Verdict 3).
