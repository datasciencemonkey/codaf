---
description: Lessons from round three of the validation app (#368), wave 1 - what is fixed after a first deploy, text from other people, focus and unsaved text, one place for a rule, folding a page, searching for tokens, and merging stacked pull requests
---
# Lessons from round three of the validation app (#368)

From pull requests #517 to #529, merged on 2026-12-29. It follows `validation-round-two-368.md`.
Details are in the note of each issue. Most faults below were found in review and fixed before the merge. None was
on `main` unless a line says so.

## Packages that already exist
- **A pinned hash that changes is a question, not a chore.** A page layout was changed in place and its pinned
  hashes were replaced (#523). That was safe only because no install had it yet. Otherwise approved packages would
  have lost their approval. A layout is fixed from its first deploy: after that, add the next number
  (`validation-readable-page-issue-450.md`).
- **Write down the commit of each deploy, then ask git what is in it.**
  `git merge-base --is-ancestor <commit> <deployed commit>` answers it. A search for a word in the history gave the
  wrong answer.

## Text from other people
- **Quotation marks are not a border.** In a first version a partner's reason could
  close them and go on in the app's voice (#517).
  Text from others needs a mark that it cannot end.
- **The same bytes under another name or kind are the same file** (#519).
  Compare the bytes, also when it was uploaded as another kind of evidence.

## Focus and unsaved text
- **Move the focus only when it is on nothing, or where the page itself put it.** A first version spared only an
  empty field, and took the focus from somebody who typed in the chat (#528).
- **A rule that keeps something must also say when it lets go.** In the first version a forgotten text
  held a stage even after the package was sent (#528).
- **A signal that something changed can arrive before the reply to the save that caused it** (#528). A journey that
  failed 1 time in 6 led to it.

## One place for a rule
- **When you move a rule to one place, write down what differs on purpose** (#521). The search for tokens reads
  also the answers that no longer count, because they still tell what can be seen in the file (#523).

## A shorter page
- **Folding may hide details, never news.** What is missing, what spoke against an item, what was not compared and
  a token that was seen each keep a line that is visible without a press (#529).
- **Do not fold something under the person who just used it** (#529).
- **Measure the end of the main button on a phone, in the fullest state,** and hold it with a test (#529).

## Searching for passwords and tokens
- **Every exception is a place to hide.** The first one for paging tokens also let "Next token: ..." through.
  As merged, it holds only inside one name, such as `next_token` (#523).

## Merging a stack, and closing a wave
- **A stacked pull request has the one below it as its base** (`AGENTS.md`, rule 11). Four were opened with base
  `main`, and the lane check then blamed the second for a file of the first (#527).
- **Add the line in `README.md` together with the note.** Four notes of this wave had none, so nobody would have
  found them.
- **Merge the lessons before the next wave starts.** This wave started while the last ones were still in review.
