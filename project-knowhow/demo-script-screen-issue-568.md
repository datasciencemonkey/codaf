---
description: The demo script on the page (#568) - when it is read, how long "New plan" is news, what stands there without a script, and which button promises one
---
# The demo script on the page (#568)

Code: `PlanView.tsx` and `usePlan.ts` in `frontend/src/validation/`; the fake server's side in `recordingPlan.fake.ts`. How the script
is made and checked: [`recording-plan-issue-568.md`](recording-plan-issue-568.md).

- **The page writes no sentence for the camera.** A new checklist item needs its words in `film/` on the server and nothing here.
- **The script is kept together with the answers it was read for** (`madeFrom`). With other answers on the page it is gone at once, so
  nobody records by an old one while the new one is on its way. It is read once for each set of answers, not at every signal of a
  running check; after a failed read the next signal tries again. If the script ever depends on more than the type and the answers,
  that has to go into `madeFrom`.
- **The box for the recording is above the script and does not know it.** A slow, failed or missing script changes nothing there. The
  line on the export size and on passwords is in that box, for every clip.
- **"New plan: …" is news until it was in sight once.** The server says it for as long as that plan is the newest, also a year later.
  The page keeps the plan's number in `localStorage`, and no words. The line never goes while somebody looks at it; the next visit
  has only the number, and that is what a copied plan is compared with. It is above the fold once a demo is there.
- **No type:** the way to the card, and no word of a fault. **A script that cannot be trusted:** one sentence, and the full checklist
  opens by itself without moving anybody. Whoever hides it keeps it hidden.
- **"See the full checklist" is on the page once.** While the step has it, the row under the stages is left out, until it was used.
- **More open than the three that are named** is said right under the title and not at the end: somebody who stops reading at the clips
  would record too little. The numbers there are the three and `more_open`, and their must-haves and `more_must`, together.
- **`ACCEPT` promises a script, `ACCEPT_TEXTS` does not.** A name, the description and the User-Agent make no other script.
- **After a press on the card the focus moves only with `mayMove`:** when it is on nothing or still on the card. There are three such
  places: after a save, after a refusal and after the press.
- **What the demo shows already stays in the script.** So the fold after an upload says that it need not be recorded again.
