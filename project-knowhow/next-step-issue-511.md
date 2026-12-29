---
description: The next step (#511) - where a refused first file is said, how the page keeps what is not saved when the check moves on by itself, and what a new form or a new wait has to do for it
---
# The next step (#511)

- **`next_step.text` never has a file's name.** The agent reads it, and a name can say anything. The name and the
  reason are in `refused_file`; `refusedWords` in `words.ts` makes the line for the step, the list and the chat's card.
- **What is not saved is in `unsaved.ts`.** A form with a text uses `useDraft`, one with other fields `useUnsaved`. A new form
  without either is lost when the stage changes by itself. `useKept` is for what this tab only remembers.
- **The stage stays, the step does not.** `Body` keeps the stage on screen while something is not saved, and lets go as soon as
  nothing is. A form inside the step goes with it, so its text is kept under a name, and a yes or no goes on in the next form
  with that question, first under Prove, together with its reason. A form *below* that closes still drops its choice (#480).
- **A save that itself moves the page on** ends the hold in the same moment: `drop` and `clear` run right after the write.
- **Left as it is:** a row of the checklist that moves to another group while it is open closes, and with it a yes or no that
  was chosen in it. A text typed there is kept.
