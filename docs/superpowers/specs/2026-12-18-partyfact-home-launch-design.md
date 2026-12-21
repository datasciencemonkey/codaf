# PartyFact — Home and Launch Pages: Design Specification

> **Retired (Floorplan S9, #249, 2026-12-21).** Home and Launch are gone: every URL opens the Floor (`docs/superpowers/specs/2026-12-20-partyfact-floorplan-design.md` §2.1, §2.2). Launch lives on as the Floor's first-run stage, Home's guardrail sections as the Guardrails sheet, and the detector in `frontend/src/cell/eventDisplay/`. This file is kept as the record of what they were.

**Date:** 2026-12-18
**Product spec this builds on:** `docs/superpowers/specs/2026-12-18-partyfact-design.md` (PR #135). Every product fact here comes from it; where the two disagree, the product spec wins.
**Product truth for design work:** `PRODUCT.md` (repo root).
**Rendered reference:** `docs/design/home-launch/reference.html` (generated and git-ignored: build it from `reference.src.html` with `build.py` there) and the screenshots in `docs/design/home-launch/shots/`. **The reference is the visual authority.** Where this text and the reference disagree on how something looks, match the reference and raise the gap in your PR.

**Status conventions:** **Decided** (owner chose it on 2026-12-18; build as written), **Designer's call** (settled in this document; the owner may overturn it), **Open** (not settled; do not invent an answer).

---

## 1. What is being built *(Decided)*

Two new pages in front of the existing workstation:

1. **Home** — a startup-style homepage that explains what PartyFact does. It is the first thing the owner sees when they open the app.
2. **Launch** — the agent's launch page: sign in with secure code, pick a validation track, type the first request. Submitting it lands the owner in the existing workstation Chat with that request sent.

Owner decisions:

| Decision | Choice |
|---|---|
| Page flow | Home, then a separate Launch page, then the workstation |
| Look | "Collision display" (§2), chosen from four sketched directions |
| Reach of the new look | Home and Launch now. The workstation is re-skinned to match in a later piece of work (§14). Nothing inside the workstation changes here |
| Brand | Databricks brand colours (Navy, Oat, Lava, with the brand green, blue and yellow as data colours) and DM Sans. Decided 2026-12-19; it replaces the first palette and typefaces |
| Rive | Code-first. Every animation ships as SVG, GSAP and three.js. Three named slots accept Rive files later (§10) |

Who sees these pages: the partner engineer who installed the app. They are already signed in to the workspace through the Databricks Apps proxy. There is no anonymous visitor.

---

## 2. Direction *(Decided)*

**THESIS.** The page is one particle-detector event display. The owner's request is the collision at the centre. Coding-agent runs fly outward as tracks through five rings, one per guardrail layer. An action a guardrail stops leaves an amber bar at the ring that stopped it. Results land on the outer ring. The page refuses the category default of a headline over a product screenshot and a row of feature cards.

**OWN-WORLD.** The Databricks brand palette carries the display. A Navy ground. Detector rings in blue-grey, drawn as fine ruled circles with segmented module bands. Lava for the request and the primary action only. Runs in two data colours: green for Claude Code, blue for Codex. Amber only for stopped actions. Oat only for landed results. DM Sans throughout, DM Mono for figures. No glow, no bloom, no gradients, no rounded cards, no drop shadows. The light theme is the same display on Oat with Navy ink and the same encodings in darker inks.

**STORY.** The owner understands in one screen that one request produces guarded agent runs and comes back as evidence. They believe it because the picture shows what gets stopped and where, and the page states what the guardrails do not cover. They type a request and press the collision point.

**FIRST VIEWPORT.** The detector fills the right two thirds, centred at 66 % of the width and 55.5 % of the height. The request field is a line that runs from the left margin into the centre of the detector and ends in a round Lava button at the collision point: that button is the primary action. A two-line headline sits top left and runs over the faint outer rings. A readout table sits bottom left.

**FORM.** Dealt challenger "collider event display", chosen by the owner over the assigned direction. seed:ed93e43959b0d929.

**FINISH.** "unreviewed and undocumented is unfinished; this build ends with the finish review, the verdict, DESIGN.md, and every shipping raster carrying its provenance"

Do not copy this section into any shipped source, comment, attribute or bundle.

---

## 3. What every mark means *(Designer's call)*

The display is an encoding, not decoration. Each mark states a product fact, so the rules below are binding.

| Mark | Meaning | Source |
|---|---|---|
| Centre button (the "vertex") | The owner's request to the main agent | spec §14 step 1 |
| Core disc (radius 64) | The Sandbox the run executes in | spec §7 |
| Ring 1 | No app reach: Sandbox tokens get 401 from PartyFact | spec §9 layer 1 |
| Ring 2 | Locked hooks on destructive actions (`pf-guard`) | spec §9.1 |
| Ring 3 | Prompt-injection judge (`ai_decide`: blocks at 0.9 or above, flags 0.8 to 0.9) | spec §9.2 |
| Ring 4 | Tracing and audit | spec §9.4 |
| Ring 5 (heavier line) | Unity Catalog grants and Unity Gateway policies: the real boundary | spec §9 layer 5 |
| Outer segmented band | The run folder: where results land | spec §7.5 |
| Four quadrants | The four validation tracks. Upper right Connected ISV, upper left MCPM, lower left Built-On, lower right Delta Sharing | spec §10 |
| A curved line from the centre to the outer band | One run. Green is Claude Code, blue is Codex | spec §7.3 |
| A short branch that ends at a ring with amber bars | One action stopped at that layer. The run it branched from carries on | spec §9.1, §9.2 |
| A solid block on the outer band (Oat on dark, Navy on light) | Results landed for that run | spec §14 step 6 |
| A dashed, thinner line | A run that is drafted and not yet approved | spec §5.1 (`dispatch_run` cannot skip the Gate) |

Rules:

- **Each colour has one job.** Lava is the request and the primary action. Green and blue are runs. Amber is a stopped action or a problem state. None of them appears on headings, links or decoration.
- **Never draw a run that does not exist.** On Home the event is a fixed illustration and is labelled "Illustrative run" and "Synthetic data" in the readout. On Launch the detector is empty until there is something true to show.
- **The two named validation "tracks" and the drawn lines are different things.** In all UI copy the drawn lines are called "runs". "Track" always means a validation track.
- The request line entering the detector from the left is a layout device. It is not labelled as a beam anywhere.

---

## 4. Design tokens *(Designer's call)*

Define these in a new stylesheet (§12) on the `:root` and `:root[data-theme="dark"]` selectors the app already uses. The names are new so they cannot collide with the workstation's tokens.

### 4.1 Colour *(Decided: Databricks brand colours)*

| Token | Dark (on Navy) | Light (on Oat) | Use |
|---|---|---|---|
| `--pf-ground` | `#0B2026` Navy 900 | `#F9F7F4` Oat Light | Page ground |
| `--pf-panel` | `#11292F` | `#FFFFFF` | Fields, the limits box, the sign-in panel |
| `--pf-fill` | `#1B3139` Navy 800 | `#EEEDE9` Oat Medium | Module bands, the core disc |
| `--pf-ink` | `#F9F7F4` Oat Light | `#0B2026` Navy 900 | Text |
| `--pf-ink-2` | `#C2CCD0` | `#303F47` | Body text on the ground |
| `--pf-ink-3` | `#8FA3AB` | `#5A6F77` | Labels, placeholders |
| `--pf-ring` | `#3A535D` | `#BCC6CA` | Ruled rings (structure, below 3:1 on purpose) |
| `--pf-ring-strong` | `#7C959D` | `#6B8088` | Ring 5, the outer band, field borders, table top rules |
| `--pf-lava` | `#FF3621` Lava 600 | `#FF3621` Lava 600 | The request and every primary action: the vertex button, primary buttons, the filled step circle, the mark |
| `--pf-on-lava` | `#0B2026` | `#0B2026` | Text and icons on Lava |
| `--pf-claude` | `#00A972` Green 600 | `#00875C` | Claude Code runs |
| `--pf-codex` | `#4BA3E3` | `#2272B4` Blue 600 | Codex runs |
| `--pf-deposit` | `#FFAB00` Yellow 600 | `#A86B00` | Stopped-action bars |
| `--pf-deposit-ink` | `#FFAB00` | `#8A5800` | Amber text (the A/B keys, "Not found", error lines) |
| `--pf-hit` | `#F9F7F4` | `#0B2026` | Landed-result blocks |
| `--pf-rule` | `rgba(124,149,157,.30)` | `rgba(107,128,136,.34)` | Hairline rules between rows and sections |

Measured contrast against the ground (WCAG), dark / light: ink 15.7 / 15.7, ink-2 10.3 / 10.2, ink-3 6.4 / 4.9, ring-strong 5.3 / 3.9, lava 4.6 / 3.4, deposit 8.9 / 4.1, codex 6.1 / 4.8; claude passes 3:1 in both. All text passes 4.5:1; all data marks pass 3:1.

- **Text on Lava is Navy, never white.** Navy on Lava is 4.6:1; white on Lava is 3.6:1 and fails for text.
- **Lava is never used for body text or thin lines on Oat** (3.4:1). It is a fill.
- The light-theme green, blue and amber are darkened from the brand values so 2px lines and small text stay readable on Oat. The dark-theme blue is lightened from Blue 600 for the same reason on Navy.

### 4.2 Type *(Decided: DM Sans)*

- **DM Sans** for everything. It is already a dependency (`@fontsource/dm-sans`, weights 400, 500, 600, 700) and already the workstation's `--font-sans`, so the new pages and the app share one family.
- **DM Mono** for figures, codes, run IDs and file names only. Add `@fontsource/dm-mono` (weights 400 and 500, OFL-1.1). This also gives the workstation's `--font-mono` a self-hosted face later.

| Role | Family | Weight | Size | Tracking | Line height |
|---|---|---|---|---|---|
| Display (h1) | DM Sans | 600 | `clamp(48px, 5.4vw, 80px)`; phone `clamp(40px, 11.5vw, 56px)` | −0.04em | 0.96 |
| Section heading (h2) | DM Sans | 600 | `clamp(30px, 3.5vw, 52px)`, max 17ch | −0.03em | 1.02 |
| Item heading (h3) | DM Sans | 600 | 19–22px | 0 | 1.15 |
| Lede | DM Sans | 400 | `clamp(17px, 1.25vw, 19px)`, max 44ch | 0 | 1.5 |
| Body | DM Sans | 400 | 15.5–17px, max 62ch | 0 | 1.55 |
| Label | DM Sans | 600 | 12px, uppercase | 0.1em | 1.2 |
| Figures, codes, run IDs | DM Mono | 400 | 0.92em of context | 0 | inherit |
| Wordmark | DM Sans | 700 | 18px | −0.01em | 1 |

Labels are DM Sans, not the mono. The mono is for numbers, codes and file names only.

### 4.3 Shape, space, rules

- Corner radius is 3px on fields, buttons, chips and boxes. The vertex button and step numbers are circles. Nothing else is rounded.
- No box shadows and no gradients anywhere on these pages.
- Page side padding: `clamp(20px, 3.9vw, 56px)`.
- Section vertical padding: `clamp(72px, 9vw, 128px)`. Sections are separated by one `--pf-rule` hairline.
- Tables and column groups open with a 1px `--pf-ring-strong` top rule and separate rows or columns with `--pf-rule`.
- Section header: a two-column grid (5fr / 6fr, 40px gap, items aligned to the bottom), h2 left and lede right, 56px above the content.

---

## 5. Routing and the shell *(Designer's call)*

The app routes by URL hash (`App.tsx`, `VALID_TABS`).

| Hash | Shows |
|---|---|
| empty, or `#home` | Home |
| `#launch` | Launch |
| `#attention`, `#workspace`, `#factories`, `#terminal`, `#settings` | The workstation, unchanged |

- Home and Launch render **outside** the workstation shell: no rail, no top bar, no Factory Topology strip.
- The workstation gets one new entry point back: the product name in its top bar links to `#home`.
- Theme: both pages read and write the existing `codaf-theme` key and `data-theme` attribute. When nothing is stored, follow `prefers-color-scheme`. Both themes are first-class.
- A non-owner sees the existing "Not your install" screen, not Home.
- **Open (O-1):** the owner chose "Home, then Launch". This spec therefore opens Home on every visit to the bare URL. If daily use makes that tiresome, the alternative is to open the workstation on the bare URL once a request has been launched and keep Home at `#home`. Do not build that without the owner saying so.

---

## 6. Home

Reference: `shots/home-dark-1440.png`, `home-light-1440.png`, `home-dark-full.png`, `home-light-full.png`, `home-dark-390.png`, `home-dark-390-full.png`.

### 6.1 Top bar

68px tall, absolutely positioned over the stage, no background. Left: the mark (three concentric circles, 22px) and the wordmark "PartyFact". Right-aligned: five in-page links ("How a run goes", "Guardrails", "What comes back", "Tracks", "Before you start"), then a bordered link "Open workstation" (to `#workspace`), then the theme toggle. Below 900px the in-page links are removed and "Open workstation" stays.

### 6.2 First viewport (the stage)

Height `max(100vh, 760px)`, capped at 1000px. At 1440×900:

| Element | Position and size |
|---|---|
| Detector | 820×820 box centred at left 66 %, top 55.5 %. It may run under the top bar and off the bottom edge |
| Headline | left padding, top 104px. Two fixed lines: "One request in." / "Evidence out." It is allowed to run over the outer rings |
| Lede | 20px under the headline, max 430px wide |
| Request field | A 64px-tall field from the left padding to 36px short of the detector centre, vertically centred on the detector centre. 1px `--pf-ring-strong` border, no right border, `--pf-panel` fill. A 36px hairline joins it to the vertex button |
| Vertex button | 76px circle centred exactly on the detector centre. Fill `--pf-lava`, arrow icon in `--pf-on-lava`. A 1px Lava ring 9px outside it at 60 % opacity |
| "Launch the agent" | Text label centred 52px under the vertex, on a ground-coloured patch |
| "Your request" | Label 62px above the field's centre line |
| Track chips | A row 46px under the field's centre line: Connected ISV, MCPM, Built-On, Delta Sharing. One is pressed |
| Readout | Bottom left, 34px from the bottom, max 430px wide |

Copy (fixed):

- **Headline:** One request in. Evidence out.
- **Lede:** PartyFact is the partner validation factory for Databricks. Tell one agent what you need validated. It runs coding agents in guarded Sandboxes inside your own workspace and comes back with a pull request, an evidence pack and a trace.
- **Field placeholder:** Validate my connector repo for Connected ISV
- **Field accessible name:** What do you want validated?
- **Primary action:** Launch the agent

Behaviour:

- Pressing the vertex button (or Enter in the field) goes to `#launch` and carries the typed text and the pressed track with it. Empty text is allowed: Launch then opens with an empty field.
- Pressing a track chip moves the highlighted quadrant to that track and changes the placeholder to that track's example request (§7.4). The illustrative runs stay where they are drawn; only the highlight moves.
- The readout lists the illustrative event:

  | Row | Value |
  |---|---|
  | header | "Illustrative run" · "Synthetic data" |
  | green line swatch, Claude Code | 3 runs |
  | blue line swatch, Codex | 2 runs |
  | amber swatch, "A DROP SCHEMA" | Denied at layer 2 |
  | amber swatch, "B README, injection 0.99" | Blocked at layer 3 |
  | solid swatch, Results landed | 5 |

  The letters A and B are also drawn beside the two sets of amber bars in the detector. The 0.99 figure is the spec's verified test result for a planted README (spec §9.2).
- Hovering or focusing a readout row isolates the matching marks in the detector: everything else drops to 25 % opacity within 150 ms. Hovering a run in the detector highlights its readout row. Leaving restores at once.

### 6.3 Sections below the stage

All copy below is final. Reference: `home-dark-full.png`.

**How a run goes** (`#run`). Lede: "Five steps. You are in two of them: you ask, and you approve." A five-column record, each column a mono step number, an h3 and a paragraph:

| No. | Heading | Text |
|---|---|---|
| 01 | Sign in with secure code | One button, once a day. Workers then run as you, with the reach you have on your laptop. No PAT, no OAuth app, no service principal. |
| 02 | Tell the agent | Say what you want validated or built. The agent drafts a plan using the skills for your track. |
| 03 | You approve | Nothing launches until you approve it. The agent can draft a run. It cannot approve one. |
| 04 | Agents run in a guarded Sandbox | Claude Code or Codex works in a fresh Databricks Sandbox that is ready in about a second and deleted when the run ends. |
| 05 | Results come back | The agent reports in chat with the pull request, the evidence pack and a link to the trace. |

**Five layers between an agent and your workspace** (`#layers`). Lede: "A worker has your permissions, the same as a script on your laptop. These layers sit around it, from the inside out." Left column: the right half of the same detector, sticky while the list scrolls. Right column: five numbered rows, then the limits box.

| No. | Heading | Text | Example line |
|---|---|---|---|
| 1 | No way back into PartyFact | A Sandbox token gets a 401 from the app. Results travel one way, through the run folder. | — |
| 2 | Locked hooks on destructive actions | pf-guard denies drops, truncates, unscoped deletes and deletes under /Workspace and /Volumes. Anything that touches PartyFact's own app, secrets or database is never approvable. The agent cannot edit the hooks: its sudo is removed before it starts. | `DROP SCHEMA main.sales · denied · synthetic example` |
| 3 | A judge on what the agent reads | Untrusted tool output goes to ai_decide. At 0.9 or above the content is blocked and flagged to you. From 0.8 to 0.9 it is flagged but not blocked. In testing a planted README scored 0.99 and a harmless file scored 0. | `README.md · injection 0.99 · blocked · synthetic example` |
| 4 | Every call traced | Model and tool calls land in the Unity Gateway trace table. The platform writes those records, so the agent cannot edit them. | — |
| 5 | Unity Catalog grants and Gateway policies | The real boundary. A worker can do what you can do, and nothing more. | — |

Limits box, heading "What these layers do not catch":
- Hooks are defense-in-depth, not a security boundary.
- A command hook misses the same action done through a script. The judge and your Unity Catalog grants cover that case.
- The worker's token is readable by any process the agent runs.

The limits box is required. The product spec (§9) says the install doc states these limits plainly; so does this page.

Scroll behaviour: as each row crosses the middle of the viewport, its ring in the sticky detector goes to `--pf-ink` at 2px and the others stay as drawn. Rows 2 and 3 also bring their amber bars to full opacity. This is the only scroll-linked effect on the page.

**What comes back** (`#back`). Lede: "Every finished run lands on the outer ring as things you can open, review and file." Three columns:

| Label | Heading | Text |
|---|---|---|
| Result 1 | A pull request | Published by the app after the bundle check. Workers never hold your git credentials. |
| Result 2 | An evidence pack | Named to match Partner Engineering's PIRR file conventions. Then a list: validate_pwaf JSON; Build report; User-Agent proof. |
| Result 3 | A trace | The run page links to the run's traces by session ID. |

**Four validation tracks, preloaded** (`#tracks`). Lede: "Each track is a skill bundle plus an evidence-pack template. You can add skills at any time without a redeploy." Four columns: Connected ISV (PIRR), MCPM, Built-On, Delta Sharing (PWAF). Each column heading is a link to `#launch` with that track pressed. **Open (O-2):** the product spec gives no one-line description of each track. Do not write one. Ask Partner Engineering for four sentences, or leave the columns as name plus programme code.

**Before you start** (`#before`). Lede: "A workspace admin sets these up once." A two-column numbered list:
1. **Device code authorization** turned on in Workspace settings, Previews.
2. **Databricks Sandboxes** (Beta) enabled, on AWS or Azure.
3. **Unity Gateway** and system.ai models reachable by you.
4. **A serverless PRO SQL warehouse** you can use.
5. **A Lakebase database** bound as an app resource.
6. (+) **Optional:** the Unity Gateway trace table, for full tracing.

Where `/api/setup/status` already reports one of these, show its live state after the text ("Ready" in `--pf-ink`, "Not found" in `--pf-deposit-ink`). Where it does not, show the text alone. Never show a state the backend did not report.

**Close.** h2 "What do you want validated?" and the same request field and vertex button as the stage, max 900px wide. Same behaviour.

**Footer.** Left: "PartyFact · a Databricks Labs project". Right: "The run drawn on this page is illustrative. Its data is synthetic."

### 6.4 Phone (below 900px)

Reference: `home-dark-390.png`, `home-dark-390-full.png`. The stage becomes a normal column in this order: headline, lede, "Your request" label, request field with the vertex button at its right end (60px), track chips, the whole detector (full bleed, square), the readout. The detector is never cropped to a fragment and never hidden. Sections stack to one column; column rules become row rules. The sticky half-detector in the guardrails section becomes a static 240px figure above the list.

---

## 7. Launch

Reference: `shots/launch-dark-1440-signedout.png`, `launch-dark-1440-code.png`, `launch-light-1440-signedin.png`, `launch-dark-390-code.png`.

### 7.1 Layout

Launch is the Home stage with the headline swapped for the sign-in step. The detector, the request field, the vertex button and the track chips are in **exactly** the same place as on Home, so going from Home to Launch moves nothing except the copy. There is no content below the stage.

| Element | Position |
|---|---|
| Step 1 "Sign in" | Top left, top 104px, max 520px wide. A 34px numbered circle, an h3, and the body for the current state |
| Label above the field | "2 · Your request" |
| Track chips | Under the field, as on Home |
| Readout | Bottom left. Header "This install". Rows listed in §7.3 |
| Detector | Empty: rings, quadrants and labels only. No runs |
| Top bar | As on Home. The in-page links are replaced by one link, "How it works", to `#home` |

### 7.2 Sign-in states

All strings marked fixed come from product spec §6.2 and may not be reworded.

| State | Step 1 shows | Step circle | Detector |
|---|---|---|---|
| Signed out | Status line "Workers: running as you (OBO, limited)" (fixed), then the button "Sign in with secure code" (fixed) | Outlined | Rings as drawn |
| Starting | The button shows a spinner and is disabled | Outlined | Rings as drawn |
| Code issued | A three-row panel (below) | Outlined | Ring 1 pulses between `--pf-ring` and `--pf-ring-strong`, 1.6 s loop |
| Wrong confirmation code, tries left | The panel, with "That code didn't match. N tries left." under row 3 in `--pf-deposit-ink`; the input keeps focus | Outlined | As code issued |
| Device code invalid, or three wrong tries | The signed-out state, plus "That sign-in expired. Start again." | Outlined | Rings as drawn |
| Device code not enabled | The signed-out state with the button disabled, plus the fixed error: "Device code sign-in isn't enabled on this workspace. A workspace admin can turn it on in Workspace settings → Previews → Device code authorization." | Outlined | Rings as drawn |
| Signed in | Status line "Signed in as you · all-apis · renews until 14:05 tomorrow" (fixed pattern; the time is real), then a quiet "Sign out" button | Filled with Lava | Rings as drawn |
| Expired | Status line "Your sign-in has expired.", then the button "Sign in again" (fixed) | Outlined | Rings as drawn |

Code-issued panel rows (labels fixed in meaning by spec §6.2):
1. "1. Open" — the verification URL in mono, with a "Copy" button.
2. "2. Enter this code" — the user code in 21px mono, letter-spaced 0.08em, with a "Copy" button.
3. "3. Paste the confirmation code Databricks shows you" — a mono input and the button "Finish sign-in".

"Copy" changes to "Copied" for 1.5 s. The confirmation input takes focus as soon as the panel appears.

No token, device code or refresh token is ever rendered, stored in the browser or logged. The page only shows what the status endpoint returns.

### 7.3 Readout rows on Launch

Each row shows a real value from the backend, or is left out. Nothing here is illustrative.

| Row | Signed out | Signed in | Source |
|---|---|---|---|
| Identity | the owner's user name | same | `/api/me` |
| Reach | OBO, limited | all-apis | auth status |
| Runs / Renews until | "Need the secure-code sign-in" | the renewal time | auth status |
| Sandboxes | Enabled / Not enabled | same | `/api/setup/status`, if reported |
| Injection judge | Warehouse found / No warehouse | same | `/api/setup/status`, if reported |
| Tracing | On / Not enabled on this workspace | same | `/api/setup/status`, if reported |

The secure-code endpoints belong to product issue 4 (#138). This page consumes whatever status shape that issue lands; it does not define a second one.

### 7.4 Request and track

- The field is filled with whatever was typed on Home. Focus lands in the field when the owner is signed in, and on the sign-in button when they are not.
- Chips: Connected ISV, MCPM, Built-On, Delta Sharing. Launch adds a fifth, "Not sure yet", which highlights no quadrant.
- Placeholder per track. Only the first is given by the product spec (§14); the others follow its pattern and are **Open (O-3)** for Partner Engineering to confirm:
  - Connected ISV: "Validate my connector repo for Connected ISV"
  - MCPM: "Validate my MCP server for MCPM"
  - Built-On: "Validate my product for Built-On"
  - Delta Sharing: "Validate my share for Delta Sharing"
- The vertex button is enabled when the field has text. Chat works without the secure-code sign-in (spec §6.1), so being signed out does not disable it. When signed out, a line sits under the chips: "You can chat now. Starting a run needs the secure-code sign-in."
- Submitting hands `{ text, track }` to the **existing** chat submit path in `App.tsx` and switches to `#workspace`. Do not write a second submit path. The track goes into the request text the agent sees, as a leading line "Track: Connected ISV".

---

## 8. The event display component *(Designer's call)*

One component draws the detector on Home (stage and guardrails section) and on Launch.

### 8.1 Geometry

All values are in the SVG user units of the reference (`viewBox="-410 -410 820 820"`, centre at 0,0).

| Part | Value |
|---|---|
| Core disc | radius 64, fill `--pf-fill`, 1px `--pf-ring-strong` |
| Rings 1–5 | radii 118, 172, 226, 280, 334; 1px `--pf-ring`; ring 5 is 1.5px `--pf-ring-strong` |
| Module band per ring | a 13px `--pf-fill` stroke at radius + 10, dashed into `10 + 6n` segments (n = ring number) with a 78 / 22 dash-to-gap ratio, rotated `11n` degrees |
| Outer band | circles at 352 (1.5px strong) and 392 (1px), with 48 radial dividers every 7.5° |
| Quadrant dividers | dotted lines (2 on, 6 off) at 0°, 90°, 180°, 270° from the core to radius 406 |
| Quadrant highlight | `--pf-ring-strong` at 9 % opacity filling the pressed quadrant between the core and radius 392 |
| Quadrant names | label type, set on arcs at radius 404 (top) and 418 (bottom) |
| Ring numbers | mono 10px, just right of the bottom of each ring |
| A run | a circle arc that leaves the centre at heading `a` with signed curvature radius `rho` and ends at a given radius. 2px, round caps |
| Result block | 28×18, at radius 358, rotated to the run's end angle |
| Stopped-action bars | two bars, 44×13 and 27×13, starting 2 units outside the ring, rotated to the branch's end angle |

The illustrative event on Home (heading in degrees, 0° pointing right, negative is upward; curvature radius; end):

| Agent | Heading | Curvature radius | Ends at |
|---|---|---|---|
| Claude Code | −78 | 520 | outer band |
| Claude Code | −52 | −430 | outer band |
| Codex | −34 | 610 | outer band |
| Claude Code | −14 | −380 | outer band |
| Codex | −66 | −900 | outer band |
| Claude Code, branch A | −6 | 150 | ring 2, amber bars |
| Codex, branch B | −96 | −170 | ring 3, amber bars |

The arc formula and the full drawing code are in the `<script>` block of `reference.src.html`. Port it; do not re-derive it.

### 8.2 Data model

```ts
type Agent = "claude" | "codex";
type Track = "connected_isv" | "mcpm" | "built_on" | "delta_sharing";
interface EventRun   { id: string; agent: Agent; heading: number; rho: number; state: "drafted" | "running" | "landed"; }
interface EventStop  { id: string; agent: Agent; heading: number; rho: number; layer: 2 | 3; key: string; }
interface EventModel { track: Track | null; runs: EventRun[]; stops: EventStop[]; synthetic: boolean; }
```

Home passes the fixed illustrative model with `synthetic: true`. Launch passes an empty model. The shape is ready for real runs when the workstation is re-skinned (§14); nothing in this work feeds it live data.

### 8.3 Two renderers, one box

- **SVG renderer (always present).** Server-less, in the main bundle, drawn exactly as the reference. It is what the page shows first, what reduced-motion users keep, and what every fallback returns to.
- **WebGL renderer (three.js, upgrade).** Loaded with a dynamic `import()` after first paint, into the same box, so nothing moves when it takes over. It adds depth; it adds no information.

WebGL renderer rules, all from `project-knowhow/frontend-motion-3d.md`, which is required reading:

- Only the new scene module imports `three`, with named imports. Nothing else may import it statically.
- Create the WebGL2 context yourself and pass it in. If `getContext("webgl2")` returns null, stay on the SVG.
- Render on demand. The frame loop runs only while something is moving. It stops when the stage is off screen (`IntersectionObserver`), when the tab is hidden, and under `prefers-reduced-motion`.
- Compile and draw one keeper material per shader variant at start, and hold them until dispose.
- On context loss, show the SVG at once and rebuild after 1.5 s; after more than two losses in 30 s, stay on the SVG.
- No textures, no post-processing, no bloom.

What the scene is:

- The detector is a barrel seen end-on. Each ring becomes a short cylinder along the view axis: depth `0.18 × radius`, so outer rings are deeper. Module bands are instanced quads on the cylinder surface. Ruled circles are fat lines (`Line2`) at the front rim.
- Runs become shallow helices: the same arc in the view plane, drifting back along the view axis by `0.12 × arc length`. Fat lines, 2 CSS px, no dashes except drafted runs.
- Stopped-action bars and result blocks are instanced boxes standing on their ring.
- Camera: long lens (vertical field of view 12°), looking down the barrel axis. At rest it is tilted 7° in pitch and −5° in yaw so the depth reads without input.
- Pointer: the tilt follows the pointer by up to ±6° on each axis with critically damped smoothing (settles in about 400 ms). Drag rotates up to ±30° yaw and ±18° pitch and springs back on release. Touch devices get the rest tilt only.
- Picking: a ray test against each run isolates it, the same as hovering its readout row.
- The DOM stays the source of truth for labels: quadrant names, ring numbers and the A/B keys are HTML or SVG laid over the canvas and positioned from projected points, so they stay sharp and readable by assistive technology.

### 8.4 Budgets

- Largest contentful paint is the headline; it must not wait for fonts longer than `font-display: swap` allows, for GSAP, or for three.js.
- The main entry chunk grows by no more than 25 kB (gzip) for both pages together, the SVG renderer included.
- The WebGL scene stays under 60 draw calls and holds 60 frames per second on an integrated GPU at 1440×900 and device pixel ratio 2 (cap the ratio at 2).
- With nothing moving, the page issues zero GL draw calls per second.

---

## 9. Motion *(Designer's call)*

GSAP through the existing `frontend/src/motion/` runtime (lazy `loadGsap()`, one `gsap.context()` per region, `clearProps` at the end of every tween). No new motion library.

**One clock.** Every timed value on these pages is derived from one base unit, `--pf-beat: 70ms`, and one curve, `cubic-bezier(0.16, 1, 0.3, 1)`.

**The focal sequence: the collision.** It plays once, on Home, on first paint, and never again in the session:

| Time | What happens |
|---|---|
| 0 ms | Rings, labels, headline, field and readout are already visible. Nothing fades in |
| 250 ms | Runs draw outward from the centre, one every 70 ms, each taking 900 ms |
| +1000 ms after each run starts | Its result block or amber bars appear in 250 ms, with no movement |
| ≈ 2.1 s | Everything is still |

After that the display does not move unless the owner acts.

**Feedback.**

| Trigger | Motion | Duration |
|---|---|---|
| Hover or focus a readout row or a run | Other marks drop to 25 % opacity | 150 ms in, 0 ms out |
| Press a track chip | The quadrant highlight cross-fades to the new quadrant | 200 ms |
| Typing in the field | The 36px joining line turns `--pf-ink` while the field has text | 150 ms |
| Hover the vertex button | Its outer ring grows from 9px to 14px offset. The button itself does not move or scale | 200 ms |
| Press the vertex button (Home) | The outer ring expands to radius 392 and fades as the copy cross-fades to the Launch controls | 420 ms |
| Submit on Launch | Same ring expansion, then the workstation appears | 420 ms |
| Sign-in succeeds | The step circle fills with Lava; rings 1 to 5 flash to `--pf-ring-strong` in order, one beat apart, and settle | 5 × 70 ms + 300 ms |
| Scroll through the guardrail rows | The matching ring changes colour | 200 ms |

**Home to Launch continuity.** Give the detector, the field, the vertex button and the chips the same `view-transition-name` on both pages and switch with `document.startViewTransition` where it exists. Where it does not, cross-fade the copy block in 200 ms. Either way those four elements do not move.

**Reduced motion.** No run drawing, no ring expansion, no pulse, no pointer tilt, and the SVG renderer only. Colour and opacity changes that confirm an action stay, at the same durations. The collision sequence is replaced by the finished picture.

**Not allowed.** Scroll-triggered fade-and-rise on sections, parallax, hover lifts on columns, looping ambient animation, anything that scales a pressed button (`project-knowhow/frontend-motion-3d.md` explains the lost-click bug).

---

## 10. Rive slots *(Decided: code-first; Designer's call on the contract)*

Rive files are drawn in the Rive editor. Coding agents cannot author them, and none exist. So every animation in §9 ships in code, and three places are built so a `.riv` file can replace the coded version later without a redesign.

Each slot is a component `MotionSlot` with a required coded fallback as its child. In this work the Rive path is **not** wired: `MotionSlot` renders its fallback. The contract below is what a designer builds against.

| Slot | Where | Artboard | State machine `main`: inputs |
|---|---|---|---|
| `vertex` | The collision button on Home, Launch and the close section | 152×152, transparent, button centred | `hover` (boolean), `armed` (boolean: the field has text), `fire` (trigger), `theme` (number: 0 dark, 1 light) |
| `signin-seal` | The Launch step-1 circle | 68×68, transparent | `state` (number: 0 signed out, 1 code issued, 2 signed in, 3 expired), `error` (trigger) |
| `run-record` | The five step numbers in "How a run goes" | 5 artboards, 96×96 each, named `step-01` … `step-05` | `play` (trigger), `theme` (number) |

Art rules for any future file: only the token colours in §4.1, lines at 1–2px, no gradients, no glow, no characters or mascots, and a still first frame that matches the coded fallback.

What turning Rive on would require, as its own piece of work with the owner's sign-off:

- The Rive runtime is WebAssembly. The app's CSP is `script-src 'self'` (`backend/codaf/auth/middleware.py:45`), which blocks WebAssembly compilation. It would need `'wasm-unsafe-eval'` added. That is a change to a security invariant (AGENTS.md invariant 8).
- The `.wasm` and `.riv` files are binaries in the release tag. The Marketplace build-to rules forbid prebuilt binaries (product spec §11). This needs the Marketplace PM's answer before any work.
- Both files must be served from the app's own origin (`connect-src 'self'`).

---

## 11. Truthfulness *(Designer's call)*

Product principle 2 is "the UI never shows a state the backend has not confirmed". For these pages that means:

- Illustration is labelled. The Home readout says "Illustrative run" and "Synthetic data", the two example lines in the guardrails section end in "synthetic example", and the footer repeats it.
- No numbers that the product spec does not state. The page uses exactly these: "about a second" (Sandbox ready), 0.9 and 0.8 (the judge blocks at 0.9 or above and flags 0.8 to 0.9 without blocking; owner decision 2026-12-19), 0.99 and 0 (verified judge scores), 401, "once a day" (24 h sign-in). No customer counts, time savings, percentages or benchmarks.
- No customer names, logos or testimonials. None exist.
- **Open (O-4): the v1 build does not ship everything the page describes.** Product spec §19 defers the evidence pack, the partner skills and `validate_pwaf` (issue 9) and the trace link on the run page (issue 10). The owner must choose one:
  - (a) Home describes the product as specified, and each part that is not in the running build carries a small label "Not in this build yet" driven by a capabilities field from the backend. Recommended.
  - (b) Home describes only what the running build does, and sections grow as issues land.
  Until the owner answers, build (a) with the label hard-coded on the evidence pack, the trace result and the tracks section, so the page is never untrue.

---

## 12. Constraints for the builder

- **CSP.** No remote fonts, scripts, images or video. Inline `style` attributes are allowed; inline scripts are not. The reference file uses an inline script because it is a document, not app code.
- **Lazy chunks.** `gsap` only through `motion/gsapRuntime.ts`; `three` only through the new scene module. Check the build output: the main chunk must not grow by a three.js-sized amount.
- **Fonts and the lockfile.** DM Sans is already installed. After `npm install @fontsource/dm-mono`, run `uv run --no-sync python scripts/rewrite_lockfiles.py`, or the Marketplace audit rejects the proxy URLs in `package-lock.json`.
- **Class names.** `frontend/src/styles.test.ts` fails on any `codaf-*` class a component renders that `styles.css` does not define. Use the prefix `pf-` for everything on these pages and keep the rules in a new file, `frontend/src/home/home.css`. Add the same guard for `pf-*`.
- **The global `button` rule** in `styles.css` sets `display: inline-flex` and a hover background on every button, and outranks single-class selectors on hover. Scope these pages under a root class `.pf-page` and reset buttons there.
- **jsdom.** No canvas and no motion runtime in unit tests. Gate WebGL on `canRenderWebGL()` and motion on `hasMotionRuntime()` as the existing components do.
- **Hot files.** `frontend/src/App.tsx` is being edited by product issue 4 (the header sign-in button). Everything here lives in new files under `frontend/src/home/`. The only edits to existing files are the route switch and the top-bar link in §5, made in one small PR by one owner.
- **Licences.** DM Sans and DM Mono are OFL-1.1. GSAP is under GreenSock's no-charge licence, already noted for the Marketplace review.

---

## 13. Work packages

Each is one PR. Packages 2 to 5 depend on 1 and can run in parallel after it.

| # | Package | Files | Done when |
|---|---|---|---|
| 1 | Tokens, fonts, page shell and routing | `frontend/src/home/home.css`, `frontend/src/home/PageShell.tsx`, `frontend/package.json`, the route switch in `App.tsx` / `main.tsx` | `#home` and `#launch` render an empty shell with the top bar in both themes; workstation hashes are unchanged; vitest and the build pass |
| 2 | Event display, SVG renderer | `frontend/src/home/eventDisplay/{model,geometry,EventDisplaySvg}.ts(x)` | The Home event matches `shots/home-dark-1440.png` and `home-light-1440.png`; geometry has unit tests for the arc formula and the seven illustrative marks |
| 3 | Home page | `frontend/src/home/Home.tsx` and section components | Matches every Home screenshot at 1440 and 390 in both themes; all copy is as in §6; isolate-on-hover works from keyboard and pointer |
| 4 | Launch page | `frontend/src/home/Launch.tsx`, `SignInStep.tsx` | Every state in §7.2 is reachable in a test with a fake auth client; submit goes through the existing chat path; the CUJ covers Home → Launch → Chat |
| 5 | Event display, WebGL renderer | `frontend/src/home/eventDisplay/eventScene.ts`, `EventDisplay.tsx` (renderer switch) | `data-renderer="webgl"` in headless Chrome; falls back to SVG on a null context and on context loss; zero draw calls at rest; budgets in §8.4 measured and stated in the PR |
| 6 | Motion and `MotionSlot` | `frontend/src/home/motion.ts`, `MotionSlot.tsx` | The collision sequence, the feedback table and the Home → Launch transition behave as in §9 under normal and reduced motion |

Package 4 needs the secure-code status and start endpoints from product issue 4 (#138). If that has not merged, build against a typed client interface with a fake and wire the real one when it lands.

---

## 14. The workstation re-skin *(later; not in this work)*

Recorded so the next piece of work starts from the same system:

- Map `--canvas`, `--surface`, `--ink`, `--rule` and `--accent` onto the `--pf-*` tokens. The accent `#c82d1c` becomes Lava `#FF3621`, with Navy text on it.
- DM Sans stays. Point `--font-mono` at DM Mono for run IDs, hashes and figures.
- The Factory Topology strip (`FactoryCanvas3D`) becomes a live event display fed by real runs through the `EventModel` in §8.2: one run is one line, a hook denial is an amber bar at ring 2, a judge block is an amber bar at ring 3, a run in `awaiting_input` is dashed.
- Status pills follow the same encoding: solid for landed, amber for stopped, dashed outline for drafted.

---

## 15. Verification

Per AGENTS.md and product spec §15:

- Real Chrome screenshots for every page and state, desktop (1440×900) and phone (390×844), light and dark. Compare each against the matching file in `docs/design/home-launch/shots/`.
- Extend `tests/test_e2e_playwright_cuj.py`: open the bare URL, see Home, type a request, press the vertex button, see Launch with the text carried over, complete the sign-in against the mock IdP, submit, land in Chat with the turn sent. Zero console errors and zero CSP violations.
- The DOM containment probe (no descendant outside its box, no horizontal page overflow) on Home and Launch at both sizes.
- Vitest for the geometry, every Launch sign-in state, the hover isolation, and the WebGL lifecycle with the mocked scene module.
- Keyboard: Tab order on Home is top bar, field, vertex button, chips, readout rows, then the sections. Every interactive element shows the 2px `--pf-ink` focus outline at 3px offset.
- The detector has `role="img"` and an `aria-label` that states the illustrative event in words. The readout is a real table or list, so the same facts are available without the picture.

---

## 16. Open items

| # | Item | Who decides | Until then |
|---|---|---|---|
| O-1 | Whether the bare URL keeps opening Home after the first launched request | Owner | Always open Home |
| O-2 | One-line description of each validation track | Partner Engineering | Show the track name and programme code only |
| O-3 | Example request text for MCPM, Built-On and Delta Sharing | Partner Engineering | Use the pattern in §7.4 |
| O-4 | Whether Home describes the full product or only the running build | Owner | Describe the full product and label the three unshipped parts |
| O-5 | Turning Rive on (CSP and Marketplace questions in §10) | Owner and the Marketplace PM | Coded animation only |
| O-6 | Theme toggle icon and placement detail in the top bar | Builder | Reuse the workstation's existing toggle control |
