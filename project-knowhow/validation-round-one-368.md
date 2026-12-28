---
description: Lessons from round one of the validation app (#368) - splitting and stacking pull requests, tests that miss what they are for, screens that say something untrue, retries and writes, what the expert panel found, owner decisions, and what is still not tested
---
# Lessons from round one of the validation app (#368)

From pull requests #402 to #437, merged on 2026-12-27 and 2026-12-28 (UTC; #424 went into #427). It follows
`building-in-parallel.md`. What belongs to one part of the code is in that part's own note.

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

## What the expert panel and the critic found (2026-12-28, on 3b912f2c)
Every pull request had passed its own review. These gaps are between the parts. None is fixed yet.
- **A status word must match something the app can prove.** "With Databricks now" shows when the zip is
  in the partner's own volume (#438). Ask of each status: what fact makes it true?
- **Follow every "do this" to its end, as the user would.** "Fix it or show more" never clears evidence
  that speaks against an item (#439).
- **When a new answer replaces an old one, decide what the record still says about the old one.** A
  contradiction can leave the package without a trace (#439).
- **Measure at the largest size you accept.** Demos up to 24 hours are accepted, but reading was measured
  up to 5 minutes (#447).
- **Test with the database connections closed in the middle of work, twice.** One closure delays a
  comparison by about 17 minutes, and after two it can stay "running" with no timer (#446).
- **Test the second install, not only the first.** On the same database it exits without a screen (#448).
- **What a check needs may already be in the repository.** The secret patterns were there, but the
  package step did not use them (#444).

## Owner decisions
- **One Marketplace package holds both apps** (2026-12-27). So with developer mode off, a start must load
  no developer code beyond the short list in `tests/test_module_boundary.py`.

## Not tested yet (2026-12-28)
- The whole path, from describing to sent, ran on a real workspace, but with a local server and made-up
  files. `main` at 3b912f2c also started cleanly as a deployed app. Nobody has used that one signed in.
- The progress and retry times of #433 have not been seen with a real model.
- `validation-files-issue-375.md` says the slowest file takes about 15 s of processor time. One review of
  #408 measured 20.2 s on a busy machine. We did not measure it again.
