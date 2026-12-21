# Home/Launch Package 3: Home Page (#149)

Verified while building Home on top of the shell (#147) and the SVG detector (#148). Design spec:
`docs/superpowers/specs/2026-12-18-partyfact-home-launch-design.md` §6, §11, §15.

## Files (`frontend/src/home/`)
- `Home.tsx`: the page. It holds `text`, the pressed `track` and the isolated readout key. The
  stage model is `{ ...ILLUSTRATIVE_EVENT, track }`, so a chip moves only the quadrant highlight.
- `RequestBeam.tsx`: the request field plus the vertex form, used twice (the stage and the close).
  Both share one `text` state. Empty text is allowed on Home.
- `HomeReadout.tsx`: `readoutRows(model)` (from `summarizeEvent`), the `<table>` readout,
  `markKey(g)` and `applyIsolation(root, key)`.
- `HomeSections.tsx`: the five sections, the close and the footer. All copy follows §6.3 with the
  judge-band correction.
- From #150: `handoff.ts` (`goToLaunch`) and `tracks.ts` (chip labels and per-track placeholders).
- `home.css`: Home's own rules sit after the Launch section. The request line, the vertex, the
  chips and the readout base are shared with Launch and are defined once, in the Launch section.
  #149 changed three of them to match the shots, and Launch gets the same fixes: the label line
  height, the input padding and the vertex border.

## Home → Launch hand-off
- `goToLaunch` writes `sessionStorage["pf-launch-draft"] = JSON.stringify({ text, track })` and
  sets `location.hash = "#launch"`. Launch reads it with `readLaunchDraft`. Home only writes.
- `track` is a `Track` from `eventDisplay/model.ts`, or `null` (Launch's "Not sure yet").
- The tracks section's column headings use `goToLaunch` too: the current text, with that track.

## Isolate-on-hover (§6.2, §9)
- Readout rows are keyed `agent:<agent>`, `mark:<stop id>` or `landed`.
- `applyIsolation` sets `data-dim="all"` on every `g[data-mark]` that does not match, and clears it
  for `null`. For `landed`, groups with a `.pf-det-hit` get `data-dim="line"` instead, so the run
  line fades and the result block stays.
- CSS fades the group's children to 0.25 with the 150 ms transition declared only on the dimmed
  state. Removing the attribute therefore restores at once.
- The attribute is written imperatively from a layout effect: `EventDisplaySvg` is not touched.
  The WebGL renderer (#151) must read the same key (or the same `data-dim` contract) to isolate.
- Rows are `<tr tabIndex=0>` with `<th scope=row>`. The pointer key and the focus key are kept
  apart (`hovered ?? focused`), so moving the pointer off a row falls back to the focused row
  instead of clearing it.
- The detector listens to `pointerover`: `closest("[data-mark]")` → `markKey`, otherwise `null`.
  So moving onto a ring clears the highlight, and the row gets `.is-on`.
- In Chrome the row update after `pointerover` is not synchronous (continuous event priority).
  Wait for `.pf-readout-row.is-on` rather than asserting straight away.

## Matching the reference pixel for pixel
- The stage at 1440×900 diffs to 0 px over 40/255 in both themes, below the top bar (the shell's
  toggle shifts the nav). The method: render `reference.html?page=home&still=1&theme=…` (git-ignored
  since #200: rebuild it as in `local-dev-and-ci.md`) and the
  app in the same viewport, then compare element boxes (`getBoundingClientRect` + `scrollY`) for
  mapped selectors. That finds offsets to the pixel, faster than reading screenshots.
- The workstation's global rules that leak into `.pf-page` and had to be undone:
  - `h1,h2,h3 { text-wrap: balance }` changes the headings' line breaks. Reset with
    `.pf-page :where(h1)… { text-wrap: wrap }`.
  - `input { padding: 7px 11px; min-width: 190px; border-radius: 7px }` moves the placeholder.
    The reference keeps the browser's own `1px 2px`.
- The button reset's transparent 1px border shrinks a `::before` ring by 1px, because `inset` is
  measured from the padding box. `.pf-vertex` sets `border-width: 0` so the ring sits 9px out.
- Its `ol`/`ul` keep the browser's 40px padding: the before-you-start list and both bullet lists
  are indented by that amount.
- `.pf-section p` (0,1,1) would beat `.pf-lede`'s 44ch. The section rule is `:where(.pf-section) p`.
- A table `border-top` sits **below** a `<caption>`, because the caption is outside the table box.
  The Home readout puts the top rule on the caption. Its two labels are a float plus one line box
  at the labels' height.
- `homeStyles.test.ts` splits selectors on commas. Write `:where(h1), :where(h2)…` as separate
  selectors, each with `.pf-page`.

## Deliberate departures (stated in the PR)
- **Phone lede (gap raised, not departed from).** The reference's `max-width: min(430px, 34vw)`
  is not reset below 900px, so its shots show a 133px, 17-line lede column at 390. §2's rule
  ("match the reference and raise the gap") applies, so Home matches it. The one-line fix for the
  owner is `.pf-copy .pf-lede { max-width: 44ch }` in the phone block.
- **Label line height.** The spec table says 1.2 and the reference renders 1.55. `.pf-label` is
  1.55, which is shared with Launch: Launch's phone stack moves down about 4px.
- **O-4.** "Not in this build yet" appears on the evidence pack, the trace result and the tracks
  section. The reference has no such label.
- `/api/setup/status` reports none of the six prerequisites, so "Before you start" shows text
  only.
- The layers section's scroll-linked ring highlight is in the §9 feedback table. It is left to
  package 6 (motion).
- On the phone, the tracks columns for MCPM and Built-On have no programme code, so they are one
  line shorter than the reference's `&nbsp;` paragraphs.

## Guardrails half-detector
- It is a second `EventDisplaySvg` (`track: null`, `aria-hidden`) inside `.pf-wedge`
  (`aspect-ratio: 500/840`, `overflow: hidden`). The SVG is `width: 164%`, `left: -66.8%` and
  `margin-top: 2%`, all of the box width. That reproduces the reference's
  `viewBox="-76 -420 500 840"` crop without changing the renderer's fixed viewBox.
- The containment probe in `tests/test_e2e_home_shell_147.py` now intersects each rect with its
  overflow-clipping ancestors. Otherwise the clipped SVG reports spills. The general CUJ's probe
  (`tests/test_e2e_playwright_cuj.py`) also opens Home, so it skips `.pf-wedge`.
- The close's beam keeps a 38px right margin, because the vertex hangs 38px past the field's line.
  At 901px it otherwise spilled off the page. The reference has the same bug.

## Verification
- CUJ (`tests/test_e2e_home_shell_147.py`, desktop light):
  - Tab from `body` to the close: the §15 order, and `solid 2px 3px` in ink on every stop.
  - A focused Codex row leaves only runs 3 and 5 at opacity 1.
  - A hovered stop row isolates `stop-a`, and a hovered run lights "Claude Code".
  - Enter carries `{text, track}` to `#launch`.
- The matrix adds `149-home-{view}-{theme}-full.png`.
- Bundle delta against a2a8673 (main with Launch, Night Owl removed): main JS +3.48 kB gzip
  (124.01 → 127.49), CSS +1.14 kB gzip (14.54 → 15.68).
- Packages 1 to 4 together have now used about 15.7 of the §8.4 25 kB: #147 2.05, #148 2.95,
  #150 6.09 (measured 9578f03 → 0e5ccab) and #149 4.62.
