---
description: Items that apply only because nobody answered their question (#455) - what they may and may not do to the score and the package, and where each rule is
---
# A question nobody answered (#455)

Code: `ItemResult.unanswered` in `backend/codaf/validation/status.py`, `_items` in `agent_state.py`. Since #567 no step
asks such a question and it stops no send (`three-things-issue-567.md`).

- **An unanswered question still counts as yes**, so no item is dropped. `unanswered` says that the item is here by
  assumption. Its status is still what the evidence says ("failed"), so **a new use of `failed` or `conflict` must
  look at `unanswered` too** before it says anything to or about the partner.
- **The package holds such an item with its
  own status** ("open"), counted in the score, and the question is missing from `facts`. The item's
  `unanswered` in the package names it, so that the reader need not compare `facts` with the checklist.
- **After a no, what spoke against the item is still under the item**, as `not_applicable` with its evidence, and older
  entries stay in `earlier_contradictions`. `compared.no_longer_counts` never looks at the answers: keep it so.
- **The renewal alert "no longer holds"** (`runner.py`) waits for the answer too: a yes starts a pass, which tells it.
  "Needs newer evidence" does not wait, because nothing else would say it.
- **A missing SQL warehouse holds nobody, from its first pause on.** That pause lasts up to 21 minutes, twice, and many
  partners cannot start one. No step names it. The package says it in the same words while the search pauses, runs again and ends: `runner.py` keeps the
  code during a try, or an approval would end with each one.

On the page (`ItemQuestion` in `QuestionSet.tsx`, `answerFirst` in `questions.ts`):

- **The row chooses nothing for the partner**, also when the description suggests a yes: it says where the word is.
- **Such an item is under "These may not apply"**, not with what something speaks against, with the question in the row and no way to clear it yet.
- **A choice that is not saved is shared by every form that shows its question (#480)**, by `unsaved` in
  `QuestionSet.tsx`: an open row and the list cannot hold different ones. Only the form it was made in saves it and asks
  for its reason, so neither form can turn off the other's button, or store a reason for another question.
- **`MissingProof` says before the approval** how many questions had no answer. The package names them at each item (`unanswered`, #487).
- **To see it:** `npm run dev:fake`, then `#validations/question?fake=validationWaits`, and open the full checklist.
