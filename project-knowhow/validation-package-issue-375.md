---
description: The validation package builder (#375) - what a caller passes to approve and send, why a crash neither loses nor doubles a package, and what holds which lock
---
# The package builder (#375)

Code: `backend/codaf/validation/package.py`, and "Packages" in `record.py`. Tests:
`tests/test_validation_package_w7.py`.

- **Only the owner's request handler (`api/validations.py`) may import `package`.** A test scans every
  other module.
- **The reader and the writer are passed in.** `read_private(path, *, cap)` is an async generator of
  chunks; `write_outbox(path, content, *, size)` must replace what is at `path`, and write all of it or
  raise. Bind the host and token with `functools.partial`. Their own errors (such as an expired
  sign-in) pass through unchanged, and nothing is recorded as sent.
- **Pass the pool, not a connection.** The outbox path must be committed before the write, and a
  caller's open transaction would undo that.
- **Pass `send` the hash of the package the owner is looking at.** Another tab may have approved another
  one since. It is compared before any file is read and again under the lock, right before the write:
  `package_changed`, or `no_open_cycle` if the other one was already sent.
- **Pass the deploy's volume overrides to both `approve` and `send`.** Without one the saved setting
  counts. A bundle refuses an empty value, so its default is the word `unconfigured`, which
  `config.py` reads as "not set". Wake the runner after `send`: it sets a date.
- **Sending again is the recovery.** Each approval has its own outbox path (`<cycle>-<package>.zip`) and
  gives the same zip byte for byte (no dates, stored, fixed attributes), so a retry replaces the zip
  instead of adding one. Until then a zip can be in the outbox while the record says `approved` with an
  `outbox_path`: read that as "maybe there". An app update in between changes
  nothing: see the next point.
- **An update of the app never ends an approval by itself (#485).** The approved hash is of all of
  `manifest.json`. What only describes the app (`app_version`) is fixed at the approval: `as_approved`
  builds the package of now with the approved manifest's own value, so the hash and the zip stay the same.
  A new field that says something about the app, not about the partner's product, must be fixed there too.
  Any other new field is new contents: the approval ends, and `approval_ended` in the view says which
  fields are different. `by_update` is true only if a field was added or dropped, which only an update can
  do. A changed value can have either cause, so do not blame the update for it, nor the partner.
  A changed outbox ends an approval too (`outbox_changed`), with the same contents: then `changes` is empty.
  Compare with `as_approved`, not with a package built as new, or the update is named for nothing.
- **The write to the outbox holds the validation's row** (at most `WRITE_SECONDS`), so the
  owner's changes, and the runner's that take that lock, wait until it is recorded. Reads are not
  blocked. **`add_observation` takes no lock**: a reader's answer can be stored between the last check
  and "sent", so a sent cycle can hold an answer that its package does not. A lost database connection
  also ends the lock; the send is then not recorded, and sending again is the recovery.
- **A write to the outbox can outlive its send.** Its lock can be lost, and the volume may finish it
  after the client is gone. Seen on a real volume (2026-12-27): once all bytes were sent, the file
  appeared 1 to 3 seconds after the client left; with fewer bytes it never did. Of two writes to one
  path, the last to finish wins. A DELETE during a write does not stop it.
- **So the package that was sent is the zip at the `written` row's `outbox_path`, with its `zip_sha256`.**
  Never pick one by its cycle or its date: any other zip in the outbox is a leftover.
- **On an `approved` row `written_at` means "a write began then, and may not have ended".** It is set with
  the path, and cleared when the volume answered. While it is there, `take_back` removes the zip but
  keeps the note, until `WRITE_SECONDS + ARRIVAL_SECONDS` have passed. A second try never clears what the
  first one left open.
- **Lock order: the settings row, then the validation**, as in `receive_file`.
- **The partner can read `manifest.json` in their own outbox.** So it says `first` or `repeated`, never
  that a check was the yearly one; the cycle's row keeps that.
- **The manifest names every field it holds.** A new column in the record never leaves by itself.
  Reader reasoning, citations, on-screen text, the repo's name and folder names in a file's name stay.
