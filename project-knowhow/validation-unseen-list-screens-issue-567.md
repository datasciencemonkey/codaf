---
description: The list "We did not see these in your demo" on the page (#567) - how the partner's own yes gets into the package on screen without a press, which digest a press sends, and how far down Approve is on a phone
---
# The list after the demo, on the page (#567)

Code: `UnseenList.tsx`, `NoAnswer.tsx`, `PackageDesk.tsx` and `changedBesides` in `PackageContents.tsx`, in `frontend/src/validation/`.
Tests: `unseenList.test.tsx` and the validation journey. The server's half: `unseen-list-issue-567.md`.

- **A yes makes the package on screen an old one, and the new one takes its place by itself.** That is honest only because the
  partner has just read each line of the change: `changedBesides` takes the new claim and status of those items out, and if
  anything else is different, the page says "Something changed" as for any other change. Until the new package is read,
  Approve says "Adding your answers".
- **The page notes what is said yes to before it saves,** because the stream can bring the new package before the answer does.
- **A press sends the list that the partner read,** its lines and its digest (`begun`), and not the one on screen. The lines
  follow the page, so one can come in the moment before the press: the server then refuses it. A new list counts as read once
  it was in sight for 0.4 s (`ON_ITS_WAY_MS`) with a note and "New" at its new lines, so that nobody has to press twice. The
  time runs only while the page is visible and starts again with each change. The same holds for a list in the reply to a yes.
- **The digest does not say who took a line out,** so the lines that are asked are compared too (another tab can change that).
- **A button that is off while busy loses the focus,** in Chrome to the page itself. After a refusal it gets it back, and a key
  that is held down presses nothing.
- **A list in a newly drawn step is read anew.** When files are compared again the page leaves the review step and comes back.
- **A lost reply is not a "no".** With no answer (status 0 or 5xx) and the lines gone, the page says that it may have been saved.
- **`changedBesides` knows what a yes does to a status:** open and unclear become claimed, and nothing else moves (`status.py`).
- **A press names every line,** also those that were left out before and are not drawn.
- **Approve on a phone:** all but the list stays within two screens (1688 px). A line is about 70 px. With the words of
  2026-12-29, Approve ends at 1385 px with 4 lines, 1575 with 7, 2001 with 12, 3033 with 28 and 3935 with 42.
- **No list does not mean that everything was seen.** The page never says so. The reason is in the package's
  summary under "Not compared by the app", so no other panel repeats it.
- **On the real server the list is empty in a test whose readers give no usable answer,** because nobody looked. The journey
  stores the readers' answers itself, all but `_NOT_SHOWN`.
