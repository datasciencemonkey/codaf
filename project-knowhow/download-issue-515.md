---
description: Downloading the package that was sent (#515) - what decides which file is read, why there is a copy on disk first, what a refusal means, and which command checks the file on each system
---
# Downloading the sent package (#515)

- **The record alone decides what is read**: `outbox_path` and `zip_sha256` of the newest check's `written` row. The
  `sha256` in the request only refuses (`not_the_last_sent`), so a page that is behind never gets another package
  than the one its message names.
- **All of it is hashed before the browser gets a byte.** So `package.read_sent` makes a copy on the app's disk, with no
  name, and what goes out is the copy that was compared. Reading the volume twice would leave a gap between the two.
- **Limits:** `MAX_ZIP_BYTES` for each copy, two downloads at once, 5 minutes to read and 30 for the way to the
  browser. A package of 250 MB took 8 MB of memory more (measured on a fake volume).
- **A new use of the copy must give its place back.** `_Download` does it in `finally`, because a background task or
  a generator's own clean-up does not run when the browser is gone before the first byte.
- **A browser that leaves stops the read** (`_while_there`): Starlette does not cancel a handler when the client is gone.
  Only a proxy that keeps its own connection open can hold a place, for at most the 5 minutes of `READ_SECONDS`.
- **Closing a file on a full disk fails once more,** because the buffer is written out again. `/dev/full` shows it in a test.
- **`TimeoutError` is an `OSError`** since Python 3.11, so only the lines that use the disk may turn an `OSError` into
  `copy_not_stored`.
- **The zip can never be made again after a send.** If the file in the outbox was changed or removed, a new check is the
  way on, and the refusal says so.
- **The command for the engineer:** `shasum -a 256 validation-package.zip` on a Mac and on most Linux systems (it comes with
  Perl; `sha256sum` prints the same line and is always there). Windows, in PowerShell: `Get-FileHash validation-package.zip`,
  which prints capital letters. Run here on Linux only.
- **The fingerprint shows a change on the way, not who sent the file:** it travels in the same message.
- **Safari may unpack a download, and a second one is called `validation-package (1).zip`.** The command then finds no file.
- **In a test, do not call `monkeypatch.undo()`** when a fixture used the same one: it took the fake volume away, and the
  request went to the network. Use `monkeypatch.context()`.
