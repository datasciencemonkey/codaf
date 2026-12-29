---
description: Small rules of the validation around sending (#502, #507, #525, #549) - when the logs hold a send, when the yearly date stays, how early a seen token is told and what a second read keeps, and which date alert is shown
---
# Around sending: logs, dates and tokens

Tests: `tests/test_validation_log_search_502.py`, `tests/test_validation_yearly_531.py`,
`tests/test_validation_seen_secrets_early_525.py`.

- **A search of the logs that really runs holds the send, in every check** (`compared.searching`, #502). A row keeps the
  code for "no warehouse" while it is tried again, so `running` alone says nothing. The log check calls `has_warehouse`
  once a warehouse took its first query, and the row's `input` keeps that until the next try. Asking whether there is a
  warehouse holds nothing, or the page would flicker with each try.
- **It cannot lock anybody out.** A query has 120 seconds, a row has `HANDLER_SECONDS` and five tries.
- **"No SQL warehouse was running." means that the logs were not checked.** The app cannot know if there never was one.
  The words are in approved packages, so they stay (`compared.LOGS_NOT_SEARCHED`). The
  page for Databricks does not explain them yet: that needs its next layout (#465).
- **The yearly date stays if no look at all succeeded** (`Snapshot.never_looked_at`, #507). It counts from the oldest
  answer that was brought along, so the next yearly check opens at once. One answer of this check is enough to move it.
- **A token is told as soon as its file was read** (#525): beside the file (`FileView.seen_secrets`) and before the words
  of whatever the next step is. It goes in front, because the page looks at how a step's words end.
- **A second read replaces the points that nobody answered.** The second and the kinds of a token in them stay in the
  `input` of the row that read the demo (`seen_before`), by the file's contents like the rest. Never its text.
- **The page never shows the value**, also not in what a reader wrote about points, moments, labels or code. It names the
  place, and the partner has the file.
- **"It ran out" is seen once the yearly check starts** (`raise_alert`, #549), because both say the same.
