---
description: Demo points the partner reworded or left out (#442) - where the reader's text is kept, what counts as an edit, what the package says about points answered before that, and which left-out points are listed
---
# Reworded and left-out demo points (#442)

Code: `update_point`, `read_as` and `was_edited` in `backend/codaf/validation/record.py`, `points` and
`left_out_points` in `package.py`. Tests: `tests/test_validation_package_w7.py`.

- **The reader's text is copied when a point stops being `proposed`** (`reader_title`, `reader_detail`), not when
  it is read: until then the point itself is that text. So `reader_title` NULL on an answered demo point has one
  meaning: it was answered before migration 213. Then `edited` is null, "not known", and never false. Any new
  code that takes a point out of `proposed` must copy the text too, as `remove_file` does.
- **A title holds 200 characters, and the reader's longer text is in `detail`.** The comparison uses the detail
  first. A new title therefore replaces both, or the demo would still be compared with the old words.
- **Spaces and line breaks are no edit**, and typing the reader's text again brings back all of it.
- **Left-out points are listed only for demos in the package.** A withdrawn demo takes its points along, because
  removing it also dismisses points nobody had answered. A new check copies them, because the demo is not read
  again. A point that the partner added and then left out is not listed: the reader never said it.
- **`unanswered` at an item is worked out from the answers**, not from the status (#455). It is empty for an item
  that does not apply, also when it has a second question that nobody answered.
- **The reader's text of a left-out point is sent.** The page says so where the partner decides. Who does not want
  that removes the clip.
