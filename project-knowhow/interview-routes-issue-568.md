---
description: The routes of the interview (#568) - what the page sends for "Fill it in myself" and for the press, what is told and woken when, and what each refusal means
---
# The routes of the interview (#568)

Code: `backend/codaf/api/validation_interview.py`. Tests: `tests/test_validation_interview_api.py`. The rules of the card
are in [`interview-draft-issue-568.md`](interview-draft-issue-568.md).

- **"Fill it in myself" needs two saves.** A new validation has no type, so its card has no lines. Save `track` first: the reply
  has a line for every question of that type. Then save the texts and a choice for every fact id, then press.
- **Show the card that came back from the last save, and press with its `digest`.** The digest of a card before a save is old. The reply of a save can be a newer card than the one that was saved from, with lines this page never showed: never keep your own lines and take only the digest.
- **A line can have two fact ids** (Genie, Genie One). A no is a no to each. A yes is one to the first: send only that, and
  the other comes back as a line of its own.
- **Null or left out means unchanged.** An emptied name or description is refused, because the old text would come
  back as if it was saved. An empty User-Agent is taken as unchanged: it is optional, and cannot be taken out on the card.
- **Who hears of it.** A start and a save tell the open pages and wake nobody. A press that stored something wakes the runner,
  tells the pages, and lets the judge look at a changed description (`_after_the_description`, the same function as
  for `PUT .../expectations`). The same press again only wakes the
  runner: the first wake can be lost with its reply, and the work would wait for up to an hour. It makes no second work.
- **After a send** the card can be read and saved. The press is `no_open_cycle` without `new_check`.
- **The same save twice** (a double click, a lost reply) is 200 with the same card. `card_changed` means that nothing of it was saved.
- **A token in a name** is `secret_found` at the press, with words of its own: which name, and that nothing was saved.
- The names of the fields are those of the view: `track` also in `missing` and `changes`.
