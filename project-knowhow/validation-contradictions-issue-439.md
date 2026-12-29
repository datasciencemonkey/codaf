---
description: What spoke against an item earlier (#439) - where the package's `earlier_contradictions` come from, every way an answer stops counting, what clears an item, and what to keep when you add a new way
---
# Evidence that spoke against an item (#439)

Code: `no_longer_counts` in `backend/codaf/validation/compared.py`, `_earlier_contradictions` in
`package.py`, `_fix` in `validation/next_step.py`. Tests: `tests/test_validation_package_w7.py`.

- **The rule: whatever ever spoke against an item is in the package.** It is under the item while it
  counts, and in `earlier_contradictions` after that, never in both. The list blocks nothing.
  `World.told` in `tests/test_validation_order_w9.py` holds random orders of changes to the rule. Run it
  with more `SEEDS` after any change to what counts.
- **Nothing extra is stored.** Answers are only ever added, so the list is worked out from them. If you
  delete observations one day, or start to change them, the list loses entries without an error.
- **A new way for an answer to stop counting needs its own words** in `_replaced`. Without them it says
  "A new check was started after this", or the entry is missing for the newest check.
- **Also checks that were sent are looked at.** A package in the outbox may never have reached Databricks.
- **"The same evidence" is the file's bytes, the commit, or the User-Agent.** A new check copies files under
  new ids, so an id is not enough.
- **A removed file can be here under another name (#509).** Compare bytes, not ids or names: `file_id` of an earlier
  entry is then the file in this package while `name` is the old one, and the page links the two with both answers. Such
  a file is not in `withdrawn_files`. One changed byte makes it another file: that way around is open.
- **The same bytes keep their first answer (#533).** `record._take_over` runs before work is planned and copies the
  answers of an earlier upload to the new file (`compared.from_same_bytes`). `from_file` in the evidence says so. After
  that the file is like any other: only other words, another reader or "Check everything again" ask once more. With
  another description or reader since, only what spoke against an item comes back, until it is asked again.
  - A code bundle goes by its commit: `_bring_back_code` does it, and does not ask again what it brings back for one.
  - A demo gets its moments back too, with what the partner said to each. An answer stays about the moments it was given
    with (`_taken_over`): the same set confirmed again asks nobody, another set is compared again. If they have to be read again,
    `moments_to_come` holds the answer until they are confirmed: the first moments are no new question, a later change is.
  - Open: the confirmed moments of a removed clip are words for every clip in later checks. So going to another partner
    type and back asks again about the clips that are here, as after any change of words.
  - A yearly check looks back no further than its own start.
  - A finding stays also when the new kind of file cannot prove the item. Then nothing asks again; only removing it helps.
  - Removing a file deletes no answer and no object in the volume: the file stops counting. So nothing extra is stored.
  - To test it, use a reader that says no once and then yes (`Fickle`). One that always says the same cannot show the fault.
- **A type changed and changed back can leave no check of the other type.** `confirm_track` uses a check without
  answers again. So the reason comes from `track_confirmed_at`, not from the checklists of the checks.
- **Going back to earlier code brings back what a check before found against an item at that commit** (`_bring_back_code` in
  `record.py`, #513). A new check copies only the answers that count as it opens, and those about code that was changed in
  between do not. They come back once the commit is known, and are asked again (`ask_again`). What spoke for an item does
  not come back: in a yearly check that failed to look, last year's yes would prove the item.
- **The newest commit may never be known (#552).** A repository that is gone fails its look-up for good, and then the check
  has no commit. The last commit of that code that was read stands for it (`_commit_in_use`), found by the code's name:
  the repository in small letters, or the bundle's bytes. Only what spoke against an item counts then, also what this same
  check had found. `Basis.commit_is_known` says which of the two it is. A new way to reach a check without a commit has to
  call `_bring_back_code`. The yearly check does too: last year's package can have gone out with a no to an item's
  question, and this year the answer is yes.
- **The step never says "show it another way" for such an item**, because more proof does not clear it. It asks to make the
  repository public, and after two tries names the other way out: the repository that the code is in now.
- **To repeat a rare failure of the random-order test:** keep the seed and the list of changes. A seed alone is not the same
  twice, because readers run at once. Force that order, and vary the seed for the details.
- **Then ask: could the partner send in that state?** One such failure looked like a detail of the words, and was a known
  problem that was forgotten (#551).
- **The check in that test must not use the code's own rule.** It would then be wrong in the same way, and pass. Work out
  what must hold from what was done and answered.
- **An item keeps the title of the checklist it was judged by**, because this check's list may not have it.
- **More proof never clears an item, so the step's words say what does:** a file counts until it is removed,
  code needs a new check, and logs count for 14 days (`log_checks.WINDOW`), also those from before the fix.
- **Saving the same source again is `source_unchanged` in the API.** `record.set_source` itself only answers
  False, and still keeps the commit and the review.
- **On the page:** `WayOut.tsx` has the way out, also in the checklist's rows. `againstOf` picks the one main action:
  Remove once something else shows the item, an upload before that, "Check my latest code" for code.
- **To see every way out:** `npm run dev:fake`, then `#validations/fix?fake=validations`, or `fixDiagram`, `fixCode` and
  `fixLogs` with `?fake=validationWaits`. The fake's seeds share their file objects: replace one, never change it.
