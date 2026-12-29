---
description: One place decides what still counts (#513) - which function to ask for a background row, an answer or the no-warehouse codes, what the runner's SQL guard leaves out on purpose, and where the old copies disagreed
---
# One place decides what still counts (#513)

Code: `backend/codaf/validation/compared.py` and `status.py`. Tests: `tests/test_validation_one_rule_513.py`.

## What to ask
- **A background row:** `compared.still_counts(now, kind, input)`. `live_rows` are all rows that do, `newest_rows` the
  newest for each piece of work. Never loop over `now.work` to say something about the present.
- **An answer:** `status.counting`, or `compared.counting(now)` for the stored rows.
- **No warehouse:** `compared.NO_WAREHOUSE`. The page has its own copy in `waits.ts`; a test holds it to the server's.
- **Something new that a row can read** gets one condition in `still_counts`, and a row and a change in the test's
  table. The table asks the step, the agent, the runner, the package, the reader and the SQL guard.

## The next step
- **It is in `validation/next_step.py`**, which knows no route and no database. `stage_and_next_step` in
  `api/validations.py` is what everybody calls: it hands over the two things that only `package.py` can tell.
- **`next_step.py` may not import `package.py`**, the door out, and neither may the agent. So the agent still takes
  the step from the API module. To end that, take what only reads (`build_manifest`, `seen_secrets`, `is_approved`)
  out of `package.py`; do not add a name to the list of who may import it.

## What is meant to differ
- **The SQL guard (`runner._LIVE`) asks less:** the checklist, the file and the open check. `compared.goes_on` is its twin.
  A running row for an older User-Agent, repository or commit may end, because a review whose source was changed and
  changed back goes on for the new one. If the guard also asked for the commit, that review would be thrown away and paid twice.
- **A row without a User-Agent counts whatever the name is; one without a commit does not once the check has one.** The
  first reads what exists in the workspace. The second is for "the newest commit", which may be another one.
- **The search for tokens (`record._texts_read`, #510) reads every stored answer**, also one that no longer counts.
  It asks what can be seen in a file, and an older answer about the same bytes still tells that.
- **A newest commit that could not be looked up is still a look** for `unfinished`. Otherwise the next try, which finds
  the commit, would hold the owner a second time.

## To compare two versions of this code
- The random-order test is not the same twice: two readers run at once and ids are random. With `runner.AT_ONCE = 1`,
  `record._new_id` as a counter and `PYTHONHASHSEED=0` it is, down to the number of model calls.
