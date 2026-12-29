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

## Traps
- **A wrong "no" takes a requirement away without a word, a wrong "yes" does not.** So a doubt leaves a point open.
- **The whole sentence is judged, not the quote.** The agent quotes "We never use Genie" and leaves out ", except for
  admins". A next sentence that begins with "Except" or "But" belongs to it too.
- **One sentence can say no to one thing and yes to another:** "SQL, not Genie". `denies` looks for the no next to the
  word. "It cannot work without SQL" is a yes.
- **"With no person signed in" is a yes** to running alone, although it has a "no". The fact's own hint is taken out first.
- **The words that stand for a removed token have "removed" in them,** which looks like a no. They are taken out first.
- **"Today", "currently" and "only for" leave a no open, but take nothing from a yes.** "Today we load data" is a yes.
- A hint is wide on purpose, but each one can cost a question. "Unity Catalog" is no hint for a catalog product, and "SQL
  connector" none for a list of connectors.
- A new question in a checklist needs its words, its hints and a group: a test fails until it has them.
- **The User-Agent is asked only for a type with a log search that uses it** (`CHECKS` with `tables`): today Connected and
  Built-On. OpenSharing is searched by the names of its shares, and MCP has no search. A new search changes this by itself.

## Accepted limits
Only English. "Don't use SQL and use Genie" reads as a no to both, and irony is not seen. The second reader and the
partner's own press on the list come after this.
