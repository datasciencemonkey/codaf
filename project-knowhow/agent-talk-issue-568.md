---
description: The agent's side of the interview (#568) - how a message gets to the validation on the page, what the agent's one writing tool may do, when the second reader runs and what it decides, how to change the words of the talk, and what live talks showed
---
# The agent's side of the interview (#568)

Code: `interview_tool.py` (`listen`, `told`, `build_note_tool`), the hook in `part.py`, the words in `prompt.py` ("The first
talk"), all in `backend/codaf/validation/`. Tests: `tests/test_interview_tool.py`.

## One turn
1. The page sends `validation_id` with the message (`TurnRequest`). Without it, or for somebody else's, no talk is open.
2. `turn_context` keeps the message first (`listen`), then reads the state. So it stays when the model fails. The same text
   sent again after a failure is the same message, or it would count as a question.
3. The model gets `first_talk` in its state, and the skill of the partner type **in the description of `note_product`**. The state is
   marked as data that nobody follows, so advice does not belong there. A type that is found in this turn brings its skill in the next.
4. `note_product` writes the draft and says what to ask, or `finish`. It can be called again in the same turn: one turn is one
   question, and it stays while it is open.

`talking` and `ready` keep every message. After the press (`confirmed`) only a turn that notes something keeps its message, and only the
change is drafted. A validation without a talk starts none.

## The end, and the second reader
- With nothing left to ask, or after six questions, the second reader reads all of it once. Then the card is `ready`,
  **also when its one question is still open**: what is doubted is "not clear yet" on it, which is true if the partner leaves now.
- `second_look` says `done` or `not_run`. `with_second_look` cannot tell you: it gives the same for no doubts and no answer.
- **The reader alone decides what a later message takes back.** `take` opens no no while it is still to come. With no answer
  from it, `taken_back` does what fixed words did in each turn before, with the same result in all 756 talks of the fixture.
- After it (`late=True`) nobody reads again, so a no opens when the thing is named in another way.
- **A second call in the same turn takes no answers after the reader ran.** The message is still the newest, so the same old note would
  undo the doubt.
- What was chosen on the card is never doubted. A card that changed or was accepted while the reader ran stays as it is.

## Traps
- **Quotes are looked for in a thread, with no row locked** (`_change`). If the card changed meanwhile it starts again, three times.
- **The tip has to be asked for.** The model forgot it in the first live talks. Without one the tool asks once more before the end. A
  tip that comes after the second reader is not kept, because nobody checks it.
- **An example in the tool's words lands in the talk.** "Acme_Sync/1.2" was said to a product with another name. It is now made from the
  product's own name.
- "Note only what they plainly said" made the talk longer: two talks out of four had more questions, one asked twice. "Also when it plainly follows" is better.
- For a point that lacks only a yes or no, a question like "it never does this, is that right?" gets "That's right", which is no
  usable no. Ask so that "No" is the answer.

## What was measured (2026-12-29, all talks made up)
The second reader with the simpler rule, at least two runs each:

| Talks | on the list before it | after it |
|---|---|---|
| 40 unseen corrections | 39 | 0, 0 |
| 60 corrections by the reviewer | 53 | 0, 0 |
| 30 corrections with a word such as "sorry" | 30 | 1 in all 5 runs, the same |
| 20 corrections used to write the rules | 20 | 0 in 5 of 6 runs, 1 when a call had no answer |
| 40 unseen plain noes | 39 | 39, 39 |
| 60 plain noes by the reviewer | 53 (49 with the old rule) | 51, 52 |
| 65 and 65 plain noes | 59, 61 | 57 and 60, both runs |

- The one of 30: "No." to Genie, then "Maybe. I'd have to ask the team." to the question about Lakebase. A person reads that as the answer about Lakebase.
- Four partners with the real agent: 1 to 5 questions, 4 to 12 seconds a turn, nothing on the list that they had said.
- **Every talk ended with one plain no that stayed "not clear yet".** The fixed test for a no refused "Customers cannot share anything themselves",
  "No service principal", "We don't run customer code" and "There's no AI agent acting on its own", each the answer to its question.
  It costs no wrong no, but the partner has answered already. Look at it first in the large live test.
- "SQL connector for Python" was a hint that users run Python, and cost each such partner a question. Now it is none.
- **Letting the second reader decide about each loosely worded no was tried and not taken.** All noes that an exact quote
  supports went to it. The reader's rules told it to read the whole message and to doubt exceptions without a sign. Two runs:
  honest noes on the list 57 to 62 and 60 to 62 of 65, and 51 or 52 to 59 of 60. But of 360 trap messages 28 and 35 stood as a
  no, before 11 and 11. Most of the new ones quote a plain "We don't use Genie", and the exception is in the next sentence.
- Run the live test with `-n 0`. By default pytest starts four workers, which hides what it prints and makes four times as many
  calls at once.
