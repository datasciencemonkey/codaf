---
description: Three things are enough for a send (#567) - what holds one, how the partner's word counts, where a gap or a disagreement goes now, and what to keep when you add a stop, a step or a page layout
---
# Three things are enough (#567)

Code: `score` and `can_send` in `backend/codaf/validation/status.py`, `being_read` in `compared.py`, `next_step.py`,
`to_go_through` in `readable.py`. Tests: `tests/test_validation_three_things.py`.

- **A send needs what the partner says, a demo and a diagram, and waits for checks that run.** Nothing else stops it. Until
  this, the score of 60 also kept a package from going out before anybody had looked at the files. `being_read` does that
  now, so a new kind of background row that reads a file belongs in it. A row that failed holds nothing, nor does
  one of a file that is paused. In a check after the first, a paused log search or code review does hold it, until it was
  made once (`unfinished`; about 21 minutes at most for the logs).
- **An item has the larger of two credits:** what is shown, or half for the partner's word, also when something speaks against
  it. The total is rounded once and the word has the rest, so the two parts always add up. An item that only the partner
  confirms, or only Databricks checks, is in neither.
- **Every gap and disagreement is in one row of the page**, "To go through with the partner", with both sides. An item that a No
  took off is there too if something speaks against it. What no longer counts has a row of its own.
- **The steps wait for exactly what holds a send.** If the two differ, the page says "approve" and refuses it.
  `test_nothing_goes_out_while_a_file_is_read` compares them for each kind of row in each state.
- **No step names an item, a question, code or logs.** `World.offered` checks the words of each step in the random orders. A
  sentence in the review step has to be short: Approve must be within two screens of a phone (#512).
- **The page works the shown part out from the items again** (`_HALF_CREDITS` in `readable.py`), because the manifest holds one
  number. `build_manifest` writes the shown part as `score` for layouts 1 and 2, whose words say that a claim adds nothing.
  So a package that was approved before keeps its hash. The hashes in the test are from the code before.
- **Test helpers have to finish the work.** A file that is added in a test leaves a row that is ready, and that holds the send now:
  call `_looked_at` before an approval.
