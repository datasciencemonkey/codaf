---
description: The validation handlers (#377) - what each reader's outcome does to its row, why a file is checked again on every read, and what the runner's wiring must still add
---
# The validation handlers (#377)

Code: `backend/codaf/validation/handlers.py`. Tests: `tests/test_validation_handlers_w9.py` (real Postgres, a fake workspace behind HTTP).

- **`make_handlers(pool, host=..., review_model=...)`** returns what `ValidationRunner` takes. Pass the pool, not a connection: handlers read outside the runner's transactions.
- **Every library's errors are turned into the classes of `gateway.py` in one place, `_known`.** The log checks raise those same classes. A new reader's errors go there.
- **What to ask an admin for is in the row's `input.needs`** (`code`, `statement`). It can name the owner: show it, never log it. `input.failed_items` names the log items that could not be checked, also while the row waits for others. `input.sound_read` says whether a demo's sound was read.
- **A file is checked again every time it is read.** It can have changed in the volume, and the sound track is not in the record. A check holds a lock in its thread, so only one file is open at a time even when a check outlives its handler.
- **What a file is picks its reader, not its label.** A clip uploaded as `other` goes to `demo.match`, and its answers have the source `demo`.
- **Log answers are matched by item, not by key.** The window is part of the key and moves every day, so `Store.has` would ask again for what was found yesterday.
- **One log item that can never be answered does not end the wait of the others.** The row keeps waiting, and fails with that code after the last wait.
- **A rejected bundle stops being the cycle's source.**
- `storable` keeps tabs, because a cited line of code must keep its indentation. `clip` does not.

## Seen live (2026-12-27, a made-up 10 s clip with a tone, and a two-box png)
Six model calls. The clip gave one point at the right second with its exact on-screen text, and `sound_read: true`. The clip and the picture each supported the item they showed.
