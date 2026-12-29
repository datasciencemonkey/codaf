---
description: The lighter end of a validation (#512) - what may be folded before an approval, how to measure it, and what to check when you add a line or a part to the package on screen
---
# Say things once (#512)

- **A fold needs a line that names what is in it.** Before the approval a partner must see what changed, what is missing, what spoke
  against an item, what was reworded or left out, and the copied questions. The server's summary (#508) names nearly all of it, so with a summary
  every part is in one fold under it, whose line has the rest: reworded points and what rests on the partner's word. A package without a summary
  (`summed` is false) has a line for each part. What the summary does not name needs its place on that line.
- **A closed row of the summary cuts words, and never changes or counts them.** The number beside a sentence is the length of the list that the server
  put under it. All words stay in the DOM in the server's order, because the journey compares them with the page in the package.
- **Two screens on a phone is a tested limit** (`_within_two_screens` in the Chrome journey), with evidence that was not compared *and* must-haves without
  proof *and* open questions *and* an unsaved text *and* an answered token, folded: about 1640 of 1688 px. A new line there has to take the place of
  another. While a place with a token is open Approve is off, and then the box and its button have to be in the first screen.
- **The token box folds only for somebody who comes to it answered.** Folding under the person who just answered would take "Take that back" from under
  the keyboard. In that moment Approve ends about 150 px lower.
- **`lighter.test.tsx` fails when a sentence is on a page twice.** It reads what is visible: not what is in a closed fold.
- **The Chrome journey walks only the desktop size in CI.** Something about a phone has to set the size itself, or it is only checked in the
  screenshot run (`CODAF_CUJ_SCREENSHOT_DIR`).
- **The frame with a page takes no pointer and no focus.** A press in the moment of a scroll lands in a frame that was there before, and Approve was
  not pressed. No wait in the journey hides that. The page is read in its sheet.
