---
description: One yes to what the demo did not show (#567) - what is on the list and when it is empty, how a line that was left out is stored, why its words are not the checklist's titles, and what a demo has to show for 60
---
# The list "We did not see these in your demo" (#567)

Code: `unseen`, `left_out` and `claim_all` in `backend/codaf/validation/record.py`, the text in `unseen_words.py`. Tests:
`tests/test_unseen_list.py`, over the real routes and the real runner.

- **The list is worked out on each read, and a press names every line of it.** `listed` and `left_out` together have to be the
  list as it is now, or nothing is stored (`draft_changed`). So a page never sends only what changed.
- **A press sends back `unseen_digest`,** of the ids and words in order, because an update of the app can change a sentence
  while the page is open. It is the one of the view that the list was drawn from, not of a newer view.
- **It is empty until every file was compared,** also while a look is paused, because a line could be shown a minute later. A look
  that failed for good is over. If nothing at all was compared with a demo, there is no list: nobody looked.
  Then `not_compared` has a row with a `file_id` and the reason, and at the review the next step says to wait or to check
  again. An empty list never means that everything was seen.
- **An item under a question without an answer is not on it,** because it may not apply. The score has it all the same, so a
  Connected partner who answers none of the 26 questions stays far below 60, whatever they say yes to.
- **Ask for the claim, not for `by_word`,** to know if the partner said yes: `by_word` is false where a word earns nothing.
- **A line that was left out is a row of source `partner` that is `unusable`.** Such a row counts nowhere: not for a status, the
  score, the package or an approval. `not_found` would make the item "unclear" and break the package. The row keeps the
  contents of the demos that were there, so only a demo that is new makes it a question again. A new check takes it
  along like a yes; "Check everything again" and the yearly check ask again. It counts only while it is the last thing the
  partner said about the item: a yes that was given and taken back later makes it a question again.
- **The words are what the partner says yes to, and the claim quotes them.** So a line is a sentence that a yes fits, and it names
  each part of the item's question: a partner who says yes to less would get the points for what they never confirmed. Two
  items are about the time after the send, and say "You will". The words are found by the title, or by the id where one title
  stands for two questions. A new title shows as it is, and a test fails when a title or a question changed.
- **With yes to all of the rest, 60 needs a fifth of the weight to be shown.** That is the diagram and one to three must-haves
  for a usual product (the docstring of `test_reaches_60_through_the_real_routes` names them), and
  more for a product with yes to more questions.
