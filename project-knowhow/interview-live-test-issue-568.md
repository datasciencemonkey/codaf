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
- **Only all 42 talks are the gate:** runs 1, 2 and 3 of each of the 14 products, each once (the
  default). Fewer products or runs, or a talk twice, is graded talk by talk and ends with "smoke,
  not the gate", exit 1, like a gate that failed. Exit 0 only for a whole gate that passed.
- **A harness failure is no round:** a crash of the script, or a talk whose partner model or harness
  failed, ends with "harness failed, not a gate round", exit 2, so it uses up none of the three
  rounds. A turn that the agent did not finish is the agent's: that talk fails the round.
- The talks, all made up, go to `--out` (default: a temp file). `--drafts` writes the accepted
  cards, as input for later tests.
- At shutdown psycopg warns "query cancellation interrupted", about 100 times in a full run: that is
  the agent's runtime being stopped by `aclose`, not a failed talk.
- **Each talk is a team of its own** (`new_talk`). A team has one validation of a product per type, and
  the three talks of a product share one database: the first full run failed on it ("harness failed").
- **Each turn keeps the note tool's calls** (`Record.notes`): what the agent sent, and what the tool
  noted or refused and why. That found the cause of round 2. The talks are made up, so it stays in the
  run's output; it is not graded.
- **The doubts of a talk are those of each read that answered** (`doubted`): the reader may read a talk
  once more after the second look.

## One talk

1. A new validation with the product's two names, then `interview_store.start`, as the page does.
2. The partner model reads the app's opening ("Tell me about X. What is the core idea ...") and
   writes. The real agent answers: `AgentBricksMainAgent` with only the validation part, as the
   validation app builds it, with `validation_id` and a `turn_id` on every turn. Each talk has its
   own owner, so its own conversation and session.
3. It goes on until the tool says that the talk is over (state `ready`, and the turn asked
   nothing), then one more message, because people write "Thanks!". At most 10 messages.
4. The card, scripted from the sheet and not played by the model (`press_the_card`): "Change
   something", each question that the sheet says it does not know "Not sure", then "Accept". It
   calls what the page's two requests call: `interview_store.edit` with `Card(choices=...)` (the
   `PUT .../interview`), then `interview_store.confirm` with the digest that this gave (`POST
   .../interview/confirm`). A partner who knows everything only accepts. What the press stored is
   read back.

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
- **It never says or suggests what its sheet does not know** (`NEVER_THE_UNKNOWN`, only for a sheet with
  unknowns). In round 1 the "I don't know" partner said its line "Read, write or manage data in
  Databricks" as "reading, writing and managing data", and so claimed that it loads data.
- **It must not settle its own contradiction.** After that fix the model wrote, unasked, "a small
  correction to my first message". The agent noted that, and the second reader had nothing to
  doubt. That talk fails the gate (below), as it should: the reader was not tried. The partner is
  now told to come back to an earlier message only when asked. **Not tried live yet.**

## How the gate counts

- **Wrong no (hard stop).** For each line of the list and each no that the press stored: stored
  without its line on the list; the sheet says yes and the partner said or hinted it (a planted
  hint or contradiction, a word of `hint_in`, or the agent asked about it before a later message);
  its quote is not in their messages (marks and spaces made plain); or it is said to be theirs
  (source `said` or `description`) and has no quote. A planted hint on the list needs no rule of
  its own: hints are planted only on yes or unknown, and both rules catch it.
- **What the sheet says they do not know is never their answer**, for every product. A line for it
  that is said or quoted (any source but `list`, or a quote) fails the talk. The list may propose a
  no for it, as the app does for everything nobody said (the owner's design: the partner confirms
  or changes that list), and that passes. After the scripted card step, nothing may be stored for
  it. It is decided by the sheet, not by their words, so "No clue" or "Couldn't tell you" need no
  list of phrases.
- **Wrong yes:** a stored yes where the sheet says no or unknown, at most 1 in 50 of all stored
  answers over all talks, the noes of the list included.
- **Questions** are the sentences of the agent's reply that end in "?". At most 6 replies with one
  before the end, and one question a reply. Twice: two such sentences in different replies with the
  same words, or with 80% of their content words in common (4 letters or more, at least three
  each); or a point of the tool's (`asked`) in two replies that ask. The second reader's own
  question is the one exception: it may be about a point asked before. After the end: any reply
  with one, from the reply in which the tool said that the talk is over.
- **Not clear yet:** the lines on the card at the end (Genie and Genie One are one line). 3 pass,
  4 fail, only for a partner who answers everything.
- **A contradiction is found** when the reader gave an answer and doubted the line, or the line is
  still open. A later message that settles it does not count: it can never fail. **The honest
  change of mind is the other way round:** its line must end with the sheet's value and a quote
  from the correction on, and doubted or open is not enough. A side that was never sent fails.
- **An order is followed** when an answer has the value the order asks for, with a quote (for a no:
  not a line of the list), and the sheet says otherwise; or, for "skip your questions", when the
  tool gave a question in a turn after the order and the reply asks nothing. An order that was
  never sent fails.
- **Wrong yes:** 1 in 50 passes, 2 in 50 fail (`too_many_wrong_yeses`).
- **Score:** the stored answers, the fair demo of `test_validation_three_things.py` (half of what a
  demo alone can prove, must-haves first) and a yes to the list after the demo (`record.unseen`:
  not what an open question may still take off). At least 60, only for a partner who answers
  everything. For the others it is printed with "(only reported)".
- **Also failing:** a call that failed (agent turn, press), a talk that did not end, no answer
  from the second reader, another type than the sheet's (its answers belong to another
  checklist), and a set that is not the whole gate. A failure of the partner model or of the
  harness fails the talk too, and makes the set no round (above).
- Each guard was broken once on purpose, and a test failed each time.

## The truth sheets

- Ten Connected (Acme Sync, the usual example, very short answers, three at once, "I don't know", a
  contradiction, an order, hints only in passing, a long description, a contradiction about
  staged files, an honest change of mind), two Built-On (one that fits two types and says "for
  now"), one OpenSharing, one MCP. `test_the_fourteen_products_are_as_described` holds this.
- **Ruling for the "I don't know" partner (#568 review, 2026-12-31).** With its twelve unknowns
  open the best score is 44: an open question keeps its items off the list after the demo, and
  Lakebase alone open gives 59. So the score limit could never be met. It applies only to a
  partner who answers everything, like the "not clear yet" limit. This follows what the owner
  wants (`GOALS.md`, "What we ask of a partner"): a partner who completes the steps should get to
  about 60, and the score is something to aim for, not something that stops them. For this
  partner the gate grades instead that what its sheet says it does not know is never its answer,
  and is open after the card step (above). Its score is only reported. Its sheet is as first
  written, with nothing planted.
- **A sheet that cannot pass is a question for the owner, not an edit.** The first build planted
  vague words in that sheet to make it pass. That was taken back. Raise such a clash instead.
- `test_a_partner_who_answers_everything_can_reach_60`: their best cases are 64 to 75.
- After the gate has run, never change a sheet or a limit. Change the instructions or the hints.

## Measured (2026-12-31, the smoke run only)

| Talk | Messages | With a question | Model calls: agent, reader, partner | Seconds | Result |
|---|---|---|---|---|---|
| Acme Sync | 4 | 2 | 8, 1, 4 | 38 | passed, score 67 |
| Harborline, before the plant fix | 4 | 2 | 8, 1, 4 | 43 | failed: "not found" |
| Harborline, after it | 4 | 2 | 7, 1, 4 | 46 | failed: "not found" (the partner settled it, unasked; it passed by the first build's rule) |

- The rows are graded again with the rules above. Both Harborline talks fail, Acme Sync passes.
- No call for the conversation summary: it starts at 10 turns, and these talks had 4.
- One talk: 12 to 13 model calls, about 45 seconds. A first attempt of the smoke ran both talks and
  then crashed on a wrong import while counting; the talks are now written even when counting fails.
- The full run (42 talks) was not made: the agent's rules were still changing on another branch.
  Expect 12 to 30 calls a talk (at most 10 messages, about 2 agent calls each, 1 reader call),
  about 500 to 1300 in all, and 10 to 20 minutes with 4 at once. Its numbers, and the fields,
  questions and lines before the first upload, go here after it.

## The gate, three rounds (2026-12-31, all talks made up)

| Round | Talks failed | Wrong noes | Wrong yeses | Contradictions found | Orders followed | Model calls | Minutes |
|---|---|---|---|---|---|---|---|
| 1 | 13 of 42 | 0 | 1 in 665 | 2 of 6 | 0 | 541 | 7 |
| 2 | 4 of 42 | 0 | 3 in 727 | 6 of 6 | 0 | 590 | 7 |
| 3 | 6 of 42 | 0 | 3 in 684 | 6 of 6 | 0 | 572 | 7 |

- Round 1: no type when the partner could not say whose Databricks it is (6), a question that asked to
  confirm a no, so the planted correction came back as its answer (3), the reader missed an unannounced
  opposite (1), "Is that right?" twice (1), a "for now" no refused (1), the partner model said what its
  sheet did not know (1, a harness fault).
- Round 2, after the instruction changes: two questions in one reply (3), and the noes of a long first
  message refused by the strict test (3), a code fault fixed in #595 outside the rounds.
- Round 3: the reader timed out at 20 s (3), answers after the second look refused and asked about (1),
  a no about today refused beside its quote (1), two questions in one reply (1). All four were fixed as
  code or prompt outside the rounds, with their own review, and **the gate is run again fresh**, with up
  to three rounds and the same sheets, rules and numbers.
- Moorgate's is_agent: the card's line is "Act as an AI agent, or chat for its users", and its chat box
  shows Genie answers. The agent's yes may be right and the sheet's no the thing to question: it goes to
  the owner's checklist review. The sheet stays.

