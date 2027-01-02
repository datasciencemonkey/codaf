---
description: The validation runner (#377) - how to write a handler for it, who wakes each kind of row, and the traps in event-driven work without polling
---

# The validation runner (#377)

Code: `backend/codaf/validation/runner.py`. Tests: `tests/test_validation_runner_w9.py` (real Postgres, fake clock).

## Writing a handler
- Signature: `async handler(work, token, store)`. Return means `done`. `token` is the owner's; never store or log it.
- **Raise the classes of `validation/gateway.py`.** `AuthExpired` waits for the owner, `TemporaryFailure` (or `TimeoutError`) waits 10 seconds, then 1, 5 and 15 minutes, `AccessDenied` ends the row `failed` with `needs_grant` and keeps the token, any other `GatewayError` or `RecordError` ends the row `failed` with its code. An unknown exception ends it with `reader_error`, so translate the errors of other libraries. A database error (`OperationalError`) counts as temporary.
- **`raise NotYet`** when there is nothing to read yet (logs). At `work.last_poll`, store `not_found` instead.
- **Write only through `store`.** `await store(record.<function>, ...)` for anything in the record, `await store.observe(...)` for one item's answer. Observe each item as soon as it is answered and skip what `store.has(...)`: a crash then repeats at most one item.
- A handler is stopped after 30 minutes and tried again later. What it observed is kept. One that does not stop within 10 s (2 s at shutdown) is left behind: every `store` call then raises `WorkEnded`. It still uses memory, so do not swallow `CancelledError` or wait without a limit in a `finally`.
- **Kick after the commit, not before.** A row created without a kick waits for the next reason.

## Traps
- **A replaced token is no new sign-in.** `OboTokenCache` calls its listeners only when it had no valid token. If a call fails with 401 while a newer token is already cached, nobody is told, so the runner kicks itself.
- **Remember more than one refused token.** Two old tabs taking turns with two dead tokens would each look new to a cache that remembers one.
- **Dates are judged by the database's clock**, and the timer is a number of seconds that the database returns. Comparing them with the app's clock would loop when the two differ. The timer is never under 1 second.
- **A passed `valid_until` stays in the row**, so the next date leaves out validations already marked `lapsed`. Otherwise the timer would fire for ever.
- **Reset `retries` and `attempt` only on a new answer.** Resetting on any write retries a handler that writes, then fails, for ever. `attempt` also counts lost connections, so without the reset a long comparison ended for good after five of them (#446).
- **Cancelling is a request.** `asyncio.timeout` and `await task` last as long as a handler that ignores it, so a handler is a task of its own, waited for with `asyncio.wait(timeout=...)`. `asyncio.run` waits for such a task again at process exit, after the lease is free.
- **A left-behind handler is refused by the row, not only by a flag:** `store` locks the work row and needs it `running` with this pass's epoch, and the row has moved on.
- **A handler stuck inside a `store` call holds its transaction:** the work row, the validation and the epoch row, which would block the next leader too. `Store.abort` closes that connection and gives it to the pool, which replaces it. Wait for the connection's own lock before closing: a socket closed under a waiting statement can have its number reused.
- **A pass that gives up always sets a late try** (#446): 15 minutes later, then 30, then every hour, or at the next date if that is sooner. It cannot know whether a row is ready or running, and a row without a timer waits for the owner to come back.
- **A date that cannot be handled is tried again after 15 minutes, then twice as long each time, up to a day.** Its date has passed, so arming the timer from it would try every second.
- **A `CancelledError` from inside a handler is not a shutdown.** Check `current_task().cancelling()`, or one library's cancelled call ends the runner silently.
- **To prove "no statements", count `psycopg.AsyncConnection.wait` and `connect`.** Every query, `BEGIN` and `COMMIT` goes through `wait`, whichever cursor sent it.
- **Ask again who holds a connection after every wait.** Between "cancel the statement" and "close it", its user can let go and the pool can hand it to someone else.
- **A clean-up after a timed wait belongs in a `finally`.** The app can stop during that wait.

## Alerts in a renewal
- The partner is told that it is the yearly check, once, and never reads "renewal" (#531,
  `yearly-check-issue-531.md`). The record says `renewal`, `renewal_started` and `lapsed`; the API view says `repeated`
  (as the package does), `new_check_started` and `time_to_check_again` (`api/validations.py`).
- After the rows of each pass, every open renewal is compared with the item statuses in the manifest of the last written package, not with statuses worked out again.
- `no_longer_compliant`: the item is `failed` or `conflict` now and was neither then. An item the manifest does not have is new, so it raises nothing.
- `needs_new_evidence`: the item was `verified`, no longer is, nothing is running, and a source that could prove it was read and answered `not_found`. No answer yet, or only an unusable one, raises nothing, or one uploaded diagram would ask for everything else at once. A reader that waits or failed before it got to the item holds the alert back.
- The alert says what kind it is and which item. It holds no date.

## In the app
- `ValidationRuntime` (`validation/startup.py`) builds the runner and runs it beside the server, in both builds. Its handlers need an https host: a test with a local http workspace must pass its own.
- **A route wakes the runner after its commit** (`_wake_runner` in `api/validations.py`). `_NO_WORK` lists the changes that give it nothing to do.
- **A kick during a pass fills a free place at once, and is still one more pass.** Without that, a picture uploaded while a demo was read stayed unchecked until the demo was done. The Chrome test found it: unit tests had uploaded one file at a time.
- **Check ends a pause after an error, not the hourly wait for logs.** The first has an `error_code`, the second has none. But a waiting log row can hold items that failed (`failed_items`): Check wakes that one too, without using up one of its looks (`polls`).
- **Progress is worked out, never written** (`Snapshot.comparison`): every answer is a write with a signal already, so counting them costs nothing.
- **A retry that is due during a pass needs its own timer.** `_arm` sets one only when the pass ends, and a long video would hold a 10-second retry up for minutes.
- **An answer to a question can rule items out while they are compared,** so a handler asks for its next item each time (`_each`), and never loops over a list it read once. Taking the answer back creates work for them.
- **Every item that counts is compared with every current piece of evidence that can prove it or speak against it, whatever the order.** So skipping is safe only per reader and subject (this file, this commit, these logs). "Another file already proves it" is no reason to skip: this one may contradict it, and a partner could arrange that. `tests/test_validation_order_w9.py` tries random orders against comparing everything at once; run it with more `SEEDS` after any change to `_plan` or `_items_to_check`.
- **Work that arrives for a running row sets `again` in its `input`,** and the row runs once more instead of ending. Without it, what came between a handler's last look and the end of its row was lost.
- **What was compared, and what asking again would only repeat, is decided in `validation/compared.py`.** The planner, the readers, the progress, the next step and the package all ask there. Every model answer stores `asked_with`, three hashes: the moments of the clip that were not left out (evidence, so a change makes the answer out of date), the partner's words that say where to look (the answer counts, and the step asks for one Check, because the answer could be another one now), and the reader (its version, the model really used, the checklist's text: Check asks again what is not settled, and nobody is bothered). **Raise `READER_VERSION` when what a reader sends changes**; a test hashes the real requests and fails until you do.
- **Only the newest answer counts.** A moment changed and changed back needs a third answer, from the same row too.
- **One changed moment compares the whole clip again, on purpose.** All moments that were not left out are in every question, and a new one can turn a "not found" into a "supports". Which moments an answer used is only the model's word, and "not found" names none.
- **A never-compared file asks for one more try, then goes out with `not_compared` in the manifest.** Its reasons must stay the same while a row pauses and tries again: they are part of the approved hash.
- **A row counts only for the checklist it was made for** (`_LIVE`). Before the first answer, another partner type keeps the cycle, so a running comparison would go on through the old checklist and store answers that count for nothing.
- **Words about a pause name its whole length** ("within 5 minutes"), not what is left: the page is not told again until it is over.
- **A step's words say why it waits** (`_SIGN_IN_AGAIN`, `_trying_again`, `_WHY_FAILED`). A new way to wait or fail needs its words there, or the partner reads "being checked" for hours.
- A file check runs in a daemon thread: a pool's threads are joined at exit, and would hold the process.

## Seen live (2026-12-27, the app's own boot on a local server, made-up 36 s demo and diagram, OpenSharing checklist)
- From describing to sent in under two minutes with 21 model calls: upload 0.5 s, both file checks 0.5 s, reading the demo 16 to 19 s, the suggested type 4 to 7 s, comparing 8 items 75 s (about 9 s an item for the demo), sending 1 s.
- With a page open for five minutes the app sent the database nothing.
