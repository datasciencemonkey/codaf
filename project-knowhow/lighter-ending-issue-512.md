---
description: The lighter end of a validation (#512) - what may be folded before an approval, how to measure it, and what to check when you add a line or a part to the package on screen
---
# Say things once (#512)

- **A fold needs a line that names what is in it.** Before the approval a partner must see what changed, what is missing, what spoke
  against an item, what was reworded or left out, and the copied questions. Each has its own line with a number, or is open. A new part of that
  kind gets a line too; anything else goes into `REST` in `PackageContents.tsx`, which opens by itself when it changed.
- **Two screens on a phone is a tested limit** (`_within_two_screens` in the Chrome journey), with evidence that was not compared *and* must-haves without
  proof *and* open questions. There is little room left in that case: a new line there has to take the place of another.
- **`lighter.test.tsx` fails when a sentence is on a page twice.** It reads what is visible: not what is in a closed fold.
- **The Chrome journey walks only the desktop size in CI.** Something about a phone has to set the size itself, or it is only checked in the
  screenshot run (`CODAF_CUJ_SCREENSHOT_DIR`).
- **A press in the moment of a scroll can land in the page's frame**, in a scripted run: the frame then has the focus and Approve was not pressed. It shows
  when the page got shorter or longer. The journey scrolls, waits 300 ms and then presses. `_presses_reach_approve` proves the case without a scroll.
