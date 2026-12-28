---
description: What a restart or sleep of the database does to the app's connections and to background work (#446) - the pool's check, the validation lock, and how to test it
---

# Database restarts and lost connections (#446)

- **`psycopg_pool` lends dead connections unless it has a `check`.** Every connection dies in a restart or a sleep, and each one fails one borrower. A pass that borrows several then uses up all its tries.
- **`check` alone is not enough after a busy page.** After each dead connection the pool waits twice as long before it tries the next, so more than about six dead ones end in `PoolTimeout`. `make_pool` (`runtime.py`) therefore drains the pool at the first dead one.
- **A cut connection may never answer.** `check` and the lock's check have their own time limit. After a timeout psycopg first tries to cancel and then closes the connection, which can take 10 seconds more.
- **The lock's connection is idle during a long model call.** It is used every 30 seconds while a handler runs, and never between passes. When it is lost the pass ends at once, because nothing the handler finds could be stored.
- **To test it, end every other connection with `pg_terminate_backend`,** with 2 and with 12 connections open in the pool, once, twice, and at every third answer (`tests/test_database_restarts_446.py`).
- **Accepted limit:** a connection that is cut without a word in the middle of a statement outside a handler waits for the system's own TCP timeout.
