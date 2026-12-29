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
  for this kind of evidence. The rest is asked again as before. Other spaces and line breaks count as small without a model.
- **Unsure, an error, 10 seconds without an answer, no access to the model, an unknown text: compared again.** Nothing
  waits or tries again for a verdict. The text is saved before the judge is asked.
- **A verdict is kept for its two texts, and the first one stays**, so saving again is no way to another answer. A text
  that differs by one more word is a new pair, and is asked about.
- **A changed moment of no clip is not covered.** Then everything it was asked with is compared again.
- **The verdict is not in the package.** The answer's `found_before_rewording` is, also after a big change that nobody
  compared again. It comes from the two texts alone, so a wrong verdict cannot hide it. It is left out when it is not so:
  a package approved before this keeps its hash. An approval ends with every change of the description, small or not.
- Answers from before migration 217 have no `said`: they are compared again once.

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
