---
description: The draft of the interview and the press that stores it (#568) - how the card is worked out, what a press names, what wins when an answer changed elsewhere, how a No against the video is shown, and what the routes and the page have to send
---
# The draft and the confirmation (#568)

Code: `interview_store.py` and `plan_number.py` in `backend/codaf/validation/`. Tests: `tests/test_interview_store.py`.
What counts as a yes or a no is in [`interview-bookkeeping-issue-568.md`](interview-bookkeeping-issue-568.md).

- **The card is worked out on each read,** from the draft and from what is stored. So it works with no talk and no model,
  and for a validation that has its answers already. Only `confirm` writes outside of `validation_interviews`.
- **A press and an edit name the card by its `digest`,** of all that is on it: each field, and each line with its words, quote
  and moment of the video. There is no revision and no list of ids beside it. Another card is `card_changed`. This is
  the idea of `unseen_digest`. A message or a new moment of the demo can change the card too, so the page has to
  read the interview again on `changed`.
- **The same press again is a success that changes nothing.** A card looks different once it is stored (a line then says
  "stored"), so the row keeps `confirmed_digest`. A change of an answer or the type clears it (`plan_number.answers_changed`), and
  after a change of a name, the description or the User-Agent elsewhere it no longer counts (`base` is another one).
  After "start" or an edit it is a new press, also of an equal card: only a press ends the talk.
- **An edit with an old digest is no error if the card has all of its values already** (a double click, a lost reply).
- **New names with a new type are stored in one statement** (`confirm_track(names=)`), as another validation can have either pair in between.
- **A name with a token is refused at the press** (`secret_found`), not replaced by the words of the mask.
- **What was changed elsewhere wins over the draft.** `base` is what was stored when the draft was saved last. A
  stored value that is another one now is newer. No clocks are compared: the draft's time is the app's, an answer's the
  database's.
- **"Fill it in myself" sends a choice for every line,** "no" for what is not ticked. A line without a choice stays open if
  the description hints at it, because the talk would ask. A "no" to what follows from a yes (SQL, for who uses JDBC) is
  taken as the yes.
- **A stored "no" has the partner's own words as its reason, or `Confirmed in the list before the demo script, <date>.`** An
  answer that is there already keeps its reason and date when the value is the same.

## The video and the partner disagree
- The answer stands. `against_a_no` gives the clip and second for each No: from the talk (`shown_sha256`, `shown_at_s` with the
  answer), else from the words of the moments (`interview.demo_shows`). The second also finds it with no talk, and in a demo that comes later.
- **Rather miss one than accuse an honest partner.** `demo_shows` has its own short table (`SHOWN`): Genie, Genie One, Lakebase, JDBC and
  ODBC to Databricks, the Iceberg REST Catalog, metric views, OpenSharing or Delta Sharing. Each sentence of the title and detail with
  the name has to be one of its plain forms, as a whole ("Genie answers a question about sales"). With names like "dashboard" or
  "API", an ordinary demo gave six false lines. If it misses too much, add a form, not a word for "no".
- It misses: every other question; other words ("opens Genie", "Genie in action"); a subject that is the product's name ("Acme connects to
  Databricks with JDBC"); a sentence with a comma; and what is only written on the screen. The agent in the talk can still point to the moment.
- A clip is kept by its contents: a new check has a copy with another id. A moment that the partner left out no longer counts.
- The package has it in `facts` (`file_id`, `start_s`) from **layout 4** on. For an older approved layout `build_manifest` leaves it out,
  so an update ends no approval. The two names were in the manifest before, so the page's test of all fields needs no change.

## Accepted limits
- `hear` keeps 8000 characters of a message, which is the longest the chat takes, and 40 messages. At that size one read takes about 0.8 seconds.
- A message is masked, then cut: half a token would not be found. The cut is between two words if there is a space in the last 200 characters.
- With a new check and a new type in one press, two checks are opened and the first is closed.
- A User-Agent that is stored cannot be taken out on the card, only replaced.
