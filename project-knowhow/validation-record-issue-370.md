---
description: The validation record (#370) - what its callers must do (events, volumes, sent statuses) and the Postgres traps found while building migration 211
---

# The validation record (#370)

Code: `backend/codaf/validation/record.py` (every read and write), `status.py` (pure: status, score,
`can_send`), `checklist.py` plus `checklists/<track>.v<N>.json`. Tests: `tests/test_validation_*_w2.py`.

## What a caller must do
- **Work comes only from `create_work_for(event)`**, inside the event's transaction. The record's own
  functions already call it, and a request's Check goes through `request_check`. Wake the runner after the function returns, not before.
- **A request passes its `owner`; the runner's functions take none.** Anything not theirs is
  `not_found`, the same as a missing id. `RUNNER_ONLY` lists the unscoped ones, and a test fails if a
  new function that takes an id is in neither group. The runner reads a validation with the
  `launched_by` of its own work row as the owner.
- **`receive_file` accepts only the private volume in use.** Pass the deploy's overrides when set.
- **`input.target` is the identity of a live work row.** The unique index `validation_work_live` reads
  it, and it includes the checklist, and the source or User-Agent. Without those, a row still running
  for the old repo or track would block the new one. Never write `input` without it.
- **A `repo_review` row calls `resolve_commit` before it reads anything.** None means there is nothing
  to do (the source changed, or another live row reviews that commit): end the row, store nothing.
- **Saving the same repo again is a no-op that keeps the resolved commit.** To review a newer commit of
  it, name the commit or open a new cycle.
- **Compare a renewal with the manifest of the last written package**, not with statuses computed
  again. `user_agent_product` is on the validation, so changing it later would change what an old
  cycle's log answers count for.
- **Set `outbox_path` before writing to the outbox.** `check_volume_roles` learns roles from rows, so
  a crash between the write and the row would forget where the package went.
- **An edited checklist file is a new version.** Cycles store the file's SHA-256, and
  `Snapshot.checklist_changed` turns true if the file under a cycle was edited in place.
- **"Deleted" is a claim about every table.** Put a rare word in, delete it, then search each column of each table for it,
  stored manifests too: an old approval kept a text that the partner had deleted (review of an unmerged change for #465).
  Remove on a file deletes nothing; it only stops counting (#555).

## Postgres traps
- **A CHECK that evaluates to NULL passes.** `value OR reason <> ''` accepts `(false, NULL)`. Use
  `COALESCE`, `IS NOT NULL` or `IS DISTINCT FROM`, and test the NULL row.
- **Rows that could never run again are refused by CHECKs:** `waiting` with nothing to wake it,
  `waiting` for `time` with no `due_at`, `running` with no `leader_epoch` (`epoch <> $1` skips NULL).
- **A composite foreign key keeps a file inside its cycle:** `(file_id, cycle_id)` needs its own
  `UNIQUE (file_id, cycle_id)`, and a NULL `file_id` is still allowed.
