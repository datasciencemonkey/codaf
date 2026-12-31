---
name: PartyFact Floor
description: The owner's factory floor, drawn as a plan rather than a dashboard (Floorplan S0 shell).
colors:
  oat-canvas: "#f9f7f4"
  oat-rail: "#eeede9"
  surface: "#ffffff"
  surface-subtle: "#f9f7f4"
  navy-ink: "#0b2026"
  ink-secondary: "#303f47"
  ink-muted: "#536870"
  rule: "rgba(107, 128, 136, 0.34)"
  rule-strong: "#bcc6ca"
  lava: "#ff3621"
  lava-hover: "#ff5f46"
  lava-ink: "#bd2b26"
  on-lava: "#0b2026"
  ok: "#007a53"
  ok-border: "rgba(0, 122, 83, 0.32)"
  warn: "#8a5800"
  warn-border: "#a86b00"
  err: "#b42318"
  err-border: "rgba(180, 35, 24, 0.3)"
  hit: "#0b2026"
  agent-claude: "#00875c"
  agent-codex: "#2272b4"
  stop: "#a86b00"
  grid-dot: "rgba(11, 32, 38, 0.1)"
  topbar-glass: "rgba(249, 247, 244, 0.88)"
  panel-glass: "rgba(255, 255, 255, 0.94)"
  scrim: "rgba(11, 32, 38, 0.4)"
typography:
  next:
    fontFamily: "DM Sans, -apple-system, BlinkMacSystemFont, Segoe UI, Roboto, sans-serif"
    fontSize: "22px"
    fontWeight: 500
    lineHeight: "28px"
    letterSpacing: "-0.01em"
  title:
    fontFamily: "DM Sans, -apple-system, BlinkMacSystemFont, Segoe UI, Roboto, sans-serif"
    fontSize: "15px"
    fontWeight: 500
    lineHeight: "24px"
  body:
    fontFamily: "DM Sans, -apple-system, BlinkMacSystemFont, Segoe UI, Roboto, sans-serif"
    fontSize: "13px"
    fontWeight: 400
    lineHeight: "20px"
  label:
    fontFamily: "DM Mono, ui-monospace, SFMono-Regular, Menlo, Consolas, monospace"
    fontSize: "11px"
    fontWeight: 500
    lineHeight: "16px"
    letterSpacing: "0.08em"
  data:
    fontFamily: "DM Mono, ui-monospace, SFMono-Regular, Menlo, Consolas, monospace"
    fontSize: "13px"
    fontWeight: 400
    lineHeight: "20px"
    fontFeature: "tnum"
  tag:
    fontFamily: "DM Mono, ui-monospace, SFMono-Regular, Menlo, Consolas, monospace"
    fontSize: "11px"
    fontWeight: 500
    lineHeight: "16px"
    letterSpacing: "0.08em"
rounded:
  none: "0px"
  radius: "3px"
  radius-lg: "6px"
spacing:
  space-1: "4px"
  space-2: "8px"
  space-3: "12px"
  space-4: "16px"
  space-5: "24px"
  space-6: "32px"
  space-7: "48px"
  space-8: "72px"
  bar-h: "56px"
  floor-w: "720px"
  agent-w-dock: "400px"
components:
  next-action:
    backgroundColor: "{colors.lava}"
    textColor: "{colors.on-lava}"
    typography: "{typography.body}"
    rounded: "{rounded.radius}"
    padding: "0 16px"
    height: "36px"
  next-action-hover:
    backgroundColor: "{colors.lava-hover}"
  outline-button:
    backgroundColor: "transparent"
    textColor: "{colors.navy-ink}"
    typography: "{typography.body}"
    rounded: "{rounded.radius}"
    padding: "0 12px"
    height: "32px"
  outline-button-hover:
    backgroundColor: "{colors.surface-subtle}"
  icon-button:
    backgroundColor: "transparent"
    textColor: "{colors.ink-secondary}"
    rounded: "{rounded.radius}"
    size: "32px"
  row:
    backgroundColor: "transparent"
    typography: "{typography.body}"
    rounded: "{rounded.none}"
    padding: "8px 0"
    height: "44px"
  tag:
    textColor: "{colors.ink-muted}"
    typography: "{typography.tag}"
    rounded: "{rounded.radius}"
    padding: "0 4px"
    height: "18px"
  overlay-panel:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.navy-ink}"
    rounded: "{rounded.radius-lg}"
  top-bar:
    backgroundColor: "{colors.topbar-glass}"
    padding: "0 24px"
    height: "56px"
---

# Design System: PartyFact Floor

Scope: the Floor, the app's working screen since S9 (#249), at `#floor` (`frontend/src/floor/`, every class `fp-*`); the old workstation, Home and Launch are gone. Since #271 a new Home (`#home`, `floor/home.styles.css`) sits in front of it as the drawing set's cover sheet, reached from the brand and ⌘K. Both are the developer view, which only a server with developer mode on has; the bare URL opens the validation view (`#validations`, #378), or Home (#301) for an owner who chose the developer view. Tokens live in `frontend/src/styles.css` `:root` and `:root[data-theme="dark"]`; the rest of `styles.css` (the `codaf-*` rules) now skins only what the Floor does not draw itself: the A2UI replies in the agent panel, the Command Palette and the hidden Browser Terminal (`--console-*`), and a guard test fails on any `codaf-*` rule nothing renders. The detector (`cell/eventDisplay/`) carries its own sheet, `eventDisplay.styles.css`: its `--pf-*` palette on the token-only `.pf-tokens` and the `.pf-det-*` marks. Spec: `docs/superpowers/specs/2026-12-20-partyfact-floorplan-design.md` §5. Light and dark are both first class; every value above is the light value, dark values are in `.impeccable/design.json`.

## Overview

**Creative North Star: "The Floorplan"**

An operate-mode surface for the engineer who owns the install: what needs me, what is running, what shipped. It is drawn like an architectural plan, not a dashboard: one fixed working column laid on a registration dot grid, rows split by hairlines, mono for anything you would read off a drawing (labels, bay numbers, ids, counts, times), and exactly one Lava element on the screen, the next action.

It refuses the category default: no card grids, no KPI tiles, no sidebar, no status-pill soup. Hierarchy comes from a single Next line, section labels with mono counts, and the order of the rows.

**Key Characteristics:**
- Oat paper (light) or Navy (dark) ground with a faded 24 px dot grid.
- Hairlines, not containers; rows have no radius and no fill.
- One Lava fill per screen.
- State is a drawn shape plus a word, never colour alone.
- Calm motion on one 70 ms clock.

## Colors

Restrained: Navy and Oat neutrals carry everything; colour appears only as meaning.

### Primary
- **Lava** (#ff3621): the fill of the single next action, with Navy text (`--on-accent`; white on Lava is 3.6:1). Hover lightens to #ff5f46 so the Navy text gains contrast. As text, use Lava Ink (#bd2b26 light, #ff7a66 dark).
- **Your Turn** (`--turn`, aliases Lava): reserved for the moment a run turns to the owner, the ship's sweep, and an expired Databricks sign-in dot. Never a resting state. A card that arrives in Needs you has a Lava waiting ring for its first 2 s on screen, and one SVG ring pings out of it once (700 ms); the run's bay in Working is outlined in Lava with a Lava mark for the same 2 s. Then both are ink again.

### Neutral
- **Oat Canvas** (#f9f7f4 light / #0b2026 dark): the ground under the grid.
- **Navy Ink** (#0b2026 light / #f9f7f4 dark): primary text, the waiting ring, the shipped square (`--hit`), the switch when on.
- **Ink Secondary** (#303f47 / #c2ccd0) and **Ink Muted** (#536870 / #9fb1b8): row detail, then bay numbers, times, empty states. All pairs clear 4.5:1 (held by `styles.test.ts`).
- **Rule** (rgba(107,128,136,0.34)) and **Rule Strong** (#bcc6ca / #3a535d): hairlines; Rule Strong only frames the Next line and underlines links.
- **Grid Dot** (rgba(11,32,38,0.1) / rgba(249,247,244,0.08)).

### Semantic
- **Agent Claude** (#00875c / #00a972) and **Agent Codex** (#2272b4 / #4ba3e3): the state mark of a run in flight (starting, working, publishing) takes its agent's colour.
- **Stop** (#a86b00 / #ffab00): stopped runs.
- **Ok / Warn / Err**: connection dots, the joined hairline, PASS / WARN / FAIL verdict outlines, toast tones. Outline and text only, no tinted fills on the Floor.

### Named Rules
**The One Lava Rule.** Exactly one Lava fill on any Floor screen: the Next line's action. A resting "waiting for you" mark is drawn in ink, not Lava; if a second Lava element appears, one of them is wrong. On the first-run stage the Next line carries no action (the sign-in cards act inline), and the request beam's round send button becomes the one Lava fill once there is text to send. On Home the one fill is Open the Floor (Start the walkthrough while the first-run stage is up, #301): Home's Next line keeps its sentence, its action is a quiet text button, and its "Review" is dropped (the Floor is the review).

**The Shape-First Rule.** Every state is a shape plus a word; colour is the third signal, never the only one.

## Typography

**Words:** DM Sans 400/500 only. **Labels and data:** self-hosted DM Mono (`@fontsource/dm-mono` 400/500).

### Hierarchy
- **Display** (500, 56/60, -0.03em; 36/40 under 640 px, balanced, 11ch): the first-run headline "What do you want validated?" only. On that screen it, not the Next line, is the one oversized element.
- **Home display** (500, 80/96, -0.035em; 56/64 under 1180 px, 36/40 under 640 px): Home's display line (an h2 under the brand's h1), two sentences on two lines, the second in Ink Muted. The brand's 8 px type scale and 120 % headline leading; its lede is 20/32 Ink Secondary (16/24 on phones).
- **Next** (500, 22/28, -0.01em; 15/24 under 640 px): the Next line sentence and overlay titles. It is the screen's one oversized element (spec §1) everywhere but the first-run stage.
- **Title** (500, 15/24): the brand name, a waiting row's question. Shell base text is 15/24.
- **Body** (400 or 500, 13/20): rows, buttons, links, sheet lines.
- **Label** (DM Mono 500, 11/16, uppercase, +0.08em, Ink Secondary): section labels (NEXT, NEEDS YOU, WORKING, SHIPPED, sheet heads).
- **Data** (DM Mono 400, 13/20, tabular): bay numbers, counts, ids, commands, emails, times.
- **Tag** (DM Mono 500, 11/16, uppercase, +0.08em, outlined): the Dev mode tag and PASS/WARN/FAIL verdicts only.
- **Agent-written tag** (DM Mono 500, 11/16, uppercase, +0.08em, Ink Muted, not outlined): "Agent-written text", once per approval card, under the quotation rule that holds every agent-written string (S4).

## Layout

- **Top bar:** sticky, 56 px (`--bar-h`), three-column grid (brand / Connections centred / ⌘K, theme, Agent), 24 px side padding.
- **Stage:** grid of the 720 px Floor column (`--floor-w`) plus the 400 px agent-dock gutter (`--agent-w-dock`) with a 48 px gap, centred; padding 32 / 24 / 72. The gutter stays empty so docking never reflows the Floor. Below 1180 px the gutter is dropped and the dock will overlay. **One exception, the first-run stage (S6):** nothing docks before the first message, so the stage lends the gutter to the empty detector the request beam runs into; every other child of the column keeps 720 px, and the first send hands the composer to the dock (since #291 at the window's right edge).
- **Rhythm:** 4 px scale (`--space-1..8`: 4, 8, 12, 16, 24, 32, 48, 72). Sections sit 32 px apart.
- **Next line:** grid 56 px label / text / action, min 72 px tall, Rule Strong above and below.
- **The row (#293, `row.styles.css`, `Row.tsx`, `rowModel.ts`):** every list of runs is one row with seven slots, always in this order: number, status glyph, `owner/repo` · what, state or track, links, time, actions. One grid, 28 / 40 / 1fr / auto (number, glyph, what, time), so those four stand in the same columns down the whole Floor: Needs you's cards and receipts, the Working bays, the Shipped and Stopped ledger, the repo lanes (which leave the repo off) and the Archive. Under the head, a second line holds the state or track, then the links, then the actions at the far end; under that, a body (a card's ask, a focused bay's detail). Sections differ only in what they fill and in density:
  - **Open** (Working, Needs you, Archive): the head at 15/24 (repo 500 Ink, what 400 Ink Secondary), then the second line. 12 px padding.
  - **Line** (Shipped, Stopped, receipts): 13/20, the second line folded into the first before a 64 px time column; 44 px tall. GitHub's final word on a PR is a 10 px drawn mark and a mono 12 word after the link: an Ok check and "Merged", or a muted cross and "Closed"; open says nothing. A stopped row says where it stopped in words; a shipped later attempt says "2nd try".
  - **Focused:** the head becomes the Title (22/28, the repo on its own line), the glyph column takes the conveyor at twice its size, and the detail spans from the glyph column.
  - **Phone:** 24 / 28 / 1fr / auto; an open row puts the repo over what it checks; the second line and the body start under the glyph (a card's body and a focused bay's detail at the row's whole width).
  - **A queued run the Gate holds** (#302, `held_reason`) says why in the backend's own sentence in place of its place in line; a sentence too long to stand beside the track wraps under it. When the owner can lift the hold, its button is on the row before Cancel (Sign in, Connect GitHub, Resume): a quiet action outlined in Rule Strong, never Lava. A run that needs the owner counts as needs you, not as working, in the lane header and chips; the Working header counts what works and says the rest in mono words before the count ("2 need you").
  - **An attempt chain is one row** (#293, `parent_run_id`): the newest attempt carries it ("· 2nd try"), the attempts it retried are lines in its open bay ("Earlier tries"), and none is a row of its own under Working or Stopped.
- **Approval card (Needs you):** the row with a frame round it. The frame overhangs the column by its own padding (13 px; to the screen's edges on a phone), so its number, waiting ring, `repo · ask` and time stand in the row's columns; the body, error and actions sit under the title. Cards stack with a 12 px gap.
- **Breakpoints:** 1179 px (no dock gutter; the dot grid recentres), 860 px (Connections loses its names), 640 px (phone: 16 px margins; a bay drops its Cell glyph and runs at 13/20; a ledger row puts PR, evidence and verdict on a second line; a focused bay becomes a full-screen sheet under the bar; the NEXT label sits beside its sentence with the action under it; overlays go full-screen; top-bar controls become 44 px).

## Elevation & Depth

Flat. Depth is hairlines and one glass layer.

- **Glass:** the top bar only (`--topbar-glass` 0.88 alpha, 20 px blur, saturate 1.2), with a solid Canvas fallback when `backdrop-filter` is unsupported. The agent panel will use `--panel-glass` at 0.94 (0.88 drops `--ok` and Lava Ink under 4.5:1).
- **Shadow Vocabulary:** `--shadow-lg` (`0 2px 6px rgba(11,32,38,0.08), 0 24px 56px -12px rgba(11,32,38,0.3)`) on overlay panels only. Rows, sections and the Next line have none.
- **Scrim:** `--scrim` behind sheets only; popovers have no scrim.

## Shapes

- **3 px** (`--radius`) on controls, tags, kbd, verdicts, toasts. **0** on rows, sections, the Next line. **6 px** (`--radius-lg`) on popovers and sheets (0 when full-screen on phones). Circles only for dots, the switch, the hold ring and the first-run request beam's send button (it sits on the detector's round core, as on Launch).
- **Hairlines:** 1 px `--rule` replaces cards everywhere; dashed hairlines mean "not set up / unknown".
- **State marks:** authored SVG, 16 px grid, 1.5 px stroke, `currentColor` (`StateMark.tsx`): queued (ring), starting (ring + quarter wedge), working (ring + dot), publishing (ring + three-quarter wedge), waiting (double ring), shipped (filled square), stopped (filled bar), cancelled (outlined square).
- **The conveyor** (#293, `Conveyor.tsx`, `conveyor.styles.css`): the status glyph of a run that is really working (`running` or `publishing`); every other run keeps its state mark. Machinery, not a character: a belt of links (1.5 px, Ink Secondary) round five rollers, a ring and a spoke each (the run's five stations: reached in ink, to come in Rule Strong), and the work piece, a square in the agent's colour at the stop the run has reached. The same square lands in Shipped as the shipped mark. 40 × 20 in a row, 80 × 40 in the focused bay, 28 × 14 on a phone; a 20 × 8 belt alone follows the WORKING label while any run under it works. A working run with no event for a minute keeps its belt, still and muted, its work piece hollow. No Lava.
- **Registration grid:** `.fp-shell::before`, 1 px dots at 24 px pitch, masked by a radial ellipse densest under the Floor column (half the dock and its gap left of centre on wide screens) so it fades toward the edges; fixed, non-interactive. Home hides it and draws its own line grid (below).

## Components

Every Floor button is skinned through the **`--fp-btn-*` contract**: the base is `.fp-shell :where(button)` (specificity 0,1,0) reading `--fp-btn-bg`, `--fp-btn-border`, `--fp-btn-ink` and their `-hover` variants. A Floor control sets these variables; it never writes `background`/`border`/`color` with a selector, so it never fights `styles.css`'s global button rules (still there for the palette and the A2UI replies). Press is `scale(0.98)` for one beat, never an inset shadow. Focus is `--focus-ring` (2 px solid ink, 2 px offset) on `:focus-visible`; dialog panels take focus without a ring.

- **Next action** (`.fp-next-action`): the Lava button, 36 px (44 px on phones), 16 px padding.
- **View switch** (`.fp-view`, #378): "Validation" and "Developer" beside the brand, only on a server with developer mode on. The agent panel's sizes control at 30 px: a Rule Strong box, the shown view an ink fill with 500 text and `aria-pressed`. On phones it is a second row of the bar, two 44 px halves, and `--bar-h` is 108 px.
- **Validation home** (`frontend/src/validation/`, `.fp-val-*`, #378): Home's column, grid and strip. Its one Lava fill is Ask the agent; the strip lists what to have ready as two halves split by a hairline, each a drawn 24 px mark, a Title and a Body line.
- **Validation pages** (`.fp-val-*`, `screens.styles.css`, #379): one 720 px column at the Floor's x on the dot grid.
  - **The next step** (`.fp-val-desk`) is the page's only box: Surface, a hairline and the approval card's two ink crop corners. The server's sentence is its heading (22/28; at the review, what could still be done first follows it as a 13/20 note), the task is done inside it, and it holds the page's one Lava fill. Every form below it ends in an ink fill.
  - **A refused file** (#511): under the step's heading and above its button, one Err line with the file's name and the reason. The list and the chat's card say it after the step's own words. The file's row says only "Cannot be used." while the step has the reason.
  - **Something not saved** (`unsaved.ts`, #511): the stage stays while a form on screen has something that is not saved; only the step moves on. The full checklist is under the stages and not in one, so an open row stays open while a check moves the stage. What has no form on screen any more, because the checklist was hidden or another stage was pressed, is one line under the stages, in the toast's warn style, with "Go to it" and "Leave it" as text buttons. Once that is saved, the page goes back to the step: "You wrote something for “…” and did not save it."
  - **Stages** (`.fp-val-track`): the station track at four columns, Describe, Show, Review and Send (#567), names in sentence case, each a button. An ink underline marks the stage shown below. Solid ink runs up to the current stage, dashed Rule Strong after it.
  - **What the review is based on** (`ReviewedAgainst.tsx`, #449): one Ink Secondary Body sentence under the name, with the framework as its link, until the first demo is uploaded. It is told: no box, no checkbox, no button.
  - **The demo script** (`PlanView.tsx`, #568): inside the upload step, under its box, so that a recording that is ready goes in without scrolling. An Ask title, "Record this: 3 clips, about 8 minutes", over the plan's number and day as a note. Then numbered parts (mono numerals and time, one clip each), each a fold with its sentences on hairlines and a small "PWAF page" link in the line. They are open on a desktop and closed on a phone, where the titles and times stay in sight. "Not visible in a video" is a closed fold. "Not clear yet" is up to three folds that begin with "If …". What made the plan another one stands above it at 15/24 behind a 2 px ink rule, until it was read once. When much is open, a note under the title says so, in plain ink, with the button to the card. The agent's tip is behind the quotation rule with "Tip from the agent". The upload stays the Lava fill throughout. Once a demo is there, the script is one fold above the files.
  - **The demo** (`.fp-val-player`): 16:9 at the column's width, over a ruler of its length with a 10 px mark per moment: filled once confirmed, a ring until then, a second ring round the one being asked about. A still being asked about has no controls over it. A time anywhere else is one small mono button.
  - **The full checklist** (`FullChecklist.tsx`, #567): the app fills it in by itself, so it is behind one quiet button under the stage's panels, "See the full checklist", with "Score 48 of 100" beside it. In it: the score, the items, the questions, and code and logs. No step leads there and nothing in it is needed to send. Hairline rows, three to a group, the rest behind a count; settled groups fold to one line. Status is a state mark and a word. Nothing in a row is Lava. An item that something speaks against stands under "Something speaks against these", with "Nothing stops you from sending."
  - **The score** (`Score` in `parts.tsx`, #567): one 8 px bar in two parts, solid ink for what is shown and ruled ink for what rests on the partner's word, with "22 shown" and "26 by your word" under it, each with its swatch, so that nobody has to tell two shades apart. The tick at 60 is a goal and never a gate: "60 is a good goal. You can send with less."
  - **Code and logs** (`Share` in `FullChecklist.tsx`, #567): one quiet line at the end of the checklist and a button for each form. At the code form one sentence says what happens to the code (`ONLY_READ` in `Item.tsx`). Each part of it is true of `review.py`, `repo_source.py`, `findings.py` and `package.py`; read them again before you change a word.
  - **Package** (`.fp-val-package`): parts as folds with a count at the right, which names what a partner has to know before approving ("4 points, 1 reworded, 1 left out"). Under the server's summary they all share one line, "Your checklist, files and answers", which counts the demo points, the reworded ones and what rests on the partner's word; a part that changed since it was shown opens it and carries "Changed" in an ink fill. A package without a summary keeps a line for each part (#512). The page's frame is a glimpse of its start with no pointer or focus; "Read the whole page" opens it in a sheet; on a phone there is only that button. Once approved, all of it is one text fold under the hold button, and the same after a send. On a phone Approve and Hold to send are within two screens of the top, not counting the list of what we did not see, which has every line in sight. Sending is the hold button in ink, never Lava. Ids, hashes and zip names are under Technical details. A reworded demo point is the partner's words with the agent's text one step in under them (#442).
  - **What Databricks reads first** (`PackageSummary.tsx`, #508): the server's summary in an ink box. Each row is closed to one line: its name with the chevron, then the start of its words, cut with an ellipsis, and the number of what is listed. A press anywhere on a closed row opens it. A row with only a few words has no chevron. On a phone the line stands under the name, where it has the full width. When a change opened parts above Approve, a quiet "Go to Approve" stands beside "This is the new version": it moves the view and the focus to the row that holds the button, not onto the button, because a held Enter would press it (#512).
  - **What we did not see** (`UnseenList.tsx`, #567): first in the package, above its summary. "We did not see these in your demo. Does your app do them?" is an Ask title, each line a dash and a Body line (14/20 on a phone), all of them in sight, more than five under 13/20 headings. No box, a hairline ends it. "Yes, it does all of these" is an ink fill, because Approve holds the Lava, and "Change something" is quiet; on a phone they share a row. The boxes come where the dashes were, ticked, and each line is then 44 px high on a phone. After a yes the list is one line, "Saved, and in the package below. Your word counts for half and is marked as your word.", with the score in its two parts. When the list changed, each new line carries "New" as a tag. What was taken out is "You left 3 open." with "Change this", and nothing more. Once approved it is gone.
  - **Questions without an answer** (`NoAnswer.tsx`, #443, #567): right above Approve, in a Rule Strong box: one closed fold for copied questions and one for those that count as a yes, each with "Answer them". Plain ink, no amber: it is no error, and Approve stays the Lava fill. With an answer to each there is no box.
  - **After a send** (`HandOver.tsx`, #438): "Your next step", because nothing tells Databricks. "Download the package" is the Lava fill (#515), and once the browser has the file, "Copy the message" is. The message stands in a box, with the file's fingerprint and the command that checks it. "I told them" is a quiet button. The path is a mono line under "What is in your package", because Databricks cannot open it. When a download fails and the file is not at fault (a timeout, any 5xx), a note under the error names that path as the other way to the file. By that word of theirs (#511) the step reads "Nothing needs you now" with the filled square, and there is no Lava; the download and the message stay, and "I have not told them yet" takes it back. The stage reads "In your outbox" on the list and in the chat. No words that Databricks has the package until there is a receipt (#381).
  - **A token seen in a file** (`SeenSecrets.tsx`, #510): at the top of the package, because it stops it, in the same box as the questions without an answer. Each place is one line with the file, the time or page, and the kind, never the token; from the fourth on they are folded. Two quiet actions: "I looked, it is not a real one" comes first and turns into "Take that back" at the same place and width, so the keyboard stays on it and no press lands on "Remove this file" (asks once) beside it. While a place is open, Approve is dim with the reason beside it, and an approved package shows no send button. With every place answered the box is one fold line for whoever comes to it, and the reminder to look through the files is in it (#512).
  - **A question from Databricks** (`Copied.tsx`, #451): a panel under the sent step takes the pasted text and the item it is about (a native select in the form's own field style); its button is an ink fill, because the step above holds the Lava. The new check opens with the full checklist at "Questions you copied in", as hairline rows: the pasted text behind the quotation rule with "You copied this in", then "Answer it". The review step says that one has no answer yet, and holds nothing. In the package they are the first part. What a new check keeps is said where one is started, in the new-check box. What an earlier check found says so in words ("from check 1"), with no colour of its own. In the new-check box "Check everything again" is the quiet button beside the main one. Never "Databricks asked" as a fact: the app only has the partner's copy.
  - **Quoted text:** the quotation rule with "Agent-written text", "Your words", or "Written by the agent or by you" where the server does not say.
  - **Waits** (`Waits.tsx`): while evidence is compared, the score's 8 px bar without its marks stands under the step's title, whose words have the numbers; it carries a name and a value for assistive technology. What waits behind another step is one quiet panel, "Your checks", with the full checklist, or under the step when its words name "Check again" or a reload (#531): 13 px notes, what to ask an admin for as a code block with Copy, and the items that could not be checked folded by reason. Evidence that was not compared is there too, by file name with the server's reason, its items folded; in the package it is an part of its own, named by the summary, and more than three items are only counted until opened.
  - **In the chat** (`.fp-val-stepcard`): while a validation is open, one card stands between the conversation and the composer, split off by hairlines: product, stage and next step as a reply's own card, then a text link to the step. No button, and nothing at the resting size.
  - **On phones** the resting composer stands at the end of these pages, in the flow, so it never covers the next step's button.
- **Outline buttons** (`.fp-agent-btn`, `.fp-conn`): 32 px, Rule border, Surface Subtle hover with Rule Strong border; borderless 44 px on phones.
- **Icon button** (`.fp-icon-btn`): 32 px square (44 px on phones), Ink Secondary to Ink on hover.
- **Text button / link** (`.fp-text-btn`, `.fp-link`): underlined in Rule Strong, 3 px offset, underline darkens to currentColor on hover.
- **Connections control**: two 8 px dots joined by a 20 px hairline; the Databricks dot is the background ("secure code") sign-in. A dot fills Ok when on, borders Lava when expired, and dashes when not set up or unknown, which includes whenever PartyFact can't be reached: it never claims a state it cannot know. When both are on, a solid Ok hairline draws across the dashed one (scaleX, 280 ms, one beat after the dot fills). A need word appears after a Rule divider only when something is needed.
- **Connections popover** (`.fp-conns`, S3): the control drawn large. Databricks and GitHub side by side (48 px gap), stacked on a phone; their dots are joined by a hairline that runs between the names (the titles carry the Surface colour) and draws solid Ok when both are on; stacked, it runs down the 16 px gutter from dot to dot. A re-sign-in while signed in keeps the dot on: runs keep going meanwhile.
- **Device code card** (`.fp-dcc`, `DeviceCodeCard`): the dot hangs in a 16 px gutter; the title (Label) and a lead line (15/24, "Signed in as …", "Connected as …") with detail lines (13/20 Ink Secondary). The one thing a sign-in needs is an **ink fill** (Ink ground, Canvas text), never Lava; the rest are outline (Rule Strong) or text buttons. While a flow is live, three steps on a track: 16 px mono-numeral nodes joined by a dashed hairline that turns solid ink, node filled, once the owner has done that step (copied, opened); step 3 waiting is the Floor's double ring in ink. The code is Code type (Mono 500 28/32, +0.12em, `user-select: all`, 22/28 past nine characters); Copy holds a 76 px width so "Copied" never shifts it; "Open GitHub ↗" is an ink-filled link with the address under it in muted mono, breaking only after "/" or "."; a Rule-topped foot reads "Code expires at" with the time in mono, and Cancel. Errors are Err text (`role="alert"`). A connection made while the card is open draws its status in once (clip-path, 280 ms).
- **Section** (`.fp-section`): Label, a flexible Rule, a mono count; 32 px head with scroll-margin under the bar.
- **Status chart** (`.fp-sc`, #320, `StatusChart.tsx`, `statusChart.styles.css`): a tally under the Next line, above Needs you, once the Floor has a run; closed by a Rule. Not KPI tiles: no box, no fill, no figure larger than a row's.
  - **The tally** (left): three rows, Working, Needs you (every card and stopped ask, and every run held for a sign-in or GitHub), Shipped today: a Label in a 124 px column (112 px on phones), the count (DM Mono 500, 15/24, right-aligned in 2ch), then one 16 px state mark per unit, 4 px apart. A working run is its own mark in its real state (queued ring, starting, working, publishing) and its agent's colour, as on its row; needs you is the waiting double ring and shipped the filled square, in Ink. Past 14 marks a row ends "+N".
  - **Shipped a day** (right; under the tally on phones): a Label and a mono 12 note ("20 in 7 days"), then seven 24 px day slots on a Rule Strong baseline: one 8 px block per pull request, 2 px apart, stacked on the day it shipped, with the day's first letter under it. Today is Ink (blocks, letter and its count above the stack, 500); the days before are Ink Muted, and only the tallest of them carries its count. A day too tall for 2 px blocks is one column on the same scale.
  - **Reading a day:** the seven days are one tab stop (the Floor's focus ring, 4 px out). The pointer over a day turns it Ink, puts its count above it and writes it in the note ("Sun · 5"). A click, a tap, or Left, Right, Home and End pins a day: it stays read until it is clicked again, Escape, or the chart loses focus. The note keeps 13ch so the chart never moves. A screen reader gets the seven days as a list.
  - **Unknown:** what is not read is a dash for the count and a dashed Ink Muted hairline for a day, never a zero; the note says "Reading…" or "Couldn't read".
  - **Motion:** a block that was not there at the last drawing (a run shipped) drops 8 px into place once over `--dur-2`; nothing under reduced motion, and nothing moves otherwise.
  - **In a lane header** (`.fp-sc-lane`): the repo's own marks at 12 px (working, needs you, shipped today; at most 5 a group) and its seven days as 5 px blocks in 7 px slots, 18 px tall, on the scale all lanes share. It is one image with one name ("2 working, 1 needs you, 0 shipped today. Shipped a day…"), in place of the lane's old counts line.
- **Rows** (`.fp-row`): the one row, see Layout; empty state is one muted line closed by a hairline.
- **Approval card** (`.fp-card`, `needsYou.styles.css`): the only boxed thing on the Floor, and the same row inside its box. Surface fill, 1 px Rule border, 0 radius, and two 10 px ink crop marks (top-left, bottom-right) like a plan callout. Agent-written text sits behind a 2 px Rule Strong quotation rule (`.fp-card-agent`) with the one tag under it; a command is a `<pre>` (mono 13/20, wrapped, never truncated, no ligatures) with a separate `$` prompt, then a mono meta line (tool · lines · bytes · sha256 prefix). A command that can never be allowed says why in Warn text. Characters that would not show are dashed Warn chips reading `U+202E`.
- **Card buttons:** Deny (`.fp-card-secondary`, outline Rule Strong) and the one allow control (`.fp-card-primary`): an ink fill with Canvas text, never Lava. 32 px, 44 px on phones.
- **Hold to allow** (`.fp-hold`, `components/HoldButton.tsx`, shared with the validation pages): a pill outline button in ink inside a pill ring 5 px out (Rule Strong track). Held, the ring's ink stroke draws clockwise over the hold time (600 ms, linear, `--hold-ms`) and retracts in 2 beats on release; armed ("Confirm allow") the button fills ink with the ring closed. Under reduced motion the ring is gone and the label reads "Allow".
- **Receipt** (`.fp-receipt`): the card collapsed in place to one line of the row (line density, no box): bay · drawn mark (Ok check, or a muted cross for Denied) · mono subject, ellipsised · the decision as its state (500, Ink) · mono time. Since #236 the view keeps the owner's decisions, so a receipt survives a reload (for 10 minutes in Needs you, always under its turn) and a card decided in another tab collapses into one.
- **Flagged content** (`.fp-card[data-kind="flagged_content"]`): one 13/20 line (what was flagged, its score, "What the guardrails catch") and one outline Dismiss (`.fp-card-secondary`); it sorts last and its receipt reads "Dismissed".
- **Stopped run's card** (`.fp-card[data-kind="stopped"]`): the approval card with the 2 px Stop edge inside its left border, the same amber edge a stopped ledger row has.
- **Restart notice** (`.fp-restart`, #336, `RestartNotice.tsx`, `restart.styles.css`): the one card on the Floor besides the approval card, and a deliberate popover-class exception to "no cards" and to `--shadow-lg` on overlays only. It shows only when a write was refused even with a fresh CSRF token (the page is from before a restart). Surface, Rule Strong border, 6 px radius, `--shadow-lg`; one 14/20 sentence (`role="alert"`, the sentence alone) and **Reload**, the ink fill (Ink ground, Canvas text, 36 px), never Lava. In the flow under the bar and sticky 8 px below it, so it pushes the page down rather than covering it; centred over the Floor's column from 1180 px up (clear of the dock). Stacking: over the stage and the agent panel (z 15), under the overlays (z 40), which are modal and cover it until closed. On phones (640 px) it spans the column with the button full width at 44 px. One 8 px slide-in over `--dur-2`; none under reduced motion. It never takes focus and never names the header.
- **Overlay** (`.fp-overlay`): popover centred 8 px under the bar, max 520 px (560 px for Connections, room for the code beside its step track); sheet pinned right with 8 px inset, max 480 px, over the scrim. Head 22/28 title with a close icon button over a Rule.
- **Switch** (`.fp-switch`): 36 × 20, knob 14 px travelling 16 px; on = Ink track, Canvas knob.
- **Asked in place** (`.fp-memory-confirm`, the Agent sheet's Memory section, #236): an outline "Reset conversation memory…" opens a Rule Strong box on Surface: the question (500, Ink), what goes and what stays (Ink Secondary), then Cancel (text button, focused first) and the action outlined in Err ink, never a fill and never Lava.
- **First-run stage** (`.fp-first[data-mode=stage]`, S6 #224, `floor/firstRun.styles.css`): a grid of 720 / 48 / 200 / 200 px. Rows: the station track, the Display headline with one 15/24 Ink Secondary line, the two sign-in cards (S3's `.fp-conns`, side by side, joined hairline) or, once both are on, one line with two Ok dots joined by a solid Ok hairline, the request beam, three example chips (mono 12, Rule outline, 32 px; 44 px on phones), and "Skip the walkthrough" right-aligned. Below 1180 px the detector sits beside the beam at up to 240 px; on phones it is a 104 px figure beside the headline and the beam is pinned to the bottom of the screen.
- **Station track** (`.fp-first-track`): five (six with "Step in") equal columns; each a 16 px node over a mono number and an uppercase mono label (Ink Muted until reached). The track into a station is a dashed Rule Strong hairline with a 2 px ink line that draws over it (scaleX, `--dur-2`, one beat late) when the station before it is done. Node: todo is a Rule Strong ring; now is an ink ring with a dot (45 %); done is the dot grown to fill it. On phones the labels hide and the current station's name is one mono line under the dots.
- **Request beam** (`.fp-beam`, Launch's): a 56 px field (Surface, Rule Strong, 3 px; mono placeholder `validate org/repo: what to check`) at the column's width, a 1 px hairline (Rule Strong, ink while there is text) to a 56 px round send button whose centre sits on the detector's core. The button is outline and muted when empty, an ink fill with text, and Lava only as the one next action.
- **Ghost detector** (`.fp-first-ghost`): the detector (once Home's), empty (rings, quadrants, ring numbers), 400 px in the gutter, centred on the beam; a caption above it: "01 Your first run appears here." and "What the rings are" (opens the Guardrails sheet).
- **First-run strip** (`.fp-first[data-mode=strip]`): after the first send, under the Next line: the FIRST RUN label in an 88 px column, the track, then one 13/20 hint line (what happens next and where, with "Show me" to Needs you, or the Omni session link once real) and "Skip the walkthrough" on the right; a Rule closes it.
- **Guardrails sheet** (`.fp-guard`, `floor/guardrails.styles.css`): the sheet frame; for a run, its mono "Run 05 · repo" over a Rule; a 96 px detector (1 px non-scaling rings; the hovered layer's ring goes to 2 px ink) beside the 15/24 title and lede; the five layers as numbered rows split by Rule hairlines (mono number, 15/24 heading, 13/20 text, a mono synthetic example after a 2 px Stop tick, and in ink after a 2 px Stop edge what this run's guardrails did there); then "What these layers do not catch" as a list.
- **Agent panel** (`.fp-agent`, S2 #210, `floor/agentPanel.styles.css`): `data-size` pill / dock / wide / full. Dock: 400 px, Surface, Rule border, 6 px radius, fixed at the window's right edge (24 px in; 16 px below 1180 px; #291, no longer the Floor's gutter, which a 400 px dock there never reaches from 1180 px up), top aligned with the Next line, 24 px off the bottom, no shadow while it sits beside the Floor (`--shadow-lg` below 1180 px, where it overlays, and once moved). Wide: `--agent-w-wide` at the same right edge, `--panel-glass` with the 20 px blur, `--shadow-lg`; the Floor under it goes to 0.4 opacity and inert. Full: from the bar to the bottom, right of an 88 px rail of the active runs (bay number + mark), the conversation held to a 960 px measure. Pill: 360 px in the window's own bottom-right corner (24 px from both edges; 16 px below 1180 px), never the gutter's, `--shadow-lg`; its head is the grip, one muted line of the last reply and, once moved, "Reset position", over the composer. Phone: the pill spans the bottom with 12 px margins and never moves; a focused bay's sheet ends 160 px higher so its last line clears it; every open size is one bottom sheet from 8 px under the bar, 6 px top corners.
  - **Header (#291):** the grip (Dock and Wide only), "Agent", "Reset position" once moved, then the size control and two icon buttons. The sizes are one segmented control, `.fp-agent-sizes` ("Panel size"): Dock, Wide and Full in 13/20 words, 26 px tall in a Rule Strong 3 px box split by hairlines; the current size is pressed (`aria-pressed`, Ink fill, Canvas text, 500). Then Agent settings (sliders) and **Collapse to the composer** (an arrow onto a bar, ⌘J), which replaced the look-alike ⤢ / ⤡ pair and the ✕. On a phone there are no sizes.
  - **Moving the open panel (#291):** at Dock and Wide the owner drags it by its header (never its buttons, the conversation or the field), or moves it with the header grip's Left and Right keys ("Move the agent panel", 8 px, 64 px with Shift). It moves **sideways only**: it keeps its height between the bar and the bottom margin. It stays a margin inside the window, is kept per browser apart from the pill (`localStorage["pf-agent-panel-spot"]`), and keeps that spot through Wide and back; Full is always the whole window. A double-click on the header or "Reset position" glides it back to the right edge. No drag on a phone.
  - **The floating pill (#265):** the one thing on the Floor the owner may drag (see Don'ts). Drag it by its frame (the head and the 8 px around the field), never from the field or a button; the cursor is `grab` there, `grabbing` while it moves. The grip (`.fp-agent-grip`, six 2.5 px Ink Muted dots, 24 × 32, "Move the agent composer") takes the arrow keys: 8 px a press, 64 px with Shift. It stays inside the window, a margin from every edge and under the top bar, also as the window resizes. Where the owner left it is kept per browser (`localStorage["pf-agent-pill-spot"]`) as the distance from its nearer side and nearer top or bottom, so a resize keeps it where it was; dropped back in the corner it keeps nothing. A double-click on the frame or "Reset position" (a text button) glides it back to the corner over `--dur-3` (an arrow step over `--dur-1`); after "Reset position", which then goes away, focus moves to the grip. Opening and closing fly the composer between the pill and the dock (translation only, `--dur-3`), like the first-run hand-off. Under reduced motion it never glides or flies. Dock, Wide and Full are unchanged.
  - **Conversation:** a ledger, not bubbles. A 24 px gutter holds a mono "YOU" or the agent glyph (a ring with a dot); text is Body 15/24. Each exchange opens on a Rule hairline; a day divider is a muted Label and a hairline. A reply is the A2UI surface without card chrome: the card title (unless it only repeats the owner's words) is an 11 px mono muted line, tables are hairline with mono uppercase heads, code keeps the console surface. Run chips are 28 px mono outline buttons ("Run 08 ↗").
  - **In flight:** the step label ("Thinking", or the agent's own) and a mono elapsed timer until the first chunk; then a 2 × 18 px Lava caret under the newest chunk while it streams (the only Lava besides the next action), and each new block fades in over `--dur-1` (none under reduced motion). No shimmer.
  - **Decisions under a turn:** S4's Approval card, in its compact (phone) layout while docked. After a decision, one mono receipt line ("✓ Approved 14:02").
  - **Composer:** Canvas field in a Rule Strong box, 3 px radius, the focus ring on the box; 15/24 (16 px on phones); a 32 px Ink send button (44 px on phones), outlined and muted while it can't send.

### Home (#271, `Home.tsx`, `InteractiveGrid.tsx`, `home.styles.css`)

The cover sheet of the drawing set: the plan above, a title strip at its foot. It reads nothing itself: `DeveloperView` hands it the Floor's own Next line, counts and connections.

- **Page** (`.fp-stage.fp-home`): the Floor's own stage element with Home in it, one element across a switch, so the agent panel's dim and inert carry over, at least the viewport under the bar, a flex column of the plan and the strip. Its column (`.fp-home-col`) is the Floor's: 720 px at the Floor's x, so Home and the Floor share an edge.
- **Plan grid** (`.fp-grid`, a port of Magic UI's Interactive Grid Pattern, MIT, credited in the source): 48 px cells (two dot pitches) drawn as one SVG `<pattern>` of 1 px lines in ink at 9 % (8 % dark), masked like the dot grid. Its lines run through the column's left edge and end on a line at the strip's top (measured on resize, never per frame). The cell under a mouse or pen fills ink at 7 % (9 % dark) at once and fades out over `--dur-4` linear (a CSS animation, so it always ends), at most 8 lit cells at once; the lit cell also carries the approval card's two 2 px ink crop corners, which glide cell to cell (`--dur-1`), except over the hero's text, which they never cross. At rest the same two corners register the hero block on the lines (top left on the line above it, bottom right on the line below, on the column's edges), for every pointer and none (on phones, inside the 16 px margin). Touch lights nothing; reduced motion draws the grid and the frame and lights nothing; at rest nothing runs. From 1920 px the mask opens so the plan runs to the sheet's edges. `aria-hidden`.
- **Display and lede** (Home display above), then two 48 px actions: **Open the Floor** (`.fp-home-open`, a link, the one Lava fill, Navy text, its arrow moves 4 px on hover; while the first-run walkthrough's stage is up it reads **Start the walkthrough**, still to the Floor, where the stage is) and **Tell the agent what to validate** (`.fp-home-ask`, Canvas fill so the lines never run through it, Rule Strong border, a ⌘J kbd hint; it opens the agent panel's composer, or the first-run stage's while the tutorial holds the panel). Stacked full width on phones, the kbd hidden.
- **Title strip** (`.fp-home-strip`): full bleed, Oat Medium (`--rail`; Navy 800, `--surface-subtle`, in dark), a Rule Strong top. In the column: the NEXT row (96 px label column, the 22/28 sentence, `aria-live`, a quiet text action; when the line has none, as on the walkthrough's connect step, the sign-in it needs, which opens Connections) over a Rule, then four cells split by Rule hairlines: Needs you, Working and Shipped (144 px each, three grid cells; the Floor's waiting, working and shipped marks in ink beside the Label, the count in Mono 24/32 tabular) and Connections (each sign-in's dot, name and state word, and the top bar's caret; one button that opens the Connections popover). A count the Floor could not read is a muted em dash ("Unknown", or "Checking" until the first read), never a stale or made-up number. On phones the Next row stacks its action under the sentence, the counts take thirds and Connections a full row, and the strip runs on under the resting pill.
- **Top bar:** the mark and name are a link to Home (`.fp-brand-link`, underlined on hover, 44 px on phones) and every page's h1, the same element on both pages so focus stays on it (`aria-current="page"` on Home).
- **Notices:** an action taken on Home (Resume, ⌘K Pause) shows the Floor's toast under Home's Next row.

### The runs surface (S1, `runs.styles.css`)

- **Station track** (`.fp-track`): five stations at a 26 px pitch (72 px, named in 10 px mono under it, in a focused bay). Reached: filled 3 px dots joined by solid 1.5 px segments; current: the run's own authored state mark; to come: a dashed Rule Strong hairline and hollow rings; past a stop, those fade to 45 %. Colour follows the mark: agent colour in flight, Ink waiting, Stop amber, `--hit` shipped, Ink Muted queued or cancelled. The caption beside it is the state in words ("Queued · 1st in line", "Working · 12 events", "Working · quiet 2m", "Stopped at Working", "· 2nd try").
- **Cell glyph** (`.fp-cell`): the detector end-on on a 100-unit box: a 7-unit core (the Sandbox, dashed until it exists), five Rule Strong rings (the guardrail layers), a lighter two-circle band (where results land). The run's line leaves the core on a per-bay golden-angle heading in its agent's colour, dashed while it waits; amber arcs mark a blocked command (ring 2), blocked content (ring 3, thick) and flagged content (ring 3, thin); a solid `--hit` block lands on the band for a pull request, a Stop one for a stop. 200 px with a spoken description and four registration ticks in the focused bay. A bay at rest no longer carries it (#293): its glyph is the run's state mark, or the conveyor while it works.
- **Run links** (`.fp-run-links`): a link is a 1 px Rule Strong underline drawn as a background (so it can draw in) plus the 10 px out-arrow; anything not real is Ink Muted words, never a dead link.
- **Quiet action** (`.fp-run-action`): Cancel / Try again as unboxed Ink Secondary words with a Surface Subtle hover; links are underlined, actions are not.
- **Repo bar** (`.fp-repobar`): outlined 3 px chips (repo in words, unfinished count in mono; the ink waiting ring when the repo needs the owner; selected = Ink fill, Canvas text) and the Group segmented control (two native radios, checked = Ink fill). Placed under Needs you, which it never filters.
- **Lane** (`.fp-lane`): a section head with a chevron toggle and the repo (15/24), an out-arrow to GitHub, the Rule, and mono counts "needs you 1 · working 2 · shipped 9".
- **Focused bay**: Rule Strong hairlines above and below instead of a frame; the header is the Title (22/28, wrapping, 17/24 on a phone) with "Working · 2m" and a close button; then the meta line (track · agent in Label, the raw run id in mono), the 200 px Cell beside the named track and the activity log (mono 12/20, 216 px tail that follows the newest line; guardrail lines get a 2 px Stop edge and a Warn word), the outcome, evidence and guardrail blocks on 112 px label columns, and the links with the action.
- **Open worker chat** (#316, `chat.styles.css`): a run whose worker stays up after its first task keeps today's row; its state is "Shipped · chat open" (or "No changes · chat open", which stays under Working), its links "Chat in Omni ↗", the PRs and follow-up PRs, "PR updated 14:02" in Ink Muted, and a held push on its own line behind an amber triangle; Close is a quiet action. Mid-reply, Close asks in a Rule Strong box on its own line ("Keep chatting" / "Stop and close", the confirm outlined in ink, never Lava); a refusal is Ink Secondary words beside Close, which stays.
- **Message the worker** (#317): a speech bubble (Surface, 1 px Rule Strong, 6 px radius) whose tail points at the worker: left at the Cell in the focused bay, up at the Cell on a phone, up-left at the glyph under a row (the row's "Message" toggle opens it). One field and an outlined Send; under a hairline, the owner's message ("You") with a hollow ring for sent, a check for delivered (Ok), a cross for failed (Err), then the worker's reply ("Worker") behind the quotation rule, clipped to two lines, with "More in Omni ↗".
- **via MCP** (`.fp-via`, #346, `ViaBadge.tsx`, `via.styles.css`): a message or run proposal that came in through PartyFact's `/mcp` says "via MCP · <client>" in Mono 11/16 Ink Muted, one line, never outlined (the outlined Tag stays Dev mode's and the verdicts') and never Lava. The client's self-reported name is its own words (invariant 9): a text node in a `<bdi>` with hidden characters shown as code points, clipped to 24 characters, behind the quotation rule under the "Agent-written text" tag. On the proposal card it is the last line inside the agent block; in the bubble an MCP-sent message takes the worker reply's treatment (the quotation rule on its text, then a foot line with the tag and the badge). The app's own route (`app`) and rows from before #346 (null) show nothing.
- **Update summaries** (#319): the first thing in the focused bay under "Chat in Omni ↗": the newest update as a Surface card with Done / You / Matters in Label beside the text (Done and You behind the quotation rule, Matters in amber with a triangle each, else "Nothing risky." in Ink Muted), the older ones folded to a line (chevron, time, what was done).
- **Open terminal and Take control** (#349, #350; `terminal.styles.css`, `terminalControl.styles.css`): the worker's pane on the console Navy in both themes under a bar ("Watching · view-only" behind a ring mark, the pane's 80×24 in Mono, Take control outlined in ink, Copy SSH command, close). Take control first says what it means in a Rule Strong box (the yes outlined in ink, Cancel quiet). In control the panel's edge, its mark (a filled diamond) and a ring round the screen turn amber; the banner is Warn tint with a 3 px amber edge: "You're in control" in 14/600, the worker's turn as a quiet Mono pill ("Worker mid-turn", Omnigent's reading), one line of what it means, the `!` warning behind an amber triangle once a `!` line went, Hand back outlined in ink (full width on a phone). Held input and the Ctrl-C question sit under the screen on the console bar with a 1 px amber border, never over the pane; what just happened is one line with a dismiss. Never Lava.

### Motion (runs surface)

State-driven, CSS only (S1), and one-shot but for the conveyor: a segment draws in and the mark slides to the next station (`--dur-2`); one dot travels the active segment per real new event (`--dur-3` linear); a working run with no event for a minute goes hollow and says "quiet"; a link whose own URL turns real draws its underline in and its arrow moves 4 px (`--dur-2`); the focused detail and an opened lane fade in (`--dur-1`). Under reduced motion every one of them is off and the end state shows.

**The conveyor is the one loop** (#293, the owner's decision): while a run is working or publishing and not quiet, everything on its conveyor moves, so the work can be seen at a glance (the owner, on #299): the belt's links travel the loop (one link per 8 beats, linear), the five rollers turn at the belt's speed (once in 17 beats), and the work piece is held at its stop, then rides the belt towards the next one and fades as a new piece takes its place (16 beats, each bay on its own phase so a list never moves in step). The Working header's belt runs with them. All CSS on the SVG, no script per frame. The switch is `data-live`: the run's state, a visible tab, and motion allowed. Without it there is no animation at all: a run that stops, waits or goes quiet, a hidden tab, reduced motion and a Floor that can't reach PartyFact each leave a still frame. The work piece rides to the next stop once (`--dur-3`) when the run reaches it.

### Motion (the Floor's motion pass, S7)

GSAP (`motion/floorMotion.ts`, `floor/FloorMotion.tsx`), read from the column either side of every commit, so each animation is a real change and plays once:

- **Blocks that moved slide** from where they were (FLIP, transform only), `--dur-2`; `--dur-3` when a run ships or spawns in the same commit.
- **Approve, allow, answer, try again:** the receipt replaces the card at once and snaps from 0.97 (`--dur-1`, `--ease-snap`). Meanwhile the card's two ink registration corners close on it and what sat under it slides up, on the same start, length and curve (`--dur-2`). **Deny:** the same, with the receipt fading in instead of snapping.
- **Bay spawn:** the run the decision launched arrives from the card. The card's corners fly to the new bay (`--dur-3`) as the bay opens from its top edge into the room the rows make for it. Only the corners travel: a full box would read as a torn card as it crossed others. A spawned bay that could not travel (reduced motion, no card on screen) is outlined in Ink Muted for 1 s.
- **Ship:** the row flies from its bay to the top of Shipped over the rows between (on the canvas, above them) and lands on `--ease-snap` (`--dur-3`). One 1 px Lava hairline then sweeps its bottom edge and fades (700 ms). The Shipped count ticks.
- **Your turn:** Needs you grows. The new card opens from its top edge as Working slides down, and its ring pings. A bay whose run turned to the owner is outlined and marked in Lava for 2 s, and rings once.
- **Stop:** the amber edge fades in (`--dur-2`) on the row or card of a run that has just stopped. It never fades in on a page load, and nothing shakes.
- **Counts** (sections, chips) tick: the new number rises or drops 6 px into place (`--dur-2`).

A newer commit flies everything still in flight on from where it is on screen, on one timing, so nothing jumps and siblings stay in step. A hidden tab lands everything at once. At rest nothing runs: no tween, CSS animation or frame request (while a run is working, its conveyor's one CSS animation runs, and nothing else). Under reduced motion nothing moves; the Lava turn colour, the spawned bay's outline and the receipts stay.

### Motion

On one clock (`--beat` 70 ms): `--dur-1` 140 ms for hover, colour and the approve snap, `--dur-2` 280 ms for dots, chevrons, the switch, collapses and slides, `--dur-3` 420 ms for flights (ship, spawn, the agent panel's stretch and the composer hand-off), `--dur-4` 700 ms for the ring ping and the ship sweep. The agent panel's stretch to a wider size is laid out at its final width and revealed from its right edge by a GSAP `clip-path` tween over `--dur-3` (narrowing is instant); the Floor's dim under it is an opacity change over `--dur-2`. `--ease-out` (`cubic-bezier(0.16, 1, 0.3, 1)`) everywhere, GSAP included (`motion/curves.ts`); `--ease-snap` (`cubic-bezier(0.34, 1.4, 0.64, 1)`) only for approve and ship. Under `prefers-reduced-motion: reduce`, all Floor transitions drop to 0 s and press scaling is off.

## Do's and Don'ts

### Do:
- **Do** keep exactly one Lava fill on screen: the Next line's action, with `--on-accent` Navy text.
- **Do** draw a resting waiting run as the ink double ring; use `--turn` only for the turn-to-owner moment.
- **Do** separate content with 1 px `--rule` hairlines on 0-radius rows.
- **Do** put labels, bay numbers, ids, counts and times in DM Mono (labels 11/16, 500, uppercase, +0.08em; data tabular).
- **Do** keep the Floor column at 720 px and leave the 400 px dock gutter empty at 1180 px and up (the first-run stage's detector is the one exception, until the first send).
- **Do** skin new buttons through `--fp-btn-*` variables only.
- **Do** give every phone control a 44 px target.
- **Do** pair every state mark with its word (in Needs you the section is the word; it stays in the accessibility tree).
- **Do** render agent-written text as text nodes behind the quotation rule, with its one "Agent-written text" tag; never as HTML, Markdown or a link.
- **Do** give every hold a two-step path ("Allow", then "Confirm allow") for the keyboard, assistive tech and reduced motion.
- **Do** draw a link only for a real https URL on an allowed host; say the state in words otherwise ("Sandbox starting…", "Sandbox deleted 14:02").
- **Do** read the Floor's data from the contract's views only (`state/use*View`, `useApprovals`), never a URL (`api/boundary.test.ts`).

### Don't:
- **Don't** add cards, KPI tiles, sidebars or tinted status pills to the Floor.
- **Don't** put glass anywhere but the top bar and the agent panel at Wide and Full (and the Full rail), at 0.94.
- **Don't** use `--ease-snap` for anything but approve and ship.
- **Don't** add drag-and-drop to the Floor (spec §1.2: a run cannot be moved between states). The agent panel is the one exception, by the owner's decision (the pill #265, the open panel by its header #291): dragging it moves a window, never a run or its state.
- **Don't** use icon-font glyphs for state; use the authored 1.5 px SVG marks.
- **Don't** use a radius other than 0, 3 px or 6 px (circles only where Shapes lists them).
- **Don't** set Lava as text on Oat (3.4:1); use Lava Ink.
