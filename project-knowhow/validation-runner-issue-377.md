---
description: The validation runner (#377) - how to write a handler for it, who wakes each kind of row, and the traps in event-driven work without polling
---

# The validation runner (#377)

Code: `backend/codaf/validation/runner.py`. Tests: `tests/test_validation_runner_w9.py` (real Postgres, fake clock).

## Writing a handler
- Signature: `async handler(work, token, store)`. Return means `done`. `token` is the owner's; never store or log it.
- **Raise the classes of `validation/gateway.py`.** `AuthExpired` waits for the owner, `TemporaryFailure` (or `TimeoutError`) waits 1, 5, then 15 minutes, any other `GatewayError` or `RecordError` ends the row `failed` with its code. An unknown exception ends it with `reader_error`, so translate the errors of other libraries.
- **`raise NotYet`** when there is nothing to read yet (logs). At `work.last_poll`, store `not_found` instead.
- **Write only through `store`.** `await store(record.<function>, ...)` for anything in the record, `await store.observe(...)` for one item's answer. Observe each item as soon as it is answered and skip what `store.has(...)`: a crash then repeats at most one item.
- A handler is stopped after 30 minutes and tried again later. What it observed is kept.
- **Kick after the commit, not before.** A row created without a kick waits for the next reason.

## Traps
- **A replaced token is no new sign-in.** `OboTokenCache` calls its listeners only when it had no valid token. If a call fails with 401 while a newer token is already cached, nobody is told, so the runner kicks itself.
- **Remember more than one refused token.** Two old tabs taking turns with two dead tokens would each look new to a cache that remembers one.
- **Dates are judged by the database's clock**, and the timer is a number of seconds that the database returns. Comparing them with the app's clock would loop when the two differ. The timer is never under 1 second.
- **A passed `valid_until` stays in the row**, so the next date leaves out validations already marked `lapsed`. Otherwise the timer would fire for ever.
- **Reset `retries` only on a new answer.** Resetting on any write retries a handler that writes, then fails, for ever.
- **A `CancelledError` from inside a handler is not a shutdown.** Check `current_task().cancelling()`, or one library's cancelled call ends the runner silently.
- **To prove "no statements", count `psycopg.AsyncConnection.wait` and `connect`.** Every query, `BEGIN` and `COMMIT` goes through `wait`, whichever cursor sent it.
