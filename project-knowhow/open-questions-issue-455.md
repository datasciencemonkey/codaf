---
description: Items that apply only because nobody answered their question (#455) - what they may and may not do to the step, the send, the score and the package, and where each rule is
---
# A question nobody answered (#455)

Code: `ItemResult.unanswered` and `can_send` in `backend/codaf/validation/status.py`, `_ask` and `_about` in
`validation/next_step.py`, `_items` in `agent_state.py`.

- **An unanswered question still counts as yes**, so no item is dropped. `unanswered` says that the item is here by
  assumption. Its status is still what the evidence says ("failed"), so **a new use of `failed` or `conflict` must
  look at `unanswered` too** before it says anything to or about the partner.
- **Such an item stops a send as `question_unanswered`**, never as `must_pass_failed` or `must_pass_conflict`.
  Once the answer is yes, the old rules apply. After a no, the item is `not_applicable`.
- **The step asks one question, and only when it matters now**: something speaks against its item, or its item is the
  next one to show. It comes before "your words changed, check again", because a no can save that check.
- **An item that is only not shown never asks once the score is enough.** The package then holds the item with its
  own status ("open"), counted in the score, and the question is missing from `facts`. The item's
  `unanswered` in the package names it, so that the reader need not compare `facts` with the checklist.
- **A package never holds evidence against an assumed must-have.** Only must-haves have a question and proof today.
  A checklist with such an item that is no must-have could be sent without the answer.
- **After a no, what spoke against the item is still under the item**, as `not_applicable` with its evidence, and older
  entries stay in `earlier_contradictions`. `compared.no_longer_counts` never looks at the answers: keep it so.
- **The renewal alert "no longer holds"** (`runner.py`) waits for the answer too: a yes starts a pass, which tells it.
  "Needs newer evidence" does not wait, because with enough points the step never asks, and nothing else would say it.
- **A failed or paused check never keeps the question back (#480)**, but only the question of the next item to show is
  asked. Asking every open one first would put up to 26 of them before "Check again".
- **Two tries in a row that failed are enough (`_given_up`).** After that the step asks to show the item another way, or
  says what can help when every way failed. Without this, a check that can never work held the partner for ever.
- **A missing SQL warehouse holds nobody, from its first pause on.** That pause lasts up to 21 minutes, twice, and many
  partners cannot start one. The step for an item the logs could show, and the review step, say that the logs were not
  searched. The package says it in the same words while the search pauses, runs again and ends: `runner.py` keeps the
  code during a try, or an approval would end with each one.

On the page (`ItemQuestion` in `QuestionSet.tsx`, `answerFirst` in `questions.ts`):

- **The step chooses nothing for the partner**, also when the description suggests a yes: it says where the word is.
- **A question is once on the page.** `QuestionsPanel` leaves out the one in the step, also from a group with unsaved
  choices: saved later, such a choice would replace the answer given in the step.
- **Other such items are under "Answer first"**, not "Fix first", with the question in the row and no way to clear them yet.
- **A choice that is not saved is shared by every form that shows its question (#480)**, by `unsaved` in
  `QuestionSet.tsx`: an open row and the list cannot hold different ones. Only the form it was made in saves it and asks
  for its reason, so neither form can turn off the other's button, or store a reason for another question.
- **Under "Answer first", only a must-have stops a send.** A sentence about sending has to say so.
- **`PackageDesk` says before the approval** how many questions had no answer. The package names them at each item (`unanswered`, #487).
- **To see it:** `npm run dev:fake`, then `#validations/question?fake=validationWaits`. A fake validation that is stuck on
  an item with a question needs that answer in its `facts`, or the step asks for it.
