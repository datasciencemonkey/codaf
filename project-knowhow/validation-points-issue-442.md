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
  first. A new title therefore replaces both, or the demo would still be compared with the old words. A
  detail that the partner wrote stays.
- **Spaces and line breaks are no edit**, and typing the reader's text again brings back all of it.
- **Left-out points are listed for demos in the package, and for a withdrawn clip as long as a confirmed point of it is
  sent.** Then all of them say `clip_withdrawn`. With no confirmed point left, the clip's list goes too. A point that
  the partner added and then left out is not listed: the reader never said it.
- **Withdrawing a clip dismisses its unanswered points**, and that is not leaving them out: `never_answered` in the
  record, `answered: false` in the package. For one dismissed before migration 213 it is null, not known.
- **A new check copies the points with their clip**, because the clip is not read again: also what is still `proposed`,
  which is then asked again, and the clip is compared after that. A clip that was withdrawn is not copied, so its points
  keep its id in `withdrawn_file_id`; `clip_of` reads both.
- **A point still to be answered stops the approval** (`points_not_confirmed`). The way on is to answer it or to
  withdraw its clip.
- **A token in the reader's text is replaced when the package is built** (`without_secrets`, with the patterns of #444),
  in `read_as` and in all of `left_out_points`. The partner can change none of those, so refusing them, as
  `refuse_secrets` does for the rest, would leave no way out. A point that stands is refused until it is reworded or
  left out. A new field with text that the partner cannot change needs the same. The record keeps the text as it was.
- **On the page, null is "either".** `authorOf` in `PackageContents.tsx` gives an unknown point the tag "Written by
  the agent or by you", never "Agent-written text". The fake's `review` has a reworded and a left-out point.
- **The reader's text of a left-out point is sent.** The page says so where the partner decides. Who does not want
  that removes the clip.

# Must-haves without evidence, above Approve (#443)

- `MissingProof.tsx` reads the package on screen, not the validation, so it names what is being approved. It counts
  `open` and `unclear`; `claimed` is apart. `partly` and `shown` have some evidence, so they are not in it: they
  are in the checklist part.
- "Show more first" opens the Prove stage below the package and moves the keyboard to the checklist. A new thing that
  opens far from its button needs that too, or on a phone nothing seems to happen.
