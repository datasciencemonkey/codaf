---
description: Two unstable terminal tests (#375): sockets left open by a test write audit records into a later one, and the terminal bridge misnamed a pane that ended while it was opening.
---
# Two unstable terminal tests (#375)

- **Close what a test opens on its event loop.** pytest-asyncio 0.26 closes each test's loop without cancelling its tasks. A pending task is then ended by the garbage collector, at any later moment, and its `finally` block runs there. A terminal socket left open wrote `run_terminal_closed` (`signed_out`, the route's starting value) into whichever test was running. The `run_a` fixture now closes every `_Browser` a test opened.
- **To reproduce this kind of leak every time**, turn automatic collection off and call `gc.collect()` inside the test that fails.
- **A failed tmux command does not mean tmux failed.** `pf-term-bridge` sends `ready` before its seed commands run. If Claude's pane ends in between, they fail because the pane is gone. The bridge now asks for `#{pane_dead}` first, as it does on `%exit`, and says `pane_exited`.
