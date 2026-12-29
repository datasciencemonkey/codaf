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
  - A code bundle goes by its bytes (`_CODE_OF`), and what a check before said about it is not asked again.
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
- **One rule for the code (#560):** what the last code that was read said against an item counts until the code named now
  was read for that item. The name of that code, and why nobody could read it, do not matter. `status._of_the_code` is
  the only place that decides it. An answer of this check about the commit named now decides alone. Without one, the last
  answer about the same code and the last one about any code both count, if they speak against the item.
  - **Never copy or "bring back" such a finding where code is named, a check starts or a type changes.** Three faults of this
    kind (#551, #552, #560) were each a place that forgot to. `record._with_the_code_before` reads the answers of all
    checks each time. A copy counts only for the same commit.
  - **An item, not a check, is read.** A review that stopped half way counts for the items that it answered. An answer that
    cannot be used is no reading.
  - **"The last code" is the one that was named last, not the one with the newest answer** (`_NAMED_AT`). Going back to code
    may ask no model again. A yes is only about the check that has it.
  - **Which code** is the repository in small letters, or the bytes of a bundle. A removed bundle says nothing any more, so
    what a repository said before it counts again.
  - **A yes proves nothing about code that was not read.** One exception: this check brought it along for the same code, and
    the look-up of the newest commit has not worked (yet).
  - **A mistake in the name is put right by correcting it.** Naming the same repository again gives up a commit that does
    not exist (`set_source`).
  - `compared.of_older_code` says which answers are about other code than the one named now. The package gives those a
    `commit_sha` of their own. They hold no yearly date if no code is named (`never_looked_at`).
- **The step never says "show it another way" for such an item**, because more proof does not clear it. What it asks
  for depends on why the code was not read: the name or a public repository only where that can be the cause. After two
  tries it names the other way out, the repository that the code is in now. A wrong name is asked for at once.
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
