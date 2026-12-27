---
description: The upload, playback and package routes (#375) - what the background runner must do with an upload, when an object is kept or removed, and why sending has its own database connection
---
# Upload, playback and package routes (#375)

Code: `backend/codaf/api/validations.py`. Tests: `tests/test_validation_file_routes_w7.py`.

## For the background runner
- An upload stays `received` until something runs `file_checks.check_file` on it, in a thread, and calls
  `record.mark_file_checked` (pass `has_sound`) or `mark_file_rejected`. No route does.
- **`record.clip_has_sound(db, file_id)`** is what to give the demo reader. The value sits in the
  `check_file` work row, not in a column, and is found through the stored object, because a file copied to
  the next cycle has a new id and is never checked again.
- `sound_read` in a demo's evidence is shown on the screen, and never packaged.

## Things that are easy to break
- **Remove an uploaded object only when its row surely does not exist.** After an `OperationalError` the
  commit may have gone through, so the object stays: an unused file is harmless, a row that points at
  nothing is not.
- **An approval covers what each observation cites.** `list_validations` leaves that out, so `is_approved`
  on such a snapshot is wrong. The list reads those few validations again in full.
- **The screen and the package read moments through one function**, `package.moment_times`.
- **The write to the outbox has a connection of its own** (`record.own_connection`). It can take five
  minutes and the pool has 12. It holds that one validation, not the settings: the outbox path is committed
  before the write, so that volume can no longer become the private one.
- **`asyncio.to_thread` does not stop when its caller is cancelled.** `package._in_thread` waits for it, or
  the thread would use a file that is already closed.
- **For tests, replace `volumes._client`.** Every volume request goes through it, the outbox's too.

- **A volume gets its role before the first byte, not with the file's row.** An upload can be refused after
  its bytes arrived, and its clean-up can fail. So refuse whatever you can before `record.before_upload`:
  after it, an owner who set the two volumes the wrong way round can no longer swap them.
- **`take_back` runs in `_changed`, after each committed change.** It cannot fail the change; what it could
  not remove shows as `outbox_leftover` and is tried again. Every package of a cycle has the same path, so
  a sent one protects that path. A send that lost its lock may still land its zip later, so a send that
  ends badly clears `outbox_removed_at`.
- **`LockNotAvailable` and `DeadlockDetected` are `OperationalError`s** in psycopg, but nothing was stored.
  Treat them as `busy`, and clean up; only a lost connection leaves the outcome open.
- **Take locks in the order written above `_claim_role`** in `record.py`: settings, validation, role. An
  `INSERT ... ON CONFLICT DO UPDATE` locks the row even when it changes nothing, which made files dropped
  together deadlock. `DO NOTHING` and a read take no lock on a row that is there.
- **The file name is only in the query string,** which the app's request log leaves out; uvicorn's access
  log is off. Do not turn that on. What the Databricks Apps proxy logs is not known.

## Seen live (2026-12-27, a local server on real volumes, made-up files)
- 20 MB went up in 0.6 s, a package of the same size was sent in 1.6 s, and Chrome played and seeked the
  clip in 2 MiB parts.
- A browser that leaves mid-upload leaves nothing in the volume.
- Chrome shows a refusal that is sent before a 60 MB body was read, because uvicorn reads the rest away.
- **Not measured:** the body limit of the Databricks Apps proxy.
