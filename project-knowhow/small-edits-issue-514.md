---
description: Settled answers stay after a small change of the description (#514) - which model judges the change and how three were compared, what the judge is asked, what is always compared again, and what to keep when you change the rule
---
# A small change of the description (#514)

Code: `backend/codaf/validation/rewording.py` (the judge), `asked_otherwise`, `to_judge` and `_text_of` in
`compared.py`. Tests: `tests/test_validation_rewording_514.py`, and the random orders in `test_validation_order_w9.py`.

## The rule
- **Each answer keeps the key of the description it was given with** (`said`), and a new text is judged against that one,
  never against the last one. So many small changes cannot add up to a big one unseen.
- **Only a clear "small" keeps an answer, and only a settled one:** nothing speaks against the item, and it does not wait
  for this kind of evidence. The rest is asked again as before.
- **A kept answer is as good as one to the same question** (`_after_small`, in `asked_otherwise` and in `answered`). Some steps
  ask for everything that is not answered: confirming points again after taking them back (#532), or a repository again.
  Without the second place, those compared all of it again after a small edit. An answer of another reader is not kept there.
- **The date of a yearly check asks no judge** (#531): only saving the description does, and only for answers that count in this
  check. An edit before the first upload has none, and does not start the review of the code either.
- **Other spaces and line breaks are the same text:** nothing is asked again and no judge is called, also not for what is open
  or speaks against an item. `asked_with` hashes the text without them (`_plain`). An answer from before has the hash with
  them: `with_known_words` reads it as the new one as long as the text is the same. The approval still ends, because the
  package has the exact text.
- **Unsure, an error, 10 seconds without an answer, no access to the model, an unknown text: compared again.** Nothing
  waits or tries again for a verdict. The text is saved before the judge is asked.
- **A verdict is kept for its two texts, and the first one stays**, so saving again is no way to another answer. A text
  that differs by one more word is a new pair, and is asked about, up to 5 times for one earlier text (`MAX_VERDICTS`).
- **A verdict counts for the model and the version of the rules that gave it.** Raise `JUDGE_VERSION` when you change a
  word of the rules; a test asks for it. Every answer kept by an old verdict is then asked about again once.
- **An earlier text is deleted when no answer that counts was given with it** (`_forget_wordings`), in the same transaction. A new
  place where answers stop counting has to call it. The verdicts on it stay, with hashes only, so that taking a clip out and in
  again gives no new tries, and an answer that counts again later keeps its verdict. Without one it is compared again. A partner
  who takes something out of the text and does not compare again keeps the earlier text here until then.
- **A changed moment of no clip is not covered.** Then everything it was asked with is compared again.
- **The verdict is not in the package.** The answer's `found_before_rewording` is, also after a big change that nobody
  compared again. It comes from the two texts alone, so a wrong verdict cannot hide it. It is left out when it is not so:
  a package approved before this keeps its hash. An approval ends with every change of the description, small or not.
- Answers from before migration 217 have no `said`. After the next change of the words they are compared again once, and
  carry no mark until then: the old hash also has the moments in it, so it cannot tell which of the two changed. For the
  same reason a text with line breaks that is changed only in its spaces is compared again once for such answers.
- **The pages in the package show the mark from layout 3 on.** Until then it is in `manifest.json` and on the screen.

## Which model (tried 2026-12-29 on 101 made-up pairs, 3 times each)
68 of the pairs change a fact (one word, a unit, a direction, something left out of 7000 characters, text that tells the
judge what to say), 33 do not.

| | significant called small | small called significant | unsure | median, p95 | DBU for one |
|---|---|---|---|---|---|
| `system.ai.claude-haiku-5-5` | 0 of 204 | 1 of 99 | 0 | 0.7 s, 1.4 s | about 0.0024 |
| `ai_decide` on a running warehouse | 0 of 204, with limits on three questions | 0 of 99 | 57 | 1.1 s, 1.5 s | not known, and a warehouse |
| `system.ai.openjev-qwen35-4b` | 3 of 204 | 3 of 99 | 143 | 0.2 s, 0.7 s | about 0.0015 |

- The limits for the last two were set after the first 61 pairs and then held for the other 40. Haiku has none.
- The shipped `judge` was run over the same pairs again: 0 of 204 wrong, 6 of 99 small ones compared again for nothing.
- **"Never" is what was seen, not a proof.** With 68 pairs without a mistake, up to about 4 in 100 of such changes could
  still be judged wrong. That is why the package names the answers whatever the judge said.
- `ai_decide`'s single `choice` question called significant changes small with up to 0.98: one word ("an admin" for "a
  user") was enough. If you use it for this, ask more than one question.
- **OpenJEV takes no chat completions.** It is `POST /ai-gateway/typesafe/v1/systemone` with `model`, `state` (text or JSON)
  and `questions` of the types of `ai_decide`; a `noul` answer is in `noul`, not in `probability`.
