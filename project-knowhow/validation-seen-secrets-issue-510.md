---
description: A token that a reader saw in a clip, picture or pdf (#510) - what is searched, why it goes by the file's contents, what the partner's "not a real one" covers, and what is still not found
---
# A token seen in a file (#510)

Code: `seen_secrets`, `refuse_seen` and `answer_seen` in `backend/codaf/validation/package.py`, `_texts_read` and
`keep_not_real` in `record.py`, table `validation_not_real` (migration 215). Tests:
`tests/test_validation_seen_secrets_w13.py`.

- **Words are not the file.** Rewording a point or leaving it out hid the token in the manifest, and the clip that
  shows it was sent. Approve and send now stop on what the reader wrote, whatever became of the point.
- **It goes by the file's SHA-256, over all checks of the validation.** A new check copies a clip but only the answers
  that count, and a clip can be uploaded twice. Do not search only `snapshot.points` and `snapshot.observations`.
- **Also look at the time before a partner type is confirmed.** Files are read by then. The reason for the suggested type
  went to the chat agent unmasked until #562.
- **Every text of an answer is searched**, except where it is (`moments` gives the second, `page` the page), so a new
  field in the evidence is not missed.
- **The partner's word** covers one file, one second or page, and the kinds they were shown. Another kind at that
  place asks again. It is stored without the text, stays with the file in the next check, and can be taken back.
- **`partner_says_not_real` is in `manifest.json` only if there is one**, so a package that was approved before keeps
  its hash. The summary of `readable.py` (layout 2) says it, with words of its own for the kinds (`_LOOKS`).
- **The texts are on the snapshot of an open check** (`read_in_files`; since #525 from the first file on). So the page, the list and the chat
  agent all ask `has_open_place`, and none says "send it" while a place is open. The approval itself stays.
- **An approval can end because the app knows a new kind of token** and now hides it in the reader's words. Then
  `changes` has `hides_secret`, and the page says so.
- **The app cannot see for itself.** A token that no reader wrote down is not found: a clip that could not be read, a
  text cut at 500 characters, a page number that is only that of the first label. So the page still asks the partner
  to look.
- **An md or txt file is also read in full** at upload and at send. There the partner's word does not help: they can
  edit it.

# On the page

- **The box is at the top of the package** (`SeenSecrets.tsx`). Between the pages and Approve it pushed Approve off a
  phone's screen, and the partner heard of the stop only at the end.
- **A press right after a jump over the pages' frames is lost.** Chrome sends it to the sandboxed frame at its old
  place, and the page gets no event at all. Seen in the Chrome journey, which jumped 1,500 pixels and clicked at once.
  If "Show what changed" seems to do nothing there, log the pointer events before you suspect the page.
