---
description: Daily-driver ergonomics (#108). Runs above the fold with the Register a factory form behind a header disclosure, focus requests that survive a view switch, ⌘K palette actions (new threads, per-factory GitHub sync, reopen History threads), palette ordering and selection pitfalls, and the ellipsizing palette row.
---

# Daily-Driver Ergonomics Know-How

Verified while building issue #108 (`frontend/src/App.tsx`, `components/CommandPalette.tsx`,
`styles.css`) with `App.dailyDriver.test.tsx`, `styles.test.ts` (was `styles.dailyDriver.test.ts`), the extended
`tests/test_e2e_playwright_cuj.py`, and three live `DualListenerServer` + pgserver harnesses
(2 factories + GitHub, 0 factories, 2 factories signed out) in headless Chrome at 1440×900 and
1280×800, light and dark.

## Factories & Runs layout
- Order: header (with `+ Register a factory`) → form (only when open) → `RunsPanel` → a
  `Factories` group. With 5 seeded runs and the topology strip expanded, the first run card's
  top sits at 341px at both viewports; the first factory card starts near 1330px.
- The form is shown when `factoryFormOpen || (factories.length === 0 && loadState !== "loading")`.
  Without the `loadState` guard, a reload on `#factories` flashes the open form until
  `/api/factories` answers, then collapses it.
- At zero factories there is no toggle (nothing to collapse to). A successful create sets
  `factoryFormOpen` false, so the first factory and every later one tuck the form away.
- The toggle keeps one accessible name (`+ Register a factory`) and reports state through
  `aria-expanded`. Its open tint needs the `:hover:not(:disabled)` twin (see
  `frontend-css-layout.md`).
- `styles.test.ts` treats every `codaf-*` token in a `.tsx` file as a class, ids included. An
  `id="codaf-register-factory"` failed it; the form id is `register-factory-form`.

## Focusing a field after a view switch
- Palette actions and `open_factory_form` change the tab and want the caret in a field that
  mounts in that same render. A `focusRequest` state (`{target, seq}`) plus an effect on it
  focuses after the commit. Bumping `seq` repeats the request. The effect depends only on the
  request, so a later tab change never steals focus again.

## ⌘K palette commands
- Order matters because Enter runs the first match: views, then actions (`New Ask Genie thread`,
  `New Plan Coding thread`, ...), then Factory jumps, then `Sync GitHub Issues: <name or id>`,
  then `Open thread: <title>` for `conversations.slice(0, 10)` (the API sorts History
  `updated_at DESC`). Sync rows come after the Factory jumps so `factory` + Enter still
  navigates. `App.test.tsx` also requires that no built-in label contains "factory".
- Blocked sync (`!githubConfigured` / `!githubLogin`) keeps the row, shows a short hint
  (`GitHub not set up` / `Connect GitHub`), and when run opens Settings › Connections with the
  same `syncBlockedReason` the factory card shows, as an error notice.
- `paletteCommands` is a `useMemo`. A plain `async` handler captured in it keeps the first
  render's closure (`csrfToken === ""` makes `handleSyncFactory` return early). Handlers the
  palette calls must be `useCallback`s listed in the deps.

## Palette selection pitfalls (real Chrome only)
- Chrome dispatches synthetic mouse moves after layout changes, so a palette row that opens
  under a resting pointer gets `mouseenter` and becomes `activeIndex`. That index survived
  typing: Enter ran a later match, or nothing when the index was past the filtered list. The CUJ
  failed intermittently on `Open thread` + Enter after an earlier click left the pointer
  mid-page. Every query change now resets `activeIndex` to 0. The jsdom repro hovers row 1,
  types `thread`, and expects the first match.
- With 25+ commands the list scrolls. The selected row is kept visible with
  `scrollIntoView?.({ block: "nearest" })`. jsdom has no `scrollIntoView`, so call it optionally.

## Palette row CSS
- Rows are `<button>`s (global `display: inline-flex`). Long titles need
  `.codaf-palette-label { flex: 1 1 auto; min-width: 0 }` and an ellipsized
  `.codaf-palette-text` (`min-width: 0; overflow: hidden; text-overflow: ellipsis;
  white-space: nowrap`). The hint is `flex-shrink: 0; white-space: nowrap`. The full label sits in
  the row's `title`.
- Group badges use `flex: 0 0 60px` instead of `min-width: 50px`. A minimum lets a longer
  group name widen its badge and start its label further right than the others. At 60px,
  `Factory` (the longest group) fits at 0.72rem with no clipping (`scrollWidth <= clientWidth`
  in Chrome), and View / Action / Thread / Factory labels share one column.

## QA harness notes
- `python -I` ignores `PYTHONPATH`, so `/tmp/codaf-visual-qa/pylib` playwright fails to import.
  Run the QA script without `-I`, from a script directory you own.
- The harness serves `frontend/dist` from disk, so rebuilding while the servers run is picked up
  on the next page load.
- A screenshot taken right after a palette action can catch the scrim mid-fade. Wait for
  `[data-testid="command-palette"]` to detach first.
