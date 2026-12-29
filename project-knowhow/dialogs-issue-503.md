---
description: The rules every dialog of both apps shares (#503) - what makes the page behind it inert, how the focus stays in and goes back, what one dialog over another does, and what a sandboxed frame keeps from the app
---
# Dialogs (#503)

Code: `useModal.ts` and `Modal.tsx` in `frontend/src/components/`, used by `Overlay` (the Agent sheet, Connections,
Guardrails, a whole page of the package) and by `CommandPalette`. Tests: `modal.test.tsx`, and
`_keeps_the_keyboard` in the validation journey in real Chrome.

- **A new dialog uses both, or `Overlay`.** `ModalHost` puts it into `document.body`, so "the page behind it" is
  every other child of the body. To make only its neighbours in the tree inert does not work: the agent
  panel puts `inert` on the stage and takes it off by itself.
- **The host of an `Overlay` has the class `fp-shell fp-over`:** the shell's buttons and type, with no box. Never look for
  "the shell" by that class; there can be two. Use `data-testid="floor-shell"`.
- **The dialog that was opened last is on top and has the keys.** So all have the same `z-index`, and the order in the body decides.
  Escape has one handler, on the document, while a dialog is open. A control inside that uses Escape itself
  calls `stopPropagation`.
- **Tab goes round by two empty controls at the ends**, not by a key handler: a key in a sandboxed frame never
  reaches the app. The first or last control is found by trying: `focus()`, then look if it has it.
- **Order when it closes:** the page is freed in a layout effect, the focus goes back in an effect. Earlier, React puts the focus
  back into the dialog, because that is where it was when the render began.
- **The focus goes back only if it went with the dialog.** If the opener is gone it is on nothing, and the page's
  own rules apply ("when the focus is on nothing"). A dialog that gives way to another hands on where it came from.
- **Code that moves the focus on the page has to wait until the dialog is closed.** `focus()` on something inert does
  nothing and says nothing. So the palette closes with `flushSync` before it runs a command.
- **Accepted limit: Escape does nothing while the focus is in the page of a package**, after a click in it. The frame has an
  empty `sandbox` and Chrome tells the app of no key there, also not for a native `<dialog>` or a `CloseWatcher` (tried).
  Tab leaves the frame, then Escape works. To take the focus away again would stop Page Down and copying.

Measured in a visible tab, before and after this change: the sheet is fully there 0.2 to 0.3 seconds after the press,
the first time and later, also with a page of 4,000 tables. In a tab in the background the browser slows the timer, which is what was
seen in #497. After Escape, 8 of 8 presses in the first 180 ms reached the app, and 36 of 36 presses that had to
scroll first opened the page: the frame that caught them only shows its start since #512 and takes no press.
