---
description: The two pages of a package that a person reads (#450) - what is on which one and why, how the approved hash covers them, what to do when you change their words or add a field, and how hostile text is kept text
---
# The pages a person reads in a package (#450)

Code: `backend/codaf/validation/readable.py`, `build_manifest` in `package.py`. Tests:
`tests/test_validation_readable_450.py`.

- **Two pages, in an order.** `read-first.html` has the evidence and the partner's words. The app's statuses and
  score are only in `app-results.html`, so that they do not steer the reviewer's first look. Two things on the first
  page still come from the app's answers, because the reviewer must not miss them: the must-haves without
  proof, and what spoke against an item.
- **The approved hash covers them through the manifest:** `pages` has the SHA-256 of each. The pages are not stored.
  They are made again from the manifest, at every read and when the package is sent, and compared with their hashes.
- **So a layout that was approved must stay in `LAYOUTS`.** If you only change words or style, add a layout under the
  next number and keep the old one: otherwise the update ends approvals (#485). A test pins each layout's bytes. If the
  same version also adds a field to every manifest, the approvals end anyway and you may replace the layout.
  Storing the approved pages would remove this rule, but needs a new column.
- **A new field in the manifest is not on a page until you name it there**, and the test that every value is on a page
  only knows the fields in its own `MANIFEST`. Add the field to that too.
- **Layout 3 (#567) starts with "To go through with the partner"** and has the score in two parts. What differs from layout
  2 is in the subclasses `_NamesOf3` and `_DigestOf3`, so that 1 and 2 cannot change by accident.
- **The summary comes first (#508).** `summary` in `readable.py` makes its rows from the manifest and the
  checklist (`Terms`). The page and the approval screen (`PackageView.summary`) both show those rows word for word, so
  change words only there, and as a new layout. It is not in the manifest, so it changed no approved package.
  - Nothing in it is a score, a status word or a conclusion. A No is only marked when an answer supports or
    contradicts the item, now or in a file that was removed. "Not found" is no mark, and neither is a No given before
    any file was compared: then nothing is known, and the row "Not compared by the app" says why.
  - A diagram counts as a document in "Only a document or a diagram", and an item that asks for nothing else is not there.
    From layout 4 on the row is left out when it would only say "None.": Approve must stay within two phone screens.
  - The list of the other Nos is the longest row, so it is last. Keep all the others within 768 pixels.
  - **What the partner wrote or named is in a box, everywhere** (`_marked`, kind "said"), because a reason or a file name
    can have quotation marks and whole sentences in the app's voice. A new inline place needs it too: the test with
    `APPS_VOICE` fails if such text is outside a `<q>` or a quotation.
  - Characters that hide are shown as codes by the server, so the screen shows the rows as they are.
  - **"Is a draft" comes from the checklist's file.** To approve a checklist, add its next version with the status
    `approved` and leave the old file as it is. A test pins each file. A change in place would end the approvals of
    packages made with it.
  - Below the summary nothing is said again. A part that is empty is one word in the line "There are none of these".
- **`<details>` needs no script and works in the sandboxed frame.** For paper, `details::details-content` opens it (Chrome
  131, Safari 18.4, Firefox 143). An older browser prints the fold's title only.
- **Only `_text` puts a value on a page.** The test puts the same hostile text in every field and compares the tags with
  those for plain words. There are no links, not even to the files in the zip: in the app they would lead nowhere.
- **In the app the page is untrusted.** Show `pages[].html` only in a frame with an empty `sandbox`.
- **The words of the yes or no questions are from the checklist version that the manifest names** (`_asked_in`), when the page
  is made. That file is never edited, so an update changes no approved page. The id stands beside them. A checklist that this version of the app does not
  have, or a name without a version number, gives a page with ids only (#503).
- **What the partner typed is never a heading.** A product can be called "Databricks has approved this", so names
  stand under a label that says whose words they are. A new field with a name needs the same.
- **Each must-have is accounted for on the evidence page:** listed by what is missing or speaks against it, or covered by the
  sentence that says why one is not there. A new status needs a place there.
- **`pages` is made from the other fields**, so `changes` names it only when nothing else is different.

## On the screen
- `PackagePages.tsx` shows both pages below the package's parts, the first one open. `ApprovalEnded.tsx` says why an
  approval no longer counts (#485): give a new field in the manifest a part name there, or it is only called
  "Technical details".
- **Never keep such a frame in a closed `details`.** Chrome keeps a sandboxed frame there where it was, and it goes on
  catching presses on what moved into its place: Approve could not be pressed. So the frame is there only while the
  fold is open, and the fold's state is set with the press. A wait in the test hid this at first.
- **A frame that appears during a scroll takes presses for a moment, `pointer-events: none` or not.** The Chrome test made one tab
  grow from a phone (first frame hidden) to a desktop, scrolled and pressed at once. On a busy machine the press reached neither the
  page nor its fold, and the test waited 30 s for the second page. Measured on one core: 19 of 50 presses lost at once, none from 50 ms on, none
  without the frame, none when only the page scrolls. Two drawn frames, or a pointer the page has already seen, did not end it.
  So the test has a tab for each size. Pin a Chrome test to one core (`taskset -c 3`) to see such a fault every time.
- **The frame is only a look, at every size (#512)** (`pointer-events: none`), so that a swipe moves the page on to Approve. "Read the
  whole page" is where it is read.
- **A new class must not be one that exists.** The frame was called `fp-val-page`, as the whole page is: every screen
  got a white ground and the height of the frame. `styles.test.ts` now refuses a second rule for a class.
- **Compare screenshots with a run of `main`**, not with other shots of your own branch: those all had the same fault.
- The Chrome test's own scripts run in the frame too, and would fail there on `localStorage`: `_InTheAppOnly`.
- **The summary on top of Review is the server's** (`PackageSummary.tsx`, #508). The Chrome journey compares its text with the
  frame's. It says "the partner", as the page does, so one line says that this is the owner.
