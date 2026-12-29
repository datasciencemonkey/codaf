---
description: The next step (#511) - where a refused first file is said, how the page keeps what is not saved when the check moves on by itself, and what a new form or a new wait has to do for it
---
# The next step (#511)

- **`next_step.text` never has a file's name.** The agent reads it, and a name can say anything. The name and the
  reason are in `refused_file`; `refusedWords` in `words.ts` makes the line for the step, the list and the chat's card.
- **What is not saved is never out of sight without a line that names it** (`unsaved.ts`, `UnsavedLine.tsx`). A form that has
  something keeps its stage on screen. The full checklist is in no stage (#567), so its forms go only when it is hidden. What has no form on screen is named under the stages,
  above the step and so above Approve, until it is saved or given up.
- **A new form with a text uses `useDraft` with a `Place`**: where it can be written on. The form there calls `useArrive`, or "Go to it" leads nowhere.
  Null as the place is only for what is no loss. `useUnsaved` alone is for fields that nobody keeps; `useKept` for what the tab only remembers.
- **A form that opens takes its text over**, before the page is drawn, so the line and the form are never there together. That is why these are
  layout effects.
- **A reload runs no clean-up**, so `pagehide` writes what is in the forms to the list, and a form that opens with a kept text counts as touched.
- **After a save that the line led to, the page goes back to the step**, once nothing else is unsaved. Only while the focus is free (`focusIsFree`): whoever
  went on to another field or button, also the chat, stays there.
- **A text cannot hold the stage without a form.** The first version did, and the page then stayed at the old stage for good, also after a send.
- **A yes or no goes on in the next form with its question**, with its reason, when its form goes without a save. "Skip these" gives it up. It lasts
  as long as the page; a text lasts as long as the tab.
- **After a send nothing can be written**, so the line has no way back then, and says that it is not in the package.
- **The page can hear of a save before the reply to it**, from the signal, and the step then goes while its form still waits. Such a text is on the
  list, but not named, until every write is answered (`whileSaving`); `clear` takes it off. The journey failed one time in six on this.
