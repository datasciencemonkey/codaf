---
description: Lessons from round two of the validation app (#368), waves 1 and 2 - approvals and updates, the four states of an answer, unstable tests, limits and refusals, databases and installs, changes that break each other, and what is still not tested with a real model or workspace
---
# Lessons from round two of the validation app (#368), waves 1 and 2

From pull requests #458 to #489, merged on 2026-12-28. It follows `validation-round-one-368.md`.
Details are in the note of each issue.

## Approvals and updates
- **An update must not change what a partner approved.** The approved hash covers the whole manifest, and
  `app_version` is in it. So each new version of the app takes back every approval that was not sent yet.
  **Still open** (#485). To test it: approve a package, raise the version, send it.
- **A new field in the package does the same.** After #469 and #487, a package that was approved but not
  sent has to be approved again. Say so.
- **Never edit a checklist file that is in use.** Its hash is in the package. Add a new version, as #461
  did with `mcpm@2`.

## What a partner said, and did not say
- **"Nothing goes missing" has four states: yes, no, not answered, and removed.** Demo points that nobody
  had answered disappeared in a new check, until #487. Test each, also across a new check.
- **What the app assumes is not evidence.** An unanswered question still counts as yes, so that no item is
  dropped. Now the app asks before anything counts against that item (#476, #477).
- **For data from before a change, "not known" is an answer.** Points that were answered before #487 have
  `edited: null`, never `false`.
- **When an answer stops counting, say what it was and why it no longer counts** (#469).
  The step names what clears the item, because more proof never does (#470).

## Tests that fail now and then
- **Do not rerun one only to get a green check.** One test failed on pull requests that had no frontend change.
  The cause was a real bug: the page took back a stage that was pressed while it loaded (#463). In 300
  repeats it failed 10 times before the fix and never after.
- **Do not reset in an effect what a person picked.** It runs after the buttons are on screen (#463).

## Limits and refusals
- **Ask a model for a form that cannot be misread, and refuse the rest.** Times are now `"m:ss"` text. One
  time after the end of the clip refuses the whole reply, because the others may be wrong too. Then the model
  is asked once more. Say how many extra calls that can cost (#458).
- **Do not put a new limit in a check that runs again on every read.** Files accepted earlier would become
  unreadable. The 15 minute limit is checked when a new clip's length is known (#478).
- **A refusal needs a way out.** A package with a token in its text is refused (#481). But a partner cannot
  edit the reader's own text, so there the token is replaced instead (#487).
- **A refusal names a secret's kind and place, never its value** (#481).

## Databases, installs and volumes
- **Decide who owns something by its contents, not by its container.** An admin may have made the schema by
  hand, so the start looks at who owns what is in it (#459). A volume becomes the outbox only if it is
  empty or holds only this app's packages (#483).
- **A connection pool lends dead connections unless it checks them.** After a restart, replace the idle ones
  all at once. A pass that gives up must always leave a timer (#471).
- **A library can keep the app busy.** After one chat message, the agent runtime asked the database 200 times a
  minute. Count statements in an idle minute after every feature was used once (#472).

## Changes that break each other
- **Two changes can merge without a conflict and still not fit.** #481 searches every text in the package.
  #487 adds text there that nobody can edit. Say what your change assumes about its neighbours.
- **Another change can make a sentence on the screen untrue.** #488 corrected the one above
  Approve. Search for such sentences.
- **A split also changes which stylesheets are loaded, and their order.** Compare computed styles in a build,
  not in the dev server (#474).

## Not tested yet with a real model or workspace (2026-12-28)
The pull requests name tests with fake readers, a fake Files API and a local Postgres. Still open:
- **Demo times (#453):** a 2 minute and a 15 minute clip, read 10 times each, every time within 2 seconds.
- **Asking several items per video call (#447):** not merged. Clips with sound at 15 minutes and real screen
  recordings are not measured.
- **Installs and upgrades (#459):** the health check, the switch between versions, and the way back for the
  owner of an old record.
- **The outbox check (#483):** a real listing has the form that the check expects (#484). Not seen yet: the
  same with the app's own sign-in.
- **A sleeping database (#473):** whether it goes to sleep while the app keeps two idle connections open.
- **A Marketplace install (#440).**
