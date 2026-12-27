---
description: Unstable terminal tests (#375) and their causes. Sockets a test left open wrote audit records into a later one, the bridge misnamed a pane that ended while opening, and wait_for lost the cancel that ends a socket.
---
# Unstable terminal tests (#375)

- **Close what a test opens on its event loop.** pytest-asyncio 0.26 closes each test's loop without cancelling its tasks. A pending task is then ended by the garbage collector, at any later moment, and its `finally` block runs there. A terminal socket left open wrote `run_terminal_closed` (`signed_out`, the route's starting value) into whichever test was running. The `run_a` fixture now closes every `_Browser` a test opened.
- **To reproduce this kind of leak every time**, turn automatic collection off and call `gc.collect()` inside the test that fails.
- **A failed tmux command does not mean tmux failed.** `pf-term-bridge` sends `ready` before its seed commands run. If Claude's pane ends in between, they fail because the pane is gone. The bridge now asks for `#{pane_dead}` first, as it does on `%exit`, and says `pane_exited`.
- **Python 3.11's `asyncio.wait_for` can lose a cancel.** If the cancel arrives just as the awaited call finishes, `wait_for` returns the result and the task runs on. A terminal whose tab closed at that moment never ended: it kept its viewer slot until the app restarted, and Take control until the idle drop. Inside a task that something else cancels, use `async with asyncio.timeout(...)`. That covers only our own code: `psycopg_pool` waits for a free connection with `wait_for`. So whoever cancels a task must not send one cancel and wait for ever: wait with a limit, cancel again, and give up with a log line (`TerminalRelay._stop`). To test it, cancel at every step of the event loop around the end of the wait (`tests/test_run_terminal_cancel_375.py`).
- **A `tests/test_terminal*.py` file runs only in the `terminal` suite**, so the default run skips it without a word.
