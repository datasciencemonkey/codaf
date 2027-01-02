---
description: A validation deleted from the list (#605) - the view every read goes through, what a delete ends and keeps, and the Postgres and runner traps found while building it
---

# A validation deleted from the list (#605)

Code: `backend/codaf/db/migrations.py` (migration 221), `backend/codaf/validation/record.py`
(`delete_validation`, `list_attempts`). Tests: `tests/test_validation_soft_delete.py`, and the owner's
scope test in `tests/test_validation_record_w2.py`.

## The rule
- **Read, lock and change a validation only through `codaf.live_validations`**, the view of the rows
  with `deleted_at IS NULL`. A deleted one is then `not_found` everywhere, exactly like somebody
  else's. Only `create_validation`, `delete_validation` and `list_attempts` in `record.py`, and the
  migrations, name `codaf.validations` itself. A scan of every string in `backend/codaf` holds this,
  and it also flags a bare `"validations"` given to a call (`record._insert`).
- **A read that reaches a validation through another table joins the view too.** `get_manifest`,
  `end_package_write` and `mark_alert_seen` never named the table, so a search for its name missed
  them. Look for every function that takes an id of something below a validation.
- **The volume roles read files and packages of every validation** (`check_volume_roles`,
  `is_private`, `is_outbox`). They never join a validation, so a deleted one's volume keeps its role.
- **Nothing is removed.** A delete sets `deleted_at`, `deleted_by` (the owner) and clears
  `next_check_at`, and cancels every `waiting`, `ready` and `running` work row of its checks, with
  `waiting_for`, `due_at` and `leader_epoch` cleared so that nothing wakes them. Every other row and
  every file stays. One that was ever sent cannot be deleted (`validation_sent`), nor one that a
  failed send may have left a zip of in the outbox (`package_in_outbox`).
- **`list_attempts` carries what the stage needs**, because a deleted one is `not_found` in
  `get_validation` and `get_manifest`: the full snapshot and the approved manifest of an approved
  one, and the newest `sent_at` over its checks (the list's is the newest check's only).
- The one-per-product index is partial (`WHERE deleted_at IS NULL`) and keeps its name. Two deleted
  rows with the same names and type can exist. There is no restore yet; one that found a live
  one with the same names and type would be refused with `validation_exists`.

## Postgres
- **`SELECT *` in a view is fixed when the view is made.** A column added to `validations` later is
  missing from the view, and the view blocks a `DROP COLUMN` or a new type. In that migration drop
  the view and make it again; a test compares the two column lists.
- A simple view can be read, locked and updated. `FOR NO KEY UPDATE` through it, and
  `FOR NO KEY UPDATE OF v` where `v` is the view (`runner._lapse`), lock the table's row: a test
  proves it from a second connection with `NOWAIT`.
- A locking read that waited for the delete's commit checks the new row again and finds nothing
  through the view. So a runner's write that began during a delete ends with `WorkEnded`, and its
  `_move` changes no row, because the row is no longer `running`.
- `UPDATE ... FROM codaf.live_validations` locks nothing in the view: it only reads it. So joining
  the view in a change that takes one row keeps the `LOCK ORDER` of `record.py`.

## Runner tests
- **The claim loop asks for a second row at once.** `_run_ready` claims again right after it starts
  a handler, while that handler begins. A row inserted when the first handler signals that it
  started can be claimed too: it happened in the first run under two test workers, and not alone.
  To keep a row `ready` for sure, fill both places (`AT_ONCE`) with handlers that wait, then act.
- `record.open_renewal` answers `not_found` for a deleted id, as every function does. The runner
  never asks it: its list of dates reads the view.
