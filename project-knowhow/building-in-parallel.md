---
description: Building with many agents at once (#368) - keeping one test from taking the machine down, updating and merging branches that each pass alone, load tests, the bugs review kept finding, and how unstable tests were traced.
---
# Building with many agents at once (#368)

From the first round of the validation app (pull requests #382 to #401). Each rule names the pull request that shows it.

## Keep one test from taking the machine down
- **A fake stream, reply or file must end by itself.** An endless one is safe only while the size cap under test works. Without the cap it fills the machine's memory and stops every agent on it. End the fake a little past the cap and check how much was read (#391).
- **Limit memory and time for each run, above all when you break code on purpose to test the tests.** On Linux: `(ulimit -d 2097152; timeout 300 <command>)` gives each process 2 GiB of data. A Python process over the limit gets `MemoryError`; the others go on. A run that hits the limit is a finding, so do not raise it.
- **The fast suite starts 4 test processes by default** (`addopts` in `pyproject.toml`), so two default runs fill 8 cores. When agents share a machine, pass `-n 2` and let full and Chrome suites wait for a slot (`flock`). Run a few test files without one.

## Update and merge
- **Green CI on a branch says nothing about what landed on `main` after that run.** #389 and #390 each passed. #390 then failed on the merge of the two: one had added a required argument to a helper that the other's new tests call, and refusal codes that the other's test wants answered. Git saw no conflict. Merge `main` in and wait for CI on that commit before merging.
- **After updating a reviewed branch, prove that its own change is the same.** Run `git diff origin/main...HEAD | git patch-id --verbatim` before and after merging `main` in. Equal ids mean the review still holds for the diff (#384, #388, #389). Without `--verbatim` a change in indentation does not show.
- **An equal id does not prove that the code still works.** It was equal for the merge that broke #390. You need both the id and CI.
- **A list that several open branches must change** can name each expected entry with its pull request and accept it present or absent. Then the merge order does not matter (`PENDING` in `tests/test_module_boundary.py`, #397).

## What review kept finding
Look for these before you ask for a review.
- **One item's failure stops the rest.** Try every item, then raise one error that carries what each came to. Only a refused sign-in stops them all (#388).
- **The app says "working on it" when nothing is running.** A wait needs live work behind it. If that work failed, tell the owner what to do (#389).
- **A list of what is forbidden misses something.** A list of source suffixes missed `.pyc`, `.so` and `bin/run`, so now every unread file blocks unless it is known not to (#384). A list of generic User-Agents was not enough, so only a name in the partner's form counts (#388).
- **A parser of hostile files reads something other than what an ordinary reader shows.** Finding a pdf stream by its keyword also matched the word inside a string. Follow the format's own structure, and limit the work done as well as the output (#392). Decide early which hidden content is an accepted limit, and write it down, or the hardening never ends.
- **A task that ignores cancel keeps a lock or a lease.** `await` on a cancelled task lasts as long as the task does. Wait for a fixed time, leave the task behind, and make sure it can no longer write (#395).
- **A fact is recorded after the step that depends on it.** A crash in between loses it. #390 saves the outbox path before it writes there, so a retry replaces the file instead of adding one.

## Unstable tests
- **Find the cause before you rerun or raise a timeout.** The three traced this round had three causes: an event sent before React had started listening (#400), sockets that an earlier test left open, and a real bug in the terminal bridge (both #401).
- **A test that never fails alone may be hit by an earlier one.** Look for tasks and sockets left open (`steady-terminal-tests-issue-375.md`).
- **Get a failure rate first.** Tie the test, its browser too, to one core (`taskset -c 0`), with a few busy loops if needed. That is how CI's timing came back in #550; a slowed processor alone did not show it. Count failures before and after the fix: 4 of 180 to 0 of 180 (#400), 15 of 80 to 0 of 120 (#401). When it stays rare, force the suspected order; a small count proves nothing.
- **Too many suites at once give false timeouts.** The first render of a file took over 1 s, which is where `findBy` gave up (#515; `frontend/src/testSetup.ts` now allows 3 s). Run the file alone before you look for a bug, then under load on one core.
