---
description: Questions from Databricks after a send (#451) - what a new check brings along and what it asks a model again, whose words a copied question is, and what to keep when a reader, a source or a way to open a check is added
---
# Questions from Databricks, and what a new check keeps (#451)

Code: `_start_again`, `_carry_answers` and `add_questions` in `backend/codaf/validation/record.py`, `asked_the_same` in
`compared.py`, `_answer_databricks` in `validation/next_step.py`. Tests: `tests/test_validation_questions_w13.py`.

## What a new check brings along
- **Every new check on the same checklist brings along the answers that count**, not only one for a question: those about files,
  the code and the logs, and the partner's own words. `from_check` in the evidence says which check gave each first.
- **"Check everything again" (`everything=true`) and the yearly date in an open check are one function**, `_ask_everything_again`. It takes
  nothing away, also nothing about files. It marks each answer `ask_again` and cancels the looks that were made or could not be. An answer
  stands until its new one is there, because the new look may not be possible (no warehouse, no access, no model).
- **The rule for all of this: what is known to speak against an item never goes away by itself.** Only a look that was made after it, or a
  source that is gone, ends it, and then it is listed. `World.known` in `tests/test_validation_order_w9.py` holds random orders to it.
  What each change does:
  - *The partner type:* the other checklist has other items, so nothing counts there. Going back brings back what the last check of that
    type found (`_bring_back`), or changing it twice would clear everything.
  - *The User-Agent, or the repository:* the old answers are about another source, so they stop counting and are listed with that reason.
    Going back to it makes them count again, or gives a new look.
  - *A removed file:* it is listed as withdrawn.
  - *The yearly check after a package was sent:* it starts from nothing, and a must-have that something spoke against could not be sent.
- **What the logs and the code said stands until they are looked at again**, as what it was. So a must-have that they speak
  against is not cleared by a new check alone. The logs are always searched again, and the newest commit is looked up: if it is
  the same one, no model is asked. Until then the commit under review is the earlier one (`Basis.commit_is_known`).
- **Nothing can be approved or sent before that new look** (`compared.unfinished`, the stop `still_checking`), in every check after
  the first. It counts once: a row that is done, failed for good, had no warehouse, or found no rows yet lets the partner go on, so a check that can never
  work locks nobody out. The package then says from which check the answer is, and that it was not compared again.
  But a must-have that the last look spoke against still stops them, as in the check before.
- **A search that ran and found no rows replaces what an earlier search said**, for or against, at once. The row goes on looking
  for a day, because logs come late (`NO_ROWS_YET`). The old contradiction is then in `earlier_contradictions` with "The logs were
  searched again and had no rows." A search that could not run replaces nothing.
- **An answer is copied with what it was asked with, translated** (`asked_the_same`). The copy of a clip has a new id, and a point
  of a withdrawn clip has none in the next check, so the hash changes although the partner changed nothing. Without this
  every item of that clip would be asked again. Points also keep their order, which is in that hash.
- **What was old stays old.** Changed words, a failed comparison and a new clip are asked about in the new check, as before.
- **A raised `READER_VERSION`, another model or an edited checklist:** a new check then asks again only what is not settled (nothing found,
  against, or only partly proven). What is proven stays, with the answer of the older reader. Who wants all of it asked by the
  newer one takes "Check everything again".
- **The yearly check always looks at everything.** A check with brought-along answers does not move its date: `mark_sent` counts
  from the oldest answer that counts in it, and never moves a date back. Two kinds hold no date back:
  answers about an item that does not apply, and those whose new look was tried in this check and could not be made (`tried_in_vain`).
  They still count, and the package says that they were not looked at again.
- **Known limits, left as they are:** the wait for a new look holds in every check after the first, also after a change of the partner
  type. A must-have that the code or the logs spoke against still stops the partner while the new look keeps failing; the ways out
  are a look that works, other code or another User-Agent. If the yearly date comes in an open check, answers that
  this check gave itself are not asked again. A look that was made once holds nobody up later, also when Check starts another.
  If the first package that is sent has answers from a check older than 11 months, its yearly date has passed already, so the yearly
  check opens at once. The alert `lapsed` is raised once for each check, so a second reason for it in the same check is not told.
- A new source of evidence comes along by itself, because `_carry_answers` takes what counts. If it changes without the partner, as
  the logs do, leave its copies out in `compared._answers`, and add its row to `unfinished`.

## In the package
- **`from_check` is there only when it is not this check.** So `changes` treats it, and `questions_copied_by_partner`, as a value: an
  update is not blamed when one comes or goes (`_SOMETIMES`).
- **On the pages** are the questions with their item and answer, "(from check N)", and one line when nothing was compared again. A
  package without any of these has the very pages of #450; a test pins them apart.

## The question
- **It is the partner's copy.** The app has no link to Databricks. Never write "Databricks asked": write "the question you copied
  in". In the package the field is `questions_copied_by_partner`, and it is left out when there is none, so that a package
  approved before it existed keeps its hash.
- **No reader gets the pasted text**, and the next step never repeats it, because the agent reads that. The agent gets it as `untrusted`.
- **It stays open until the partner answers it in words.** The app cannot know if a file answers it. It blocks nothing on the
  server; the step comes before the package.
- **It goes on to the next check until a package was sent with it**, whatever opens that check. It keeps the checklist it was
  asked about, so its item has a title after a change of type.
- **A question can be added while a check is open**, also to a yearly one: a page may not have heard of that one yet.

## On the page
- **`last_sent_check` says when a question can be copied in.** `sent_at` is only about the newest check, and a check that is open
  can be the one after a send too.
- **Without a change there is a package at once** in a new check, with its own number. Tests that expect a new check to start
  empty have to change something first. The fake drops the code's answers too, as if there was a newer commit.
- **What was pasted is kept in the tab until it is saved** (`useDraft`), also when the server refuses it.
- **A new step takes the focus only if the old control is gone.** It used to take it from any control in the box, so a send that
  was begun right after the approval stepped back when the step was read. It showed as an unstable Chrome test.
