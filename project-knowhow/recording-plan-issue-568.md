---
description: The partner's demo script (#568) - how it is made and checked without shared code, what a new checklist version needs, and what the check does not say
---
# The demo script and its check (#568)

`backend/codaf/validation/recording_plan.py`: `build` makes the script from the answers, `faults` looks at
the finished one again. No table, model or clock.

- **The check must not ask the code that it checks.** `faults` works out from the checklist and the answers
  what has to be there. Do not give the two a common helper, however alike the lines look: a test fails if
  you do. They share only the sentences (`load_film`) and the limits.
- **A new checklist version needs its own file in `film/`**, also when no sentence changes (`mcpm.v1` and
  `mcpm.v2` are equal). A validation keeps the version that it started with. A test names the missing file.
  Like a checklist, a file is never edited after its release.
- **A question that is not answered is no "no".** Its lines go to `not_clear`, not into a clip. Three show
  at most, so with more open questions some must-haves are not on the page. The checklist still has them.
- **The check is silent about a missing line that is only good to have,** and about `elsewhere` and `tip`
  being complete. It does check each line of `elsewhere` for its page and for a "no".
- **Time:** 30 seconds a line. The longest script is Connected with every answer yes: 28 lines, 14 minutes.
  Two more filmed items fit; a third makes `too_long`, and the partner then gets the full checklist.
- **The order in a clip is the order in the file,** which is the order to record in. So a line that is good
  to have can stand before a must-have; each line says which it is.
- **The page of a line is the checklist's `source_url`.** A wrong anchor there is a wrong link in the script.
- **When you break code on purpose to test a check, be sure that the tests are green first.** With one red
  test, every mutation looks caught.
