---
description: The bookkeeping of the interview (#568) - whose words count for a yes or a no, what goes on the list, what the caller must pass, and traps with quotes, hints and negations
---
# The bookkeeping of the interview (#568)

Code: `interview.py` (`take`, `summary`, `next_question`, `with_doubts`), `interview_noes.py` and `interview_words.py` in
`backend/codaf/validation/`. All are pure. Tests: `tests/test_interview*.py`.

## What the caller must do
- **`Talk.described` is the text that the partner wrote or confirmed, and only that.** The draft's description is the
  agent's text and no source for a quote: the agent could write "never uses Genie" and then quote itself.
- **`points` need `clip_withdrawn`**, from `record.clip_withdrawn`. A stored row alone cannot tell.
- **Note `Asked` with the turn that asks**, after its message. A message answers what the turn before it asked. So a
  bare "No" counts for the last question only, and for none if the agent forgot to note it.
- **Store what stands in the `Summary`, not `draft.answers`.** What follows from another answer (JDBC, so SQL) is only
  in the summary.
- `summary` and `next_question` take the checklist of the draft's type. Answers to questions of another type stay in the
  draft and show again when the type changes back.
- **The reason for a stored "no" comes from `draft.answers` of that very fact**, and without one it was "confirmed in the
  list". A line that names Genie and Genie One has only what was said about Genie.
- **Keep a cap on each message in `heard`.** Masking and matching read all of it for each answer: 300 KB took 16 seconds
  before the search was made faster. A normal chat message is no problem.

## What counts as a no
Code: `interview_noes.py`, with the names of the things in `interview_words.NAMES`. **Every no stands on the list that the
partner confirms, with their own words beside it, and only their press stores it.** So there is one kind of no and a cheap
test for it, no grammar. A no whose own words fail it can still count after the second
reader read it: [`agent-talk-issue-568.md`](agent-talk-issue-568.md). An earlier version had a grammar of 320 lines: it left 171 of 200 plain noes open in text that
it had never seen, and each review found new holes.
- A sentence is cut into parts at commas and "and". A no is a part with one word of denial and the thing's narrow name, or
  the words of its line in the list. After its question "No" is enough.
- It is open after all with a sign of an exception, a condition, a time or a doubt (`_SIGN`), with a limit behind the name
  ("in Europe", `_LIMIT`), or if another part of the message speaks of the same thing.
- What limits a no comes after it. So in a description the signs count only from the no on, while other words about the
  thing count everywhere. In an answer to its question both count everywhere: "Only for admins. No."
- "We don't use SQL. We use JDBC" is no no to SQL (`FOLLOWS_YES`).
- Asked about several things, "Only SQL" is no answer about the others. They go to the list without a quote, not to the hints.
- **To change the rule, first have new sentences written by somebody who does not know it**, run them once, and note that
  number. In the sets that we had seen, the first version kept 94 of 105 plain noes; in the first unseen set 22 of 60. The
  sentences of the last two unseen sets are in `tests/fixtures/interview_noes.json`, and a test holds their rates.

## Notes that come again
The agent can send all its notes in every turn. So an answer that exists changes only with words from this turn's message,
and an older note is passed over without a word. In one call the newest words win, whatever the order.

**The partner's own words win over the demo**, in every order. The demo fills an empty fact and an "I don't know", never a
yes or no of theirs, and never a "not sure" from the card.

**Every answer needs words about the thing, or it answers the question about it**, and one from the card changes only with words about
the thing: [`agent-talk-issue-568.md`](agent-talk-issue-568.md).

**Nothing else shows such a disagreement today:** the items of a "no" do not apply, so the comparison with the demo skips
them. So `take` keeps the clip and time beside the partner's no, and its "does not" line has them (`file_id`, `at_s`). Store
them with the answer, and show them on the list and in the package. A clip that is withdrawn later is not taken out here.

**Whether a later message takes a no back is for the second reader.** `take` leaves it until then. When there was no second look,
`taken_back` decides with fixed words: a message that names the thing in another way, or the very next one with a word of
correction, exception or doubt (`_DOUBT`: "sorry", "except", "though", "we do"), also if it has a no in it. That misses a correction
without such a word, 16 of 40 in an unseen set ("we're building it right now"), and opens a no without need after 5 of 40 ordinary
answers. With all of `_SIGN` it would be 2 and 30. A wide hint alone ("OAuth") does not open it. "I don't know" alone answers the
next question. After the second look, call `take` with `late=True` in every turn, also without notes: then a new name opens a no
at once. A yes becomes "unclear" after a no with a doubt in it.

## Traps
- **A wrong "no" takes a requirement away without a word, a wrong "yes" does not.** So a doubt leaves a point open.
- **"With no person signed in" is a yes** to running alone, although it has a "no". The fact's own hint is taken out first.
- **The words that stand for a removed token have "removed" in them,** which looks like a no. They are taken out first.
- A hint is wide on purpose, but each one can cost a question. "Unity Catalog" is no hint for a catalog product, and "SQL
  connector" none for a list of connectors.
- A new question in a checklist needs its words, its hints and a group: a test fails until it has them.
- **The User-Agent is asked only for a type with a log search that uses it** (`CHECKS` with `tables`): today Connected and
  Built-On. OpenSharing is searched by the names of its shares, and MCP has no search. A new search changes this by itself.

## Accepted limits
- Only English. In the last unseen set 25 of 100 plain noes stayed open. Each costs a question or "not clear yet".
- A few that are no plain no get on the list: 1 and 4 of 100 in the last two unseen sets. They show no word of a limit and describe the thing
  without its name ("Finance has a button for that team"). In 79 descriptions made to trick the rule it is 34.
- "Guests don't use Genie" and "we have no failed jobs" are on the list with these words: nobody checks who or which.
- The second reader and the partner's own press on the list come after this.
