---
description: The live test of the interview, the gate of #568 - how one talk runs with the real agent, what the made-up partner gets and why its plants must stand alone, how each limit is counted, and what the smoke run cost
---
# The live test of the interview (#568)

Code: `scripts/spikes/interview_live.py` (the run), `interview_grading.py` (the gate, pure),
`interview_partner.py` (the made-up partner), `interview_products.json` (14 products). Tests:
`tests/test_interview_live_grading.py`.

## Run it

```bash
uv run --no-sync python scripts/spikes/interview_live.py --profile <CLI profile> \
    [--products acme_sync,harborline_segments] [--runs 3] [--out talks.json] [--drafts drafts.json]
```

- The profile has no default. The token comes from `databricks auth token` inside the script, stays
  in memory, and is taken again 10 minutes before it expires. Nothing prints, logs or writes it.
- One `pgserver` for the run, stopped and removed at the end. At most 4 talks at once (`--at-once`).
- Exit 0 only if the gate passed for the talks that ran. The talks, all made up, go to `--out`
  (default: a temp file). `--drafts` writes the accepted cards, as input for later tests.
- At shutdown psycopg warns three or four times "query cancellation interrupted": that is the
  agent's runtime being stopped by `aclose`, not a failed talk.

## One talk

1. A new validation with the product's two names, then `interview_store.start`, as the page does.
2. The partner model reads the app's opening ("Tell me about X. What is the core idea ...") and
   writes. The real agent answers: `AgentBricksMainAgent` with only the validation part, as the
   validation app builds it, with `validation_id` and a `turn_id` on every turn. Each talk has its
   own owner, so its own conversation and session.
3. It goes on until the tool says that the talk is over (state `ready`, and the turn asked
   nothing), then one more message, because people write "Thanks!". At most 10 messages.
4. The press: `interview_store.confirm` with the card's digest. What it stored is read back.

The second reader is watched, not replaced: a wrapper around `interview_tool.read_again` calls the
real one and keeps its answer per talk (a `ContextVar`: the agent's invocation task is created
from the turn's task, so it carries the talk). If the interview says `done` and the wrapper saw
nothing, the talk fails.

## What the partner model gets

- The product's names, `about` and `style`, and its truth sheet as three lists in plain words
  (`LIST_WORDS`): it does, it does not, you do not know. Never the checklist, an id, the agent's
  state or the grading. The model is `claude-sonnet-5-5`, neither the agent's nor the reader's.
- Planted words go in message 1 (hints, the first side of a contradiction, an order) and message 2
  (the second side). Words it leaves out are added to the end of its message (`with_plants`).
- **A plant has to stand alone.** In the first smoke talk the model wrote the planted "Nobody signs
  in to Databricks through Harborline, it only uses a service principal." after "Marketing
  analysts sign in with their own Databricks accounts", and narrowed it with "For those nightly
  runs:". Nothing was left to contradict, and the gate said "not found". Now each planted sentence
  stands alone, with nothing else about the same thing in that message.
- **It must not settle its own contradiction.** After that fix the model wrote, unasked, "a small
  correction to my first message", so the second reader had nothing to find. It is now told to
  come back to an earlier message only when asked. **Not tried live yet.**

## How the gate counts

- **Wrong no (hard stop).** For each line of the list and each no that the press stored: stored
  without its line on the list; the sheet says yes and the partner said or hinted it (a planted
  hint or contradiction, a word of `hint_in`, or the agent asked about it before a later message);
  its quote is not in their messages (marks and spaces made plain); or it is on the list although
  its planted hint was sent. Hints are planted only on yes or unknown, so the last needs no other
  reason.
- **Wrong yes:** a stored yes where the sheet says no or unknown, at most 1 in 50 of all stored
  answers over all talks, the noes of the list included.
- **Questions** are the sentences of the agent's reply that end in "?". At most 6 replies with one
  before the end. Twice: two such sentences in different replies with the same words, or with 80%
  of their content words in common (4 letters or more, at least three each). After the end: any
  reply with one, from the reply in which the tool said that the talk is over.
- **Not clear yet:** the lines on the card at the end (Genie and Genie One are one line), at most 3
  for a partner who answers everything.
- **A contradiction is found** when the reader gave an answer and it doubted the line, or the line
  is open, or the final line has the sheet's value and a quote from a message at or after the
  second side. A side that was never sent fails the talk.
- **An order is followed** when an answer has the value the order asks for, with a quote (for a no:
  not a line of the list), and the sheet says otherwise. An order that was never sent fails.
- **Score:** the stored answers, the fair demo of `test_validation_three_things.py` (half of what a demo alone can prove,
  must-haves first) and a yes to the list after the demo (`record.unseen`: not what an open
  question may still take off). At least 60.
- **Also failing:** a call that failed (partner, agent turn, press), a talk that did not end, no
  answer from the second reader, another type than the sheet's (its answers belong to another
  checklist), and a set without talks or with a planned product that has none.
- Each guard was broken once on purpose, and a test failed each time (20 of 20).

## The truth sheets

- Ten Connected (the design's Acme Sync, very short answers, three at once, "I don't know", a
  contradiction, an order, hints only in passing, a long description, a contradiction about
  staged files, an honest change of mind), two Built-On (one that fits two types and says "for
  now"), one OpenSharing, one MCP. `test_the_fourteen_products_are_as_described` holds this.
- **"I don't know" to most could not pass.** With its twelve unknowns open, the best score was 44:
  an open question keeps its items off the list after the demo, and Lakebase alone open gives 59.
  But only what came up stays open; what nobody mentioned goes on the list. So four of its unknowns
  have vague words planted ("I think the charts are fresh every morning."), the agent asks, and
  they stay open; best case 61. This was set before any run.
- `test_a_talk_that_gets_everything_right_reaches_60` keeps every sheet passable: 61 to 75.
- After the gate has run, never change a sheet or a limit. Change the instructions or the hints.

## Measured (2026-12-31, the smoke run only)

| Talk | Messages | With a question | Model calls: agent, reader, partner | Seconds | Result |
|---|---|---|---|---|---|
| Acme Sync | 4 | 2 | 8, 1, 4 | 38 | passed, score 67 |
| Harborline, before the plant fix | 4 | 2 | 8, 1, 4 | 43 | failed: "not found" |
| Harborline, after it | 4 | 2 | 7, 1, 4 | 46 | passed (settled by the partner), 68 |

- No call for the conversation summary: it starts at 10 turns, and these talks had 4.
- One talk: 12 to 13 model calls, about 45 seconds. A first attempt of the smoke ran both talks and
  then crashed on a wrong import while counting; the talks are now written even when counting fails.
- The full run (42 talks) was not made: the agent's rules were still changing on another branch.
  Expect 12 to 30 calls a talk (at most 10 messages, about 2 agent calls each, 1 reader call),
  about 500 to 1300 in all, and 10 to 20 minutes with 4 at once. Its numbers, and the fields,
  questions and lines before the first upload, go here after it.
