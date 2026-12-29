---
description: The yearly check of a validation (#531) - what starts by itself in it, the one rule that a step never asks for a press the page does not have, where that rule is tested, and how the partner is told once
---
# The yearly check, and a step without its press (#531)

Tests: `tests/test_validation_yearly_531.py`, and `World.offered` in `tests/test_validation_order_w9.py`.

## Why it stopped
- **Work starts from an event, and the yearly check had none for the logs.** They are searched when the partner type or
  the User-Agent is set. In a yearly check both are there already. The repository had the same gap: giving it again is
  refused as `same source`. `open_renewal` now makes the event `cycle_copied`, like every other new check.
- **The date alone starts no review of the code.** It costs many model calls, and the partner may never come back. The first
  upload of that check starts it, or a press on Check, once and on the newest commit then (`first_review` in `record._plan`).
- **Two sentences were each true and did not know of each other.** The step said "Check again". `check_note` said that checking
  again brings nothing, and the page shows it in place of the button.

## The rule: whatever the step asks for, the page offers, and the press does something
- **On the server it is `asks_for_check`**: words that ask for "Check again" take the note away. It reads the words, so
  a new step is covered without a list to keep.
- **`World.offered` holds it**, for each state of the random orders, all partner types, and logs that work, have no warehouse,
  no rows, no access, or fail for some items. A new step code or a new "do this" gets a line there.
- **A button that starts nothing is no offer.** The step said "check your logs" while the same row slept for other items
  without rows. A row answers an item once, so for up to a day a press changed nothing. `compared.answered_against` finds such a row
  and Check starts another in its place.

## What the partner is told
- **Once for each package that was sent**, in `record.raise_alert`: the start of the yearly check, or that a package ran out,
  whichever comes first. The second is stored as seen. The next send closes what is still open.
- **It is called the yearly check, never a renewal.** The record's own words (`renewal`, `lapsed`) stay inside.
- **The logs answer before the partner showed anything**, so `needs_new_evidence` waits until a demo is here and its points
  are answered. What speaks against an item is told at once.
- **The earlier package has no download in a new check** (#515): the record of the newest check decides, so the page shows no
  button and the agent is told why. After the next send the page is about the new package, and "I told them" starts again.

## Cost
- At the date, when the owner is signed in: one search of the logs, a few SQL statements. With the partner's first act: one review
  of the code, if there is a repository.
  A check for a question from Databricks still asks no model.
