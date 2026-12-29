---
description: The validation screens when only three things are needed (#567) - why the full checklist is in no stage, what the page says about the partner's word, which promise about code is on the page and where it is true, and how to keep Approve near on a phone
---
# Three things on the screens (#567)

Code: `FullChecklist.tsx`, `Score` in `parts.tsx`, `ONLY_READ` in `Item.tsx`, all in
`frontend/src/validation/`. Tests: `threeThings.test.ts`, `screens.test.tsx`. The server's half: `three-things-issue-567.md`.

- **The full checklist is under the stages and in none.** A check moves the stage away and back within seconds, and a row that
  was open in a stage closed with it. The checklist keeps its own `open` state in `ValidationPage`.
- **Nothing in it is Lava, and no step leads there.** Two things do: its link, and "Answer it" above Approve.
- **No words may read as a stop.** `threeThings.test.ts` looks through the sources for the ones that did. `STOP` has only what
  still holds a send; an older server can name others, and `Stops` leaves those out.
- **The sentence at the code form is a promise.** The first draft said "stays in your workspace", which is not true: the
  workspace's AI gateway gets up to 400,000 characters for the model, and a public repository is on GitHub anyway. What is
  true: the reader has no tool that writes, the copy is deleted after the look, up to 20 quoted lines for each finding stay in
  the app's database, and the package has only the commit. Check those four again before you change a word or the reader.
- **An answer given while the package is on screen makes it an older one.** So after each save the page shows "Show what changed"
  in place of Approve. In a test, press it and wait for Approve, or the button that you look for is not there.
  That notice is far above the checklist, so each place that saves something there says "Your package above changed. Go to it."
  (`OlderPackage.tsx`), until the new package is on screen.
- **A sentence can ask for more without a word like "must".** "Proven with your code. You do that after the upload." did.
  `threeThings.test.ts` looks for such words in the screens' source, and `whatToRecord.test.tsx` for code and logs in the step itself.
- **Approve within two screens of a phone:** the journey measures it with every line that can stand above it, and with the
  longest words that the server has for the review step. A new line there has to take the place of another one. Only the list
  of what the demo did not show is not counted (`validation-unseen-list-screens-issue-567.md`).
- **The fake's points and files are shared between its validations.** Replace one in a test and never change it, or the next test starts in another step.
