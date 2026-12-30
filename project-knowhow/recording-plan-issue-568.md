---
description: The partner's demo script (#568) - how it is made and checked without shared code, what a new checklist version needs, what the check does not say, and what the route answers
---
# The demo script and its check (#568)

`backend/codaf/validation/recording_plan.py`: `build` makes the script from the answers, `faults` looks at
the finished one again. No table, model or clock. `stored_plan.py` reads the stored answers for them, and
`GET /api/validations/{id}/recording-plan` is in `api/validation_recording_plan.py`.

- **The check must not ask the code that it checks.** `faults` works out from the checklist and the answers
  what has to be there. Do not give the two a common helper, however alike the lines look: a test fails if
  you do. They share only the sentences (`load_film`) and the limits.
- **A new checklist version needs its own file in `film/`**, also when no sentence changes (`mcpm.v1` and
  `mcpm.v2` are equal). A validation keeps the version that it started with. A test names the missing file.
  Like a checklist, a file is never edited after its release.
- **A question that is not answered is no "no".** Its lines go to `not_clear`, not into a clip. Three show
  at most. `more_open` and `more_must` count the rest: with nothing answered, Connected hides 16 questions and
  17 must-haves, and the page has to say so.
- **The check is silent about a missing filmed line that is only good to have,** and about the `tip`.
- **Time:** 30 seconds a line. The longest script is Connected with every answer yes: 28 lines, 14 minutes.
  Two more filmed items fit; a third makes `too_long`, and the partner then gets the full checklist.
- **The order in a clip is the order in the file,** which is the order to record in. So a line that is good
  to have can stand before a must-have; each line says which it is.
- **The page of a line is the checklist's `source_url`.** A wrong anchor there is a wrong link in the script.
- **When you break code on purpose to test a check, be sure that the tests are green first.** With one red
  test, every mutation looks caught.
- **The whole setup has 30 seconds like every line.** Picking the connector, signing in and never being asked for a User-Agent
  are seen in the same recording and have seconds of their own, so the setup never has less than a minute in all. More
  for it would count the same minutes twice. The longest script leaves one minute of the 15 free; a test holds both. These are
  estimates: a slow recording of the longest script can still be over 15 minutes.

## What the route answers
- **No partner type yet:** `plan: null, full_checklist: false`. There is nothing to film, and nothing went wrong. A draft, also a
  finished one, changes nothing here before the press.
- **A partner type:** a script from the answers of the newest check, also after a send, in the yearly check and for a validation
  without a card. Those answers were the partner's own press too. Its `number` is null while no answer changed
  since plans have numbers.
- **Any fault, or no file for the checklist version:** `plan: null, full_checklist: true` and one log error with the validation's id
  and the codes (`no_script` if none could be made). It reads its own few columns and not `record.snapshot_in`, which raises for a
  checklist version that is gone.
- **`changed` is about the newest number only.** The plan before is made again by turning `plan_changes` back. Up to two answers are
  named with the words of the card, more are counted. A part that is gone is named by its title, because its number can be
  another part's now. After another type only that is said: the answers to the old type's questions are not kept.
