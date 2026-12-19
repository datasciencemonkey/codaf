# Workstation Re-skin, Part 1: Tokens, DM Mono, Lava, Status Pills (#161)

Design spec `docs/superpowers/specs/2026-12-18-partyfact-home-launch-design.md` §3, §4.1, §14.
Part 2 (the topology strip as a live event display) waits for the WebGL renderer switch (#151).

## Tokens (`frontend/src/styles.css` `:root`, `:root[data-theme="dark"]`)
- `--pf-*` stays scoped to `.pf-page` (#147), so the workstation **restates** the values on its
  own root rules instead of referencing them: `canvas = --pf-ground`, `surface = --pf-panel`,
  `ink = --pf-ink`, `ink-secondary = --pf-ink-2`, `rule = --pf-rule` (rgba), `rule-strong =
  --pf-ring`, `accent = --pf-lava`, `on-accent = --pf-on-lava`, `hit = --pf-hit`, `warn =
  --pf-deposit-ink`, `warn-border = --pf-deposit`. Light `--rail` and dark `--surface-subtle` are
  `--pf-fill`. `styles.test.ts` parses both files and holds the mapped pairs equal.
- Keep any token `FactoryCanvas3D` reads (`--surface --ink --ink-muted --fabric-wire --ok
  --warn-border --err`) a hex (`#rgb`/`#rrggbb`): `readPalette` drops anything else and falls back to the
  old slate hex values.
- Off-spec on purpose, to clear 4.5:1 on the rail and on tinted pills: `--ink-muted` light
  `#536870` (spec ink-3 `#5A6F77` is a marginal 4.51 on the rail) and dark `#9fb1b8` (spec
  `#8FA3AB` is 4.45 on the warn tint over `--surface`); `--ok`
  light `#007a53` (`#00875C` is 3.88 on the rail); `--info` light `#1d67a3`, dark `#6bb6ec`;
  `--err` dark `#ff8f87`. The test fails with the exact pair if a later edit drops one below.
- Lava is a fill with Navy text (4.65:1; white is 3.62 and fails). `--accent-hover` is
  **lighter** (`#ff5f46`, 5.59) in both themes: darkening a Lava fill lowers Navy-text contrast.
  Accent text (`--accent-ink`, focus rings, selected nav/history/chips) stays a darker
  (`#bd2b26`) / lighter (`#ff7a66`) Lava ink, since Lava text on Oat is 3.4:1.
- Some tokens now share a value: dark `--rail` = `--surface` (`#11292f`), light
  `--surface-subtle` = `--canvas` (`#f9f7f4`). The rail and cards are told apart by their rules.
- New tokens: `--hit`/`--on-hit` (landed block), `--warn-fill`/`--on-warn` (solid amber with Navy
  text, 8.87:1).
- `--font-mono` is `"DM Mono"`; the faces are already imported in `main.tsx` (#154). The xterm
  `fontFamily` in `TerminalView.tsx` is a separate literal and was left alone (terminal is off).
- DM Mono ships 400 and 500 only, so a mono rule at 600+ gets a synthesised bold. The ones that
  had one (the secure code, the ug badge, the preference key) are capped at 500, and
  `styles.test.ts` fails on any new mono rule above 500.

## Status-pill encoding (§3, §14)
- Run states (`RunsPanel.stateTone`, AttentionQueue run kinds): `done`/`in_review` →
  `is-landed` (solid `--hit`); `failed`/`needs_human`/`paused_auth` → `is-stopped` (amber);
  `awaiting_input` and the "Ticket Approval" pill → `is-drafted` (dashed outline);
  `queued`/`dispatched`/`running`/`publishing` → `is-info` (blue, because amber now means stopped).
  Generic `is-ok`/`is-warn`/`is-err` pills (Settings, rail status, banners) are unchanged.
- `RunResults` tones: `pr_opened` → `landed` (solid `--hit` bar), `failed`/`hardening_failed` →
  `warn`, `awaiting_input` → `drafted` (dashed card). The `err` tone and `.codaf-rr.is-ok/.is-err`
  rules are gone.
- Judge pills (#156) without red: "Blocked" is solid `--warn-fill` with `--on-warn` text,
  "Flagged, not blocked" keeps the amber outline on `--warn-tint`. Fill versus outline keeps
  them apart in both themes, as well as the label. The blocked row's left bar is the fill colour.
- Not re-skinned (part 2 / later): the topology strip still draws `needs_human`/`failed` nodes in
  `--err` and live runs in `--ok`, so it disagrees with the amber/blue pills until #151's event
  display replaces it; links and selected states still use the Lava-family `--accent-ink`
  (spec §3 keeps Lava off links); console/diff colours are GitHub-dark literals (all AA on the
  Navy console).

## Visual verification without new Chrome tests
- A throwaway pytest file outside `tests/` can reuse the CUJ fixtures:
  `PYTHONPATH=tests uv run --no-sync pytest -p conftest -o addopts="" <file>` loads
  `tests/conftest.py` (`pg_dsn`, the chrome gate) as a plugin. Importing a CUJ's test function
  into the file re-runs it; patching its module-level `VIEWS` list changes the viewport (#138's
  desktop is 1280x840).
- A WCAG audit script (walk every text node, composite each ancestor's background and the
  element's opacity, compare with the 4.5/3:1 threshold) run on each view found 0 failing pairs
  before and after; 61 distinct pairs, 11,101 text runs after (rebased on a2a8673). The lowest are Navy on Lava
  (4.65) and the dark `--ok` on its tint (4.68).
- No layout shift check: all 106 before/after screenshots have identical pixel
  dimensions, and the DOM containment probe is clean on every view.
- A Chat thread reopened from History after a reload renders no turns in this harness (same on
  main), so capture Chat in the live page after the turn, switching theme via
  `document.documentElement.dataset.theme` (the phone toggle is inside the closed drawer).
