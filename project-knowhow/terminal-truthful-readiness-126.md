---
description: One truthful Browser Terminal readiness signal (#126) and the disabled terminal + friendly setup errors (#128) - phase rules, the shared readiness vocabulary, the PTY killpg self-SIGTERM bug, and the CUJ recipe
---

# Browser Terminal: truthful readiness (#126) and disabled/friendly errors (#128)

## Phase rules (`UgTerminalProvisioner.status()`)
Evaluated in order, and the first match wins:
1. `provisioning`: an install is running.
2. `error`: `_last_error` is set.
3. `ready`: the tools are installed and configured, **and the seam serves a bearer right now**.
   If the seam serves none, the phase is `awaiting_session`.
4. `awaiting_bearer`: configure is deferred, then `idle`.

(#160 removed the `paused_auth` phase and `auth.paused`: only a Night Owl knob mode could report
them, and the terminal is OBO only now.)

- The seam (`TerminalBearerSource`) is called once per status read, and it drives `phase`,
  `bearer_ready`, `auth.ready` and `auth.origin`. Before this fix `phase` ignored the bearer, so
  green "Ready" sat beside "Waiting for your session".
- `disabled`: with `enable_terminal=false`, `GET /api/terminal/ug/status` returns the static
  `disabled_terminal_status()`. It never builds a provisioner and never probes binaries. Guarded
  routes still 503, now with an admin sentence. Keep that detail under 123 bytes, because the WS
  close reason reuses it.

## One vocabulary, two renderers
`frontend/src/terminal/readiness.ts` (no DOM, no xterm) owns `UgPhase`, `derivePhase`,
`readinessLabel` and `statusPollMs`. The pill and the topology's Unity Gateway node both use
`readinessLabel`, so they can't drift. `buildTopology({terminalPhase})` handles three cases:
- `undefined` keeps the legacy session-only reading (demo/tests).
- `null` reads "Checking terminal".
- A phase drives the node, and the node is linked only when `ready`.

Poll intervals:

| Phase | Interval |
| --- | --- |
| `provisioning` | 3 s |
| `awaiting_bearer` / `awaiting_session` | 15 s |
| `ready` | 60 s |
| `idle` / `error` / `disabled` | none |

## Friendly setup errors (`codaf.terminal.setup_errors`)
- Install steps raise `SetupStepError.from_failure(what, exc, detail=stderr, npm_missing=...)`.
  The reason comes from the exception chain plus raw stderr, checked in this order:
  1. `FileNotFoundError.filename` (a missing `uv`).
  2. `ssl.SSLError` or a TLS marker: `tls`.
  3. "checksum mismatch": `checksum`.
  4. An `httpx.TransportError`, gaierror or ECONN*, or a network marker (uv's "dns error", npm's
     ENOTFOUND, ...): `network`.
  5. An npm absent from PATH with a failed fallback: `npm`.
- Only a failed **launch** (`launching=True`, from the runner's `OSError`) maps to "X isn't
  installed". A FileNotFoundError deeper in an installer (temp files, archives) is not a missing
  tool.
- CoDAF-authored `ToolInstallError` sentences (for example an unsupported CPU) are shown as they
  are.
- Two agents failing for the same reason read as one sentence (`combine`). Different causes name
  both agents and point to the logs.
- `ensure_ready` logs `%r` of the raw exception and stores only `friendly_setup_error(exc)`.
- Every step/reason line must fit **whole** in 160 chars. A test covers every pair, because the
  first TLS line was cut to "then Retr".
- The SPA's `friendlyError` also hides `[Errno N]` and traceback text from older servers.

## The flaky "SIGTERM of pytest" was a real PTY bug
`_terminate_and_reap` did `killpg(getpgid(child))`. Right after `pty.fork()` and before the
child's `setsid()`, `getpgid(child)` is still **the server's** group, so a fast close SIGTERMed
CoDAF itself. Under pytest the run died with rc 143 or 144 and left orphan pgserver postmasters.
The fix signals the group only when `pgid == pid and pgid != os.getpgrp()`. After a SIGTERMed run,
look for leftover `pgserver/pginstall/bin/postgres` processes from your worktree and stop them by
PID.

Also, never `pgrep -f <worktree path>` inside a command whose own text contains that path. It
matches, and kills, your own shell.

## CUJ and live-server recipe
- `tests/test_e2e_terminal_truthful_readiness_cuj.py` swaps in each scenario on the server loop.
  The scenarios are ready, waiting, no agents set up, disabled (via
  `dataclasses.replace(settings, enable_terminal=False)` on `app.state.settings`) and the five
  errors.
- It writes `126-<state>-<view>-<theme>.png` plus `126-topology-*` screenshots.
- It is `chrome` + `terminal`, so it runs with `-m terminal` (see `remove-night-owl-160.md`).
- The mid-token check walks `Range.getClientRects()` over `.codaf-ug-scope` and single-word pills
  and buttons.
- The cause of the "ai-gateway" wrap was `overflow-wrap: anywhere` on `.codaf-ug-auth-text`. The
  fix uses `break-word`, plus one nowrap span per scope.
- Run pytest with a scrubbed env: `env -i HOME=<tmp> PATH=/usr/bin:/bin .venv/bin/python -m
  pytest`. pgserver and Chrome both work there.
- To launch a real dev server, copy the critic's `launch.py` (pgserver, temp HOME,
  `PATH=/usr/bin:/bin`).
  - With no `uv` on PATH, Set up shows the friendly uv line.
  - With `terminal_off`, the bar shows the single disabled line.
- Background `&` children ignore SIGINT in a non-interactive shell. Stop the `codaf.server` child
  with SIGTERM, and the launcher's `finally` then cleans up Postgres.

## Live checks (not provable on an Arca)
- On 9cefok, a lapsed OBO session should flip the pill to "Waiting for your session" within 60 s.
  The status GET itself records the forwarded token, so it usually stays Ready while the page is
  open.
- On a Marketplace install (`enable_terminal=false`), the bar should show only the disabled line,
  and the palette should have no "Open New Terminal Tab".
