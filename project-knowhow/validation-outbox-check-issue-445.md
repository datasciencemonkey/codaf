---
description: What a volume holds before it becomes the outbox (#445) or the volume for uploads (#484) - when the app lists it, which names it accepts, what a reinstall can and cannot tell, and which limits hold
---
# Looking into a volume before it becomes the outbox (#445)

Code: `check_outbox` in `backend/codaf/validation/volumes.py`, `is_outbox` in `record.py`, and the settings
and send routes in `backend/codaf/api/validations.py`.

- **The roles of the volumes are in the install's own database.** With a new one, the old private volume
  looks unused. The volume itself still shows what it was: uploads are under `validations/`.
- **When:** as the settings are saved, and again before the first write. Both ask the workspace before a
  database lock is taken. The second look is the only one for a volume that the deployment set.
- **Not once the record says "outbox".** So a file that somebody adds later, or a lost right to list the
  volume, never stops an install that works. `_claim_role` writes that just before the first write.
- **Accepted:** nothing at all, or only files named `<32 hex>-<32 hex>.zip`, and the older `<32 hex>.zip`.
  Only names are compared, no zip is opened. If `_path_in` in `package.py` changes, change `_PACKAGE_RE` too:
  a route test sends two real packages and then installs again.
- **Bounded:** 20 pages of 1,000 entries, 2 MB a page, 30 seconds. The first other entry ends it. An outbox
  with more than 20,000 packages is refused only for a new database; choose a new volume then.
- **A `false` can be missing in the answer** (`is_directory`), and an empty folder can be `{}`. Both count.
- **`httpx` logs the URL of a listing too,** so the filter in `volumes.py` covers both APIs.
- **`record.put_settings` alone asks no workspace.** Only the route may call it for a person.

## The volume for uploads (#484)
`check_private` in `volumes.py`, `is_private` in `record.py`. After a reinstall the old outbox looks unused too, and once
it is shared an unchecked upload in it could be read.
- **Accepted:** nothing at all, or only the folder `validations`. What is in that folder is not looked at.
- **When:** as the settings are saved. A volume that the deployment set is looked at before its first upload, because
  nobody saves it. That is before `before_upload`, which gives the volume its role for good.
- **Not once the settings name it, or it has its role.** So an install that works goes on working, whatever else is in the
  volume, and another warehouse can be saved. What stays open: an install that saved an old outbox for its uploads before this
  check existed, and has uploaded nothing yet, is not told.
- **No answer in time is `private_no_answer`**, not the general "try again": the owner can choose another volume.
- **A real workspace ends the path of a folder with a slash** (seen 2026-12-29), and gives `is_directory: true`. The fake
  in the tests had no slash, so a check on the last part of the path would have passed there and refused every
  reinstall for real. Compare a fake with one real answer before you match text in it.

The form of a real listing was compared by hand: both checks fit it, and an empty volume answers with an empty object.
Not seen yet: either check with the app's own sign-in.
