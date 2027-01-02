---
description: The check after a send (#464) - what starts a comparison in it and what does not, why its wait says "again before you can approve the package", and which words a step may not have
---
# The check after a send, and its wait (#464)

Tests: `test_the_wait_of_a_new_check_says_why_it_compares_again` in `tests/test_validation_questions_w13.py`; on the page,
"a check after a send (#464)" in `frontend/src/validation/copied.test.tsx` and `_answer_what_databricks_asked` in the Chrome journey.

## What the owner saw
- A question copied in after a send opens check 2. It owes a new look at the logs and the code (`compared.unfinished`), so the
  step was "Your evidence is being compared with the checklist. 0 of 9 items done." with nothing about why, and the Review
  stage showed only that. It took about 2.5 minutes live.

## What starts a comparison, and what does not
- **An answer to a copied question starts nothing** (`answer_question` creates no work), and neither does the partner's word for
  an item (`add_claim`, `claim_all`). Never write that the app compares again *because of* one of them.
- **What does:** a new check (`cycle_copied`), a press on Check (`check`), a file, a changed answer to a yes/no question
  (`items_count_again`), the type, the User-Agent and the repository. The work rows do not keep which event made them.
- **So the wait says why only where the record knows it:** while `compared.unfinished` owes a look, the words are
  "Your evidence is being compared with the checklist again before you can approve the package." (`next_step._comparing`).
  After that look, a comparison from Check or a change has the first check's words.
- **Never what opened a check.** The yearly date in an open check after a send owes the same look (`open_renewal` asks
  everything again there), so "as in every new check" was false in it. Every check after the first has origin `resubmit`,
  whether a question or "Start a new check" opened it.

## Words a step may not have
- **Never "code", "repository", "logs", "warehouse" or "prove" in a step** (#567): `World.offered` in
  `tests/test_validation_order_w9.py` fails on them in any state its random orders reach, and `test_no_step_asks_for_code_logs_or_an_item`
  on the constants. The look that a new check owes is at the logs and the code, so the step calls it "your evidence".

## On the page
- **`ThisCheck` is there while a check after a send is open** (`last_sent_check` set, `cycle.is_open`), on Review and Send. It says
  what is in the check, never what opened it: "This check has the question you copied in from Databricks. Check 1 was sent and
  stays as it is." (without a question only the second sentence). A question can be copied into a check that "Start a new check"
  opened, and the record cannot tell the two apart. Then each question, and what comes next in order: read, approve, send, tell the
  partner contact. Those are the words of the step after a send, so the list never names someone else.
- **It takes the place of "Before anything is sent"** and keeps its stops while nothing is to approve, but not "still being looked
  at" during a wait: the step says that, and the owner read it as a problem. While the package is on screen it sits below it, so
  Approve stays near on a phone (#512).
- **Each fact is said once, whatever the words** (#512, #443). "Has no answer" is said at the review by the step and by the line
  above Approve, so there a row of the panel has only its "Answer it". Its words are in the package then, so the row names its
  item. While the full checklist is open, the panel only says where the questions are. `lighter.test.tsx` counts the fact in all
  of its phrasings ("no answer", "not answered", "without an answer", "did not answer") in the wait, at the review and once
  approved. A check by one sentence missed it: the panel said it in other words. A button is for one question: never "Answer them"
  for one.
- **"Answer it" opens the answer the way the unsaved line does** (`placeKey`, so a text typed there before is back), but without
  the line's way back to the step. After the save the question's row has the focus on its "Saved." line: before, the form took
  the focus with it to the page's body.
- **Every wait says that nothing is needed**, "You don't need to do anything for it.", unless it is paused: then the server's
  words say it already.
- **The fake says the server's words for a check after the first**, `AGAIN` in `validations.fake.ts`; `serverWords.test.ts` finds
  them in `next_step.py`. Tests that wait for the plain words in such a check wait for these.
- **Pictures:** the Chrome journey holds the search of the logs with `_Readers.logs` (set by default) for `379-round-running-*`;
  `379-round-answered-*` and `379-round-three-*` follow.
