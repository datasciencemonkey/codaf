---
description: What a volume holds before it becomes the outbox (#445) - when the app lists it, which names it accepts, what a reinstall can and cannot tell, and which limits hold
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

Not covered: the old **outbox** can still be chosen as the private volume after a reinstall. And the listing
was only run against a fake Files API. The form of a real listing was compared since: it fits, and an empty
volume answers with an empty object (#484). Not seen yet: the check with the app's own sign-in.
