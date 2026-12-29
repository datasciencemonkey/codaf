---
description: Lessons from round one of the validation app (#368) - splitting and stacking pull requests, tests that miss what they are for, screens that say something untrue, retries and writes, what the expert panel and the live run found, owner decisions, and what is still not tested
---
# Lessons from round one of the validation app (#368)

From pull requests #402 to #437, merged on 2026-12-27 and 2026-12-28 (UTC; #424 went into #427). It follows
`building-in-parallel.md`, and `validation-round-two-368.md` follows it. What belongs to one part of the
code is in that part's own note.

## Split, stack and merge
- **Two pull requests that each pass can disagree on a list.** #402 made uploads load the file checks
  when the app starts. #419 had a shorter list of what the validation app may load. Git saw no
  conflict, but nine developer modules were back. Run the boundary tests after each merge of `main`.
- **A request body on a route that had none is a breaking contract change.** The compat check says so
  (#418). It needed a `contract-` pull request first (#420). Run `scripts/check_contract_compat.py`
  before you plan the order.
- **Test the middle state when you split one change by lane.** The whole worked, but two guards would
  have failed on the server part alone: the test that every package field is on the page, and the Chrome
  helpers. Seen when one change became #436 and #437. Rule 11 in `AGENTS.md` has the order.
- **Different patch-ids do not always mean a different change.** The id covers the lines around a change
  too, so it moves when `main` changed one of those. Compare the added and removed lines
  (`git diff origin/main...HEAD | grep '^[-+]'`). If they are the same, the review still holds. If not,
  ask for a new review of what differs. Seen on #395, and reproduced in a small repository.
- **In zsh, write `"${SHA}:refs/heads/<branch>"`.** In `$SHA:refs`, zsh reads `:r` as a modifier and
  changes the name, so the push fails with an unclear error. `$SHA:path` in `git show` can break the same
  way. bash does not do this.
- **To move code safely, run the old and the new code side by side.** #419 compared 3,084 requests and
  #423 compared 2,196 results from hostile repositories. None differed.

## Tests
- **Break each new rule once and see a test fail.** In #412, #419 and #433 a few of these breaks passed
  at first, and each needed one more test.
- **Test fail, then succeed.** An error note on a row stayed after the retry had worked, because only
  the failure was tested (#425). Whoever writes a note also clears it.
- **A shortcut that skips work needs a test against doing all the work**, in random orders. The first
  version of #433 skipped evidence once an item was proven. When the partner then took an answer back,
  a contradiction was never found. The rule is in `validation-runner-issue-377.md`.
- **Do not compare exact seconds with the database's clock.** It failed by one second on a busy
  machine (#412).
- **An unstable test can be a real bug.** One led to #409: a cancel that arrives just as a call ends was
  lost, and a terminal stayed open after its tab closed. #413 then found the same fault in stopping a
  run. Rule 13 in `AGENTS.md` came from this.

## Screens
- **Page state that says "this happened" must name which one.** "Sent" was true or false, so the next
  check's unsent package also looked sent. Now it is compared with the check's number (#415).
- **Test with the longest value the server allows, without spaces, in every place it is shown.** Long
  names broke the layout in the package list, then under Technical details (#415), then in the chat
  card (#417).
- **Read an address when it is used, not when the element is built.** An old one brought the agent's
  settings back (#417).
- **A word the partner should not read can sit in three places:** the screen, the API answer and the
  zip's `manifest.json`. #418 fixed the zip and #429 the API, after the screen was already right.
- **Use the server's rule for a state, not a wider one of your own.** A screen counted more rows as
  paused than the server did. Found in review, before #435 was merged.

## Background work and writes
- **Cancelling a write does not undo it.** A file can appear seconds after its client left. Give each
  write its own path, and record where before it starts (#427). Measured times are in
  `validation-package-issue-375.md`.
- **Read state when a queued turn starts, not when it arrives.** It may have waited behind another
  turn (#422).
- **One lock order for all.** Files dropped together deadlocked in #402. The order is in `record.py`.

## What the expert panel found (2026-12-28, on 3b912f2c)
Every pull request had passed its own review. These gaps were between the parts. Each point
says what has fixed it since.
- **A status word must match something the app can prove.** "With Databricks now" showed when the zip was
  only in the partner's own volume (#438). Ask of each status: what fact makes it true? **Fixed in #461 and
  #462.**
- **Follow every "do this" to its end, as the user would.** "Fix it or show more" never cleared evidence
  that spoke against an item (#439). **Fixed in #469 and #470:** the step says what clears it. Still open: a way
  to disagree with a wrong answer, and logs from before a fix, which count for up to 14 days (#465).
- **When a new answer replaces an old one, decide what the record still says about the old one.** A
  contradiction could leave the package without a trace (#439). **Fixed in #469:** the package lists it.
- **Measure at the largest size you accept.** Demos up to 24 hours were accepted, but reading was measured
  up to 5 minutes (#447). **Limit fixed in #478 and #479:** 15 minutes, all clips together. The live run then
  read 15 minutes without sound in full. Asking several items per video call was tried and not merged (`validation-round-three-368.md`).
- **Test with the database connections closed in the middle of work, twice.** After one database restart a
  comparison waited about 17 minutes, and after two it could stay "running" with no timer (#446, measured
  with a local Postgres and a fake clock). **Fixed in #471.**
- **Test the second install, not only the first.** On the same database it exited without a screen (#448).
  **Fixed in #459:** it starts locked, with a screen that says what to do. After a reinstall, the old private
  volume could also become the outbox (#445). **Fixed in #483.**
- **What a check needs may already be in the repository.** The secret patterns were there, but
  nothing checked text files or typed answers with them (#444). **Fixed in #481 and #482.** Pictures, PDFs and
  videos are still not searched; the page asks the partner to look.

## What the full live run found (2026-12-28, real models, made-up files, 3b912f2c)
From describing to sent took about 92 s with 21 model calls. All 26 answers for a connected product were
right. A hard stop in the middle lost only the item in progress. Each point says what has fixed it since.
- **Test with data that crosses a unit.** All earlier clips were under a minute. In a 2 minute clip the
  model wrote 1:10 as 110 seconds (#453). Ask for a form that cannot be misread, and convert it in code.
  **Fixed in #458**, and seen to hold live on 2026-12-29.
- **A value that is out of range is a sign, not noise.** The moments after the end of the clip were
  dropped silently, and with them the best proof (#453). **Since #458 the model is asked once more.**
- **Measure "idle" after every feature was used once.** The app was silent for 18 minutes, but after one
  chat message it asked its database about 200 times a minute until a restart (#454). **Fixed in #472.**
- **What the app assumes must not turn into evidence against the user.** An unanswered question counted
  as yes, and then an item failed because of it (#455). **Fixed in #476 and #477:** the step asks the
  question first.

## Owner decisions
- **A demo is at most 15 minutes to start with**, all clips together (2026-12-28, #447). In the app since
  #478 and #479.
- **Tell the partner that the review is based on the Partner Well Architected Framework.** No extra stage
  and no "I agree" (2026-12-28, #449, not built yet). The checklists cover its main public
  requirements, not all of it.
- **One Marketplace package holds both apps** (2026-12-27). So with developer mode off, a start must load
  no developer code beyond the short list in `tests/test_module_boundary.py`.

## Not tested yet (2026-12-28)
- The deployed app was only read while signed in. The full run used the app's own start on a local server.
- Code review of a repository with a real model, and a log search that finds rows.
- Real screen recordings, long clips with sound, and sending a connected product.
- A Marketplace install. The scopes and the database are declared only for bundle deploys, so it may come up
  unable to act for its user (#440, to be confirmed).
- `validation-files-issue-375.md` says the slowest file takes about 15 s of processor time. One review of
  #408 measured 20.2 s on a busy machine. We did not measure it again.
