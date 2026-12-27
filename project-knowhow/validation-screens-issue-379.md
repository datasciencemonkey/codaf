---
description: The validation screens (#379). Where the next step is done, how a page stays current without a timer, the shared CSS that leaks into them, and how to see every stage on the fake backend.
---
# The validation screens (#379)

Code: `frontend/src/validation/`, `frontend/src/api/validations.ts`. Tests: `screens.test.tsx`,
`models.test.ts`, and the partner build's half of `test_floor_agent_panel_in_real_chrome`.

- **See every stage:** `npm run dev:fake`, then `#validations/<id>?fake=validations`. The ids are the
  steps: `describe upload diagram reading points type prove fix review sent`. `?fake=firstRun` is an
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
- **Imports:** shared parts of `floor/` only (`StateMark`, `ConfirmButton`, the route). `HoldButton`
  and `tracks.ts` belong to the developer screens.
