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
- **Pass the deploy's volume overrides to both `approve` and `send`.** Wake the runner after `send`:
  it sets a date.
- **Sending again is the recovery.** A cycle has one outbox path, and one manifest gives the same zip
  byte for byte (no dates, stored, fixed attributes), so a retry replaces the zip instead of adding
  one. Until then a zip can be in the outbox while the record says `approved` with an `outbox_path`:
  read that as "maybe there". An app update in between changes `app_version` in the manifest, so the
  owner approves again.
- **The write to the outbox holds the validation's row** (at most `WRITE_SECONDS`), so nothing can
  change between the last check and "sent". Reads are not blocked; the runner's writes to that one
  validation wait.
- **Lock order: the settings row, then the validation**, as in `receive_file`.
- **The manifest names every field it holds.** A new column in the record never leaves by itself.
  Reader reasoning, citations, on-screen text, the repo's name and folder names in a file's name stay.
