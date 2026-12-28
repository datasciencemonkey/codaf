---
description: Why the app asked its database 200 times a minute after one chat message (#454), how the agent runtime is kept quiet without patching it, and how to count statements over idle minutes
---

# Silent after a chat turn (#454)

- **"Idle" means silent after every feature was used once.** The agent runtime starts with the first message, so an app without chat was silent and one with a single message never was again.
- **The cause:** two loops of `databricks-agentbricks` 0.14.0 look for queued and for stale turns every 3 seconds (`runtime/durability/execution.py` and `recovery.py`). `Runtime.from_store` takes `scan_seconds`, but `DurableAgentServer` does not pass it on, and a slower scan would still wake the database.
- **The fix uses the package's own seam, `runtime_store=`.** `QuietRuntimeStore` (`agentbricks/store.py`) lets both looks wait, without a statement, while every turn in the database is finished. It asks for "not `COMPLETED` or `FAILED`", so that a status an update adds keeps the looks going. The start, a new turn and reading an unfinished turn end the wait.
- **Go quiet because the table says so, not because this process has nothing to do.** A turn left by a crash is not stale for its first 10 seconds, so one look at the start would miss it.
- **A turn can come in while the last look is under way.** A counter of reasons keeps that look from being the last one.
- **As before, a turn left by a crash is found once the runtime starts,** which is at the first message or read after a restart.
- **To test idle minutes,** set the executor's `_scan_seconds` to 10 ms before the start and count `psycopg.AsyncConnection.wait` (`counted` in `tests/test_database_restarts_446.py`). With the real 3 seconds: 200 round trips in one minute before, none in five minutes after.
- **After an update of the package,** the test fails if the scan setting has moved. Then look for new loops too.
- **A turn that the old process leaves behind during a redeploy waits for the next message** (or for a read of that turn). The new process has looked and gone quiet by then, and nothing tells it. Nothing is lost: the next message finds it.
- **To test hours of the whole app,** `idle_hours` in `tests/test_idle_after_chat_454.py` jumps the event loop's clock from timer to timer. It sees only what waits on the event loop's clock: a thread that sleeps, or code that compares `time.monotonic()`, does not notice the jump. It keeps every such timer at its real length, eight hours in about 7 seconds with the start of the app. Use it only while nothing should run: a query that is under way would meet its time limit at once.
