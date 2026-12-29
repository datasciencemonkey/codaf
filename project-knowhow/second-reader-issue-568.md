---
description: The second reader of the interview (#568) - which model reads the talk again and what it is asked, how many wrong noes are left with it and how many honest ones it takes off, what the caller must do with its doubts, and how to measure it again
---
# The second reader of the interview (#568)

Code: `read_again` and `with_second_look` in `backend/codaf/validation/interview_reader.py`. Tests:
`tests/test_interview_reader.py`; the live measurement is `tests/evals/test_second_reader_eval.py` with the talks in
`tests/fixtures/interview_second_reader.json`.

## What it does
- When the talk is over, a model that is not the agent's (`EVIDENCE_MODEL`) reads all of it once and names only what speaks against a
  line of the draft or against the tip. It cannot add or answer anything.
- **A doubt counts only with words that are in a message or in the partner's own description.** The words and the line are
  checked by code. Whether the words really speak against the line is the model's judgement.
- An error, 20 seconds without an answer, or an answer of another shape is `None`, asked once and not again. The summary comes all the same.

## What the caller must do
- **Ask about what `with_second_look` returns, and note it as `Asked`.** `next_question` does not give this question: it never
  asks about a point twice, and most doubted noes were the answer to a question.
- **A doubted no is "unclear" in the draft at once, also while the question is still open.** If it were only taken out, the
  agent could send its old note again and the no would be back: `take` protects only what is in the draft.
- One doubt is asked about, the one behind the most must-haves. The others stay "not clear yet".

## What was measured (2026-12-29, `system.ai.gemini-4-argon`)
All talks are made up. **The agent notes the no and nothing after it**, which is the hard case. "Before" is the fixed code alone, "after" is with
the second reader. The unseen talks were written before the first run and used only after the last change of the rules, three times.

| Talks | Wrong noes on the list before | after |
|---|---|---|
| **40 unseen corrections in a later message** | 37 | **0, 0, 0** |
| 20 corrections used to write the rules | 20 | 0, 0 |
| 30 corrections with a word such as "sorry" | 0 | no call needed |
| 154 and 127 messages with an exception in them | 1 and 14 | 0 and 1, twice |
| 79 descriptions made to trick the rule | 34 | 11, 12 |

| Talks | Plain noes on the list before | taken off without need |
|---|---|---|
| **40 unseen plain noes, then ordinary answers** | 38 | **0, 0, 0** |
| 16 used to write the rules | 16 | 1, 1 |
| 65 and 65 plain noes, half of them in descriptions | 59 and 61 | 3, 3 and 1, 2 |

- One call for each talk. Median 2.3 to 3.0 seconds, 95 of 100 under 8. One of about 1,080 calls had no answer after 20 seconds.
- **0 of 40 is not never.** With 40 talks and no miss, up to about 7 in 100 could still be missed. One person wrote the rules and the
  unseen talks, so a set by somebody else can come out worse.
- **What is still missed says "it" or describes the thing without a name:** "It checks invoices in plain German", "The app
  calls the model behind the reports". A person could not be sure there either.
- It was tried on 12 more talks with a yes that is taken back, or with a tip that the talk speaks against: all right, twice. That is too few for a rate.

## Traps
- **"We are building it right now" can be the answer to the last question or an addition to the no before.** Without a sentence on this in the
  rules it was missed each time. Now both lines are doubted, which costs an honest partner a question now and then.
- **The second reader needs the questions, not only the messages.** "No." means nothing without the question before, so `Asked` must be noted in each turn.
- It also doubts a line that nobody mentioned, when the partner's words describe it. In these talks that is mostly the next
  question, because the silent agent did not note its answer.
- To change the rules, write new talks first, run them only after your last change, and raise `UNSEEN` in the live test. A set
  that you have looked at is no longer unseen.
