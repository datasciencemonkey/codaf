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
Code: `interview_noes.py`. **It has no list of what makes a no doubtful, since such a list always misses one.** A sentence is
a no only in one of a few fixed forms, about the thing's own narrow name, with nothing left over. All else is refused.
- After its question, a bare "No" counts only if the whole reply is plain: "No, but we use SQL" is, "No, admins only" is not.
- **Every sentence after a no has to be plain too, however far away.** "We use SQL" is. "Except in dashboards", "But
  dashboards" and all with "it" or "that" are not: each can be an exception.
- "We don't use SQL. We use JDBC" is no no to SQL (`FOLLOWS_YES`).
- To let more plain noes through, add a form or a name, then try to get around it. Put both kinds of sentence in
  `tests/test_interview_noes.py`.
- Asked about several things, "Only SQL" is no answer about the others. They go to the list, not to the hints, but only if
  the whole reply is plain: "SQL, and one more that I forget" leaves them open.

## Notes that come again
The agent can send all its notes in every turn. So an answer that exists changes only with words from this turn's message,
and an older note is passed over without a word. In one call the newest words win, whatever the order.

**The partner's own words win over the demo**, in every order. The demo fills an empty fact and an "I don't know", never a
yes or no of theirs, and never a "not sure" from the card.

**Nothing else shows such a disagreement today:** the items of a "no" do not apply, so the comparison with the demo skips
them. So `take` keeps the clip and time beside the partner's no, and its "does not" line has them (`file_id`, `at_s`). Store
them with the answer, and show them on the list and in the package. A clip that is withdrawn later is not taken out here.

**Call `take` in every turn, also without notes.** A no becomes "unclear" when the newest message speaks of the thing and
is no plain no to it.

## On the list with a quote (`Draft.listed`)
Most plain noes stand in a description, among sentences such as "It loads CRM data every hour". Those do not count as said,
but a question about each would be too much. So such a no goes on the list with its quote: `Refused` says `listed`, it is not
asked, and only the partner's press makes it a no. Here `is_ordinary` does have a list of words that can limit a no, and
after it only sentences of a known form pass: it moves data, or says how it connects. What nobody can tell stays open.
`tests/interview_descriptions.py` has the descriptions. Of the 51 plain noes in them 2 count as said, 39 are on the list and
10 are open. None of the exceptions is said or listed.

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
- Only English. A plain no in an unusual form costs a question or stays "not clear yet".
- An exception that looks like an ordinary sentence about data can put a no on the list, where the partner sees it.
- Before a no that was not just asked about, only a sentence with a word of limit, a group of people or "it" is noticed:
  "Finance has a button. We don't use Genie." counts as said.
- The second reader and the partner's own press on the list come after this.
