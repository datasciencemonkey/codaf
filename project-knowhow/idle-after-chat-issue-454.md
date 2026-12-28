---
description: Why the app asked its database 200 times a minute after one chat message (#454), how the agent runtime is kept quiet without patching it, and how to count statements over idle minutes
---

# Silent after a chat turn (#454)

- **"Idle" means silent after every feature was used once.** The agent runtime starts with the first message, so an app without chat was silent and one with a single message never was again.
- **The cause:** two loops of `databricks-agentbricks` 0.14.0 look for queued and for stale turns every 3 seconds (`runtime/durability/execution.py` and `recovery.py`). `Runtime.from_store` takes `scan_seconds`, but `DurableAgentServer` does not pass it on, and a slower scan would still wake the database.
- **The fix uses the package's own seam, `runtime_store=`.** `QuietRuntimeStore` (`agentbricks/store.py`) lets both looks wait, without a statement, while no turn in the database is `QUEUED` or `ACTIVE`. The start, a new turn and reading an unfinished turn end the wait.
- **Go quiet because the table says so, not because this process has nothing to do.** A turn left by a crash is not stale for its first 10 seconds, so one look at the start would miss it.
- **A turn can come in while the last look is under way.** A counter of reasons keeps that look from being the last one.
- **As before, a turn left by a crash is found once the runtime starts,** which is at the first message or read after a restart.
- **To test idle minutes,** set the executor's `_scan_seconds` to 10 ms before the start and count `psycopg.AsyncConnection.wait` (`counted` in `tests/test_database_restarts_446.py`). With the real 3 seconds: 200 round trips in one minute before, none in five minutes after.
- **After an update of the package,** the test fails if the scan setting has moved. Then look for new loops too.
