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
- **`ThisCheck` is there while a check after a send is open** (`last_sent_check` set, `cycle.is_open`), on Review and Send. It says why
  ("A new check, to answer the question you copied in from Databricks. Check 1 was sent and stays as it is."), each question with
  "No answer yet." or "Your answer is in." and its button, and what comes next in order: read, approve, send, tell the partner
  contact. Those are the words of the step after a send, so the list never names someone else.
- **It takes the place of "Before anything is sent"** and keeps its stops while nothing is to approve, but not "still being looked
  at" during a wait: the step says that, and the owner read it as a problem. While the package is on screen it sits below it, so
  Approve stays near on a phone (#512).
- **A question is said once** (`lighter.test.tsx`; the Chrome journey's package opens its changed part): while the full checklist
  or the package is on screen, the panel says only whether the answers are in, and where. Its words are in the panel only during a
  wait with the checklist closed. A copied-in question opens that checklist, so the panel starts without them.
- **"Answer it" goes to the answer the way the unsaved line does** (`goTo` with `placeKey`), so a text typed there before is kept and
  the page goes back to the step once it is saved.
- **The wait says that nothing is needed**, "You don't need to do anything for it.", unless it is paused: then the server's words
  say it already.
- **The fake says the server's words for a new check**, `AGAIN` in `validations.fake.ts`; `serverWords.test.ts` finds them in
  `next_step.py`. Tests that wait for the plain words in a check after the first wait for these.
- **Pictures of the wait:** the Chrome journey holds the search of the logs with `_Readers.logs` (set by default).
