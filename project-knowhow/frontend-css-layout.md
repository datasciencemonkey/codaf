# Frontend CSS Layout & Visual QA Know-How

Verified while fixing the PR #93 History rail overflow and auditing every view in real headless Chrome
(1440×900 and 1024×768, dark and light, sidebar expanded and collapsed).

## The global `button` rule is a layout rule, not just a skin
- `styles.css` gives every `<button>` `display: inline-flex; align-items: center`. Any component that
  renders a `<button>` as a **card** (History items, palette rows, nav items) inherits that.
- In a `flex-direction: column` button, `align-items: center` sizes each child to its max-content width
  and centres it. A `white-space: nowrap` title therefore grows to its full text width and spills out of
  **both** sides of the card; `text-overflow: ellipsis` never triggers because the child itself is wide.
  Fix: `align-items: stretch`, `min-width: 0`, `max-width: 100%`, `overflow: hidden` on the button, and
  `display: block; min-width: 0` on the ellipsized children.
- `button:hover:not(:disabled)` is specificity (0,2,1). A selected state written as `.x.is-active` is
  (0,2,0) and **loses on hover** (the active chip/tab/card drops its tint under the pointer). Always pair
  it with `.x.is-active:hover:not(:disabled)`. `frontend/src/styles.test.ts` guards the known ones.

## Flex-basis in a column is a height
- `flex: 1 1 200px` on a child of a `flex-direction: column` parent sets a 200px **height**. Metric and
  Progress carried a row-oriented basis and rendered a tall blank gap inside Card bodies. Give such
  components `flex: 0 0 auto` and apply the basis only under `.codaf-a2ui-row > …`.

## Wide content
- A `max-width: 72ch` on the whole Markdown block clipped GFM tables even when the card had room. Cap
  prose children (`p`, headings, lists) instead and let tables/code use the card width.
- In a too-wide table every column shrinks to min-content and hyphenated tokens (`ap-southeast-2`)
  break mid-word. Single-token cells get `codaf-cell-token` (`tableCellClass()` in `A2UISurface.tsx`)
  and `white-space: nowrap`; inline `code` in cells is nowrap too. The wrapper scrolls sideways and
  shows edge shadows (scroll/local background-attachment) so a clipped column reads as "scroll".
- Classes referenced in TSX but missing from the stylesheet fail silently: `.codaf-code-pre` (run
  reports) was unstyled and pushed the Factories page ~470px past the viewport. `styles.test.ts` fails
  on any `codaf-*` class a component renders that `styles.css` does not define.

## Breakpoints must account for the sidebar
- Viewport media queries ignore the 244px/60px rail. Two-column Chat + History needs ~880px of
  workbench: stack it below 1180px only when the rail is expanded (`.codaf-shell:not(.is-rail-collapsed)`)
  and below 996px always. The same pattern drives the Settings readiness checklist (4 → 2×2 tiles).

## Nested sections
- `SetupPanel` and `PreferencesPanel` are full `.codaf-section` cards when standalone. Inside the merged
  Settings section they rendered a card inside a card; `.codaf-section .codaf-section` flattens them.

## Visual QA harness (keep it outside the repo)
- Seed realistic data (long History titles, unbroken identifiers, GFM tables, planner cards, run reports
  with 64-char hashes) and drive the live `DualListenerServer` + pgserver from scripts in `/tmp`.
- `page.screenshot(full_page=True)` paints sticky elements (History rail, chat composer) mid-document.
  For full-length captures grow the viewport to `scrollHeight` instead, and take a separate
  real-viewport "fold" capture to see sticky elements as users do.
- A DOM containment probe (every descendant's box inside its card; `scrollWidth <= clientWidth` on the
  page) catches overflow that is easy to miss by eye. The CUJ (`tests/test_e2e_playwright_cuj.py`)
  runs it on every view and asserts the History title is ellipsized inside its card.
- First-turn race found by the real browser, not jsdom: the 202 turn response sets `conversation_id`
  while `turns` is still empty, which re-armed the one-time reload restore; its late GET of the
  not-yet-persisted conversation wiped the streamed turn. A live submit now disarms the restore.
