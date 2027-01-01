---
description: The demo is compared as soon as it was read (#567) - which moments count, when an answer about one asks a model again, what an update does to a validation with open moments, and how the package marks a moment that nobody answered
---
# The demo is compared at once (#567)

Code: `moments_that_count`, `moments_are_asked_about` and `track_asked_with` in `backend/codaf/validation/compared.py`, `_plan`
in `record.py`, layout 5 in `readable.py`. Tests: `tests/test_validation_compare_at_once.py`.

- **Every moment counts that was not left out**, answered or not. So a yes to a moment as it stands leaves `asked_with` as it
  is. The answers of a validation in which all are answered stay up to date too: the hash is of time and words, never of
  the state. Put nothing about the answer in it.
- **`asked_with` alone does not keep a yes from costing a call.** What had no usable answer, or was asked by another version of
  the reader, would be asked again at each of ten confirmations. So `points_confirmed` plans nothing while the
  newest comparison of that clip is about the same moments, and otherwise only what was answered about others. The
  rest belongs to "Check again".
- **It has to be the newest row.** A moment that was changed and changed back has an older row with the same hash, but what
  counts by then can be about the words in between.
- **The suggestion of a type keeps what it was asked with too.** Before, each answer after the last open moment asked for
  another one.
- **Each change after the comparison compares the clip again:** one call for each item that a demo can prove. Three
  moments left out one after another can cost that three times. And what the first look found against an item stays in
  "What spoke against an item before", as after any change of a moment.
- **An update starts nothing.** Where moments were open, the review says that evidence was not compared, with "check again". Any
  answer about a moment starts it too. An approval with open moments (only the routes allowed one) keeps its
  hash: the new field is left out for the layouts before 5.
- **`points_not_answered` in the manifest** is there only when there are any. The words are masked like all of the reader's,
  because the partner cannot change them. A withdrawn clip has none: its open moments are left out, as before.
- **A question that stood at a step has to go somewhere when the step goes.** "Another product?" is at the partner type, and in
  short at the review.
- **Not solved:** confirming the type while a demo is still being read compares that demo without its moments, and once
  more when they are there. That was so before.
- **On the page** (`DemoPanel` in `frontend/src/validation/Points.tsx`) the moments are a list that asks for nothing. More than four are folded to
  three and those with a token. "Confirm all" is there only while all are in sight, because nobody can say yes to what is folded away.
- **`effectOf` says what a change does before the press.** "Any change ends your approval" is true for a yes too, "is compared again" only for
  other words and for one left out. So they are different sentences.
- **"Undo" is two calls**: a yes, and that yes taken back. The server has no way from "left out" to "no answer". "Put back" later is only the yes, and says so.
