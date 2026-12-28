---
description: Questions from Databricks after a send (#451) - what a new check brings along and what it asks a model again, whose words a copied question is, and what to keep when a reader, a source or a way to open a check is added
---
# Questions from Databricks, and what a new check keeps (#451)

Code: `_start_again`, `_carry_answers` and `add_questions` in `backend/codaf/validation/record.py`, `asked_the_same` in
`compared.py`, `_answer_databricks` in `api/validations.py`. Tests: `tests/test_validation_questions_w13.py`.

## What a new check brings along
- **Every new check on the same checklist brings the answers along**, not only one for a question: those about files, about the
  code, and the partner's own words. `from_check` in the evidence says which check gave each first. A new partner type and the
  yearly check bring none.
- **An answer is copied with what it was asked with, translated** (`asked_the_same`). The copy of a clip has a new id, and a point
  of a withdrawn clip has none in the next check, so the hash changes although the partner changed nothing. Without this
  every item of that clip would be asked again. Points also keep their order, which is in that hash.
- **What was old stays old.** So changed words, a failed comparison and a new clip are asked about in the new check, as before.
- **The code's answers count once its newest commit turns out to be the same one.** Until it is looked up they are neither
  evidence nor "code that is no longer under review".
- **The logs are not brought along.** They change by themselves, and searching them again costs no model call. So a new check
  can have a lower score until that search is done, or for good if the product did nothing in the last 14 days.
- **`earlier_contradictions` names the check that found it**, also for an answer that was brought along.
- A new source of evidence must be sorted into one of these in `_carry_answers`; without that it is not brought along.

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
