---
description: A click can land between what React drew and its effects; never reset what a person picked in an effect.
---
# A pressed stage that was taken back (#379)

`useEffect(() => setPicked(null), [view.stage])` also runs when the page first loads, and always some time
after the buttons are on screen. A press in between was taken back without a word. In tests this looked
like a flaky `findByRole`: it can find the button in that gap when the machine is busy.

- Reset picked state while rendering (keep the last value in state and compare), or with a `key`. Not in an effect.
- To test the gap every time: set `IS_REACT_ACT_ENVIRONMENT = false` and press from a `MutationObserver`,
  which is called after the draw and before the effects. Inside `act()` the gap does not exist.
