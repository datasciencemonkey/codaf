---
description: The bookkeeping of the interview (#568) - whose words count for a yes or a no, what goes on the list, what the caller must pass, and traps with quotes, hints and negations
---
# The bookkeeping of the interview (#568)

Code: `interview.py` (`take`, `summary`, `next_question`, `with_doubts`) and `interview_words.py` in
`backend/codaf/validation/`. Both are pure. Tests: `tests/test_interview.py`, `tests/test_interview_words.py`.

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
- A sentence right after a no that names nothing else, or says "it", can be an exception: "Admins can turn it on."
- To let more plain noes through, add a form or a name, then try to get around it. Put both kinds of sentence in
  `tests/test_interview_noes.py`.
- Asked about several things, "Only SQL" is no answer about the others. They go to the list, not to the hints.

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
- Only English. A plain no in an unusual form is refused, so it costs a question or stays "not clear yet".
- An exception that comes later in a long message, names another feature and does not name this one is not seen.
- An old no that the agent quotes again counts again, even after a later yes.
- The second reader and the partner's own press on the list come after this.
