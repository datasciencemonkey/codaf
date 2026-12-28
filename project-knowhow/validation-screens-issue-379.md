---
description: The validation screens (#379). Where the next step is done, how a page stays current without a timer, the shared CSS that leaks into them, and how to see every stage on the fake backend.
---
# The validation screens (#379)

Code: `frontend/src/validation/`, `frontend/src/api/validations.ts`. Tests: `screens.test.tsx`,
`models.test.ts`, and the partner build's half of `test_floor_agent_panel_in_real_chrome`.

- **See every stage:** `npm run dev:fake`, then `#validations/<id>?fake=validations`. The ids are the
  steps: `describe upload diagram reading points type prove fix review approved sent`. `?fake=firstRun` is an
  install with no volumes yet. The fake has no video to serve; route
  `**/api/validations/*/files/*/content` to a clip, with Range replies or seeking does nothing.
- **The next step is done inside its box** (`NextStepDesk`). The server's words are its heading, and
  `primary` on a form is what makes its button Lava. Below the box every form's button is ink, so one
  Lava fill holds by itself.
- **No timers.** `useValidation` reads on opening, on a `changed` frame, on focus and after a write. A
  write's own frame can arrive before its reply: a read that began before the reply is dropped and
  done once more, or the page would step back.
- **A new part that answers `not_available_yet` needs no work here:** `Outcome` says it calmly. Never
  handle that code by itself in a form.
- **The User-Agent is parsed twice**, in `userAgent.ts` as it is typed and on the server. Only the
  product name is sent, so either server version takes it. Change both together.
- **Questions:** a "no" is the only answer that changes the list, so only facts with an item still
  open are asked. A new fact id needs a line in `questions.ts` `WORDS`, or it is never pre-answered.
- **Shared CSS that leaks in:** `styles.css` gives every `input` a 190 px `min-width` (radios too), and
  on phones `floor.css` puts `.fp-next-action` in a named grid area. Both are undone in
  `screens.styles.css`.
- **Imports:** shared parts of `floor/` only (`StateMark`, `ConfirmButton`, the route). `tracks.ts`
  belongs to the developer screens. `HoldButton` is in `components/`, its styles in `floor.css`.
- **The package on screen is never swapped by a read.** `PackageDesk` keeps the one that was shown and
  approves its hash; a newer one is announced and shown on a press. A write to the package answers
  with the package, so the validation is read again after it.
- **A send with no clear answer is asked about, not guessed:** the package is read again, and only if
  it is not `written` does the page say it does not know. Sending again is safe on the server.
- **Every write about a package names the hash on screen**, and `send` asks for the package first: another
  tab may have approved a different one while this tab's reads failed. `useReading` keeps the last good
  view, so never let its `view` alone allow a send; look at its `error` too.
- **"Sent" belongs to one check.** `NextStepDesk` keeps the package that went out and compares its check
  number: the page stays open when a new check starts. If another tab's package went out first
  (`no_open_cycle`), the server's words stay above what was sent, and nothing is offered to send.
- **Every field `build_manifest` writes is on the page.** `packageFields.test.tsx` reads the builder's
  source and fails on a new one. A repeated check is
  only called that: never say why, also not under the technical details.
- **The chat's card comes from the open page.** `useStepCard` hands it to FloorShell, which puts it in
  AgentPanel's one `card` slot, so it reads nothing itself and the panel knows nothing of validations.
  Its link is outside the A2UI card: the catalog's `openUrl` takes only https links to other sites.
- **Names go through `nameText`** (product, partner, file): a hidden or right-to-left override character shows
  as its code point, as in the rest of the app. A joiner (U+200C, U+200D) stays only
  after a letter of a script written with joiners, or between emoji; a variation selector only after an
  emoji. The rule is in `words.ts`, apart from the developer app's `revealHidden`. Only on the screen;
  nothing saved or sent changes.
- **Who supplied an answer** is the last line of the partner's own claim (`colleague.ts`); the record
  has no field for it. A new claim replaces the one before it, so the form starts from that one.
- **What the background work waits for is worked out in `waits.ts`**, from `work[]` and `comparison`. The
  step's own words come first: `ChecksPanel` shows only what they do not say, so a new sentence of the
  server for a pause needs a look there, or it is said twice. Nothing asks the server when a pause is
  over: the `changed` frame does that, and the time on screen is only words.
- **`comparison` stays set while the comparison is paused**, and is null while only the logs are waited for.
- **`failed_items` has codes, not words.** A new code of the log checks gets the general sentence in
  `waits.ts` until it has its own line in `WHY`. Never show a code, and never log `needs`: it can name
  the owner.
- **A pause is told once:** `SUBJECT` in `waits.ts` has the beginnings of the server's sentences for a pause,
  because the server adds such a sentence to other waits too. A test compares them with the server's source.
- **`not_compared` also has what is only not compared yet.** `gapsOf` leaves out what a row still works on or
  waits for. In the package everything is shown, open, before the approval; null is an older package.
- **`check_note` takes the place of "Check again"**: null shows the button, text shows the note. The server leaves it
  null when a search of the logs failed. "Check my logs" at an item stays, because it only searches the logs.
- **No package during `check_again` in the review stage.** The server's words can say "you can still send", so
  the step adds that the package comes after the check. After a check that failed the step moves on by itself.
- **The title can have the count already** ("3 of 8 items done."), also when the server adds a pause to it. `COUNT`
  in `NextStepDesk.tsx` knows it, and the lines below then leave it out.
- **Item ids can be older than the checklist:** `titlesOf` in `words.ts` gives titles, and says how many are gone.
- **A test about a time runs at noon:** just before midnight "in 5 minutes" names the next day.
- **A wait can end with "check again."** when a person has to start a warehouse or ask for access. `asksToCheck`
  knows it by those words, a test holds them to the server's, and the step then has the button.
- **To see every wait:** `npm run dev:fake`, then `#validations?fake=validationWaits`.
- **What the review is based on is written twice** (#449): `framework.ts` and `agent_state.py`. A test compares
  them. The wording is held to Databricks' public review page for each type; never say that a checklist covers the framework.
- **What to record** (`recording.ts`): the checklist says which items count and what proves them, and `FILM` has the
  words for the camera, because an item's `ask` also asks for code and documents. A new item that a demo can show needs
  a line there, and a new question one in `WHEN`, or a test fails. On screen it goes under "Also show", with its `ask`.
- **The plan never hides what may apply and never says "enough"**: following it must not lead to a second recording.
- **It asks only while no question has an answer**, so never a fourth. `COMMON` has the ones for most products.
