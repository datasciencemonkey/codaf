# Home/Launch Package 1: Tokens, Fonts, Page Shell and Routing (#147)

Verified while building the shell that Home/Launch packages 2 to 6 build on. Design spec:
`docs/superpowers/specs/2026-12-18-partyfact-home-launch-design.md` §4, §5, §12.

## Route switch (`frontend/src/home/Root.tsx`, `routes.ts`)
- `main.tsx` mounts `Root`, not `App`. `Root` reads `location.hash` through `useSyncExternalStore`
  and `resolvePageRoute()`:
  - `""`, `#`, `#home`, `#/home` and Home's section anchors (`#run #layers #back #tracks #before`,
    `HOME_SECTIONS`) → `"home"`;
  - `#launch` / `#/launch` → `"launch"`;
  - everything else, **unknown hashes included** → `"workstation"`, which mounts `App` unchanged
    (it still falls back to the Attention Queue on an unknown hash).
- The section anchors must resolve to Home. Otherwise clicking "Guardrails" (`#layers`) would
  unmount Home and open the workstation.
- `App` is untouched by the switch, so every `render(<App …/>)` test keeps working. `Root` takes
  a `workstation` prop. `Root.test.tsx` passes a fixture-mode `App` and drives every workstation
  hash through it.
- Going Home → workstation **mounts a fresh `App`**, and going back unmounts it. Package 4's
  "submit lands in Chat with the turn sent" must carry `{ text, track }` across that remount
  (into `App`'s existing submit path), because the Launch page and `App` are never mounted at
  the same time.
- Leaving the workstation for Home closes a live chat stream and drops the composer draft and an
  in-progress secure-code sign-in. `App`'s cleanup is complete, so nothing leaks, and the initial
  fetches run again on return.
- `PAGE_HASH` (`#home`, `#launch`) and `WORKSTATION_HASH` (`#workspace`) are the link targets.
- The workstation's way back is its rail brand: `<a class="codaf-brand-ident codaf-brand-home"
  href="#home">`. `App.test.tsx`'s old "no `<a>` anywhere" check is now scoped to the untrusted
  banner, and the test asserts the page's only link is `#home`.
- The rail brand reads "PartyFact" under "Partner validation factory" and draws the same
  three-circle mark as Home's top bar. The SVG lives once in `components/PartyFactMark.tsx`
  (takes a `className`): `PageShell` passes `pf-mark-icon`, the rail passes `codaf-mark` (Lava via
  `--accent`, 22px; the old "CF" chip is gone). The composer's `aria-label` is "Unified PartyFact
  Prompt" and the desktop-notification titles start "PartyFact — ". Left on "CoDAF" on purpose,
  as backend-owned or identifiers: the A2UI card title "CoDAF Planner" (`a2ui/engine.py`,
  `llm/orchestrator.py`, `App.tsx`'s local card), the WebAuthn `rp.name`, and the `X-CoDAF-*`
  headers.

## PageShell API (`frontend/src/home/PageShell.tsx`)
- `<PageShell page="home" | "launch">{children}</PageShell>` renders
  `div.pf-page[data-page]`, then `header.pf-bar` (mark + "PartyFact" → `#home`, nav, "Open
  workstation" → `#workspace`, `ThemeToggle`), then `main.pf-main` holding `children`.
- The nav is Home's five section links (`aria-label="On this page"`). On Launch it is a single
  "How it works" → `#home` (`aria-label="Pages"`).
- `usePageTheme()` returns `{ theme, toggleTheme }` for content inside the shell (the detector,
  the WebGL scene and Rive `theme` inputs). It throws outside a `PageShell`.
- The bar is `position: absolute` over the page with no background (§6.1). Pages lay out their
  own stage under it; `--pf-bar-height` is `68px`.
- Packages 3/4: render `<Home />` / `<Launch />` from `Root` in place of the bare `<PageShell>`,
  each wrapping its content in `PageShell`.

## Theme
- `useThemeMode()` (`home/theme.ts`) reads `codaf-theme`. When nothing is stored it uses
  `prefers-color-scheme`. It writes `data-theme` and the key on every change, **mount
  included**, as the workstation does. That way opening the workstation keeps the theme the owner
  just saw (the workstation's own unstored default is still `light`, unchanged).
- O-6: `components/ThemeToggle.tsx` is the old rail button, extracted with the same label, title,
  `data-testid="theme-toggle"` and Moon/Sun icons. The rail uses `className="btn-icon"` (the
  default) and the shell uses `pf-theme-toggle`.

## Tokens and CSS (`frontend/src/home/home.css`)
- Every §4.1 colour token: `--pf-ground --pf-panel --pf-fill --pf-ink --pf-ink-2 --pf-ink-3
  --pf-ring --pf-ring-strong --pf-lava --pf-on-lava --pf-claude --pf-codex --pf-deposit
  --pf-deposit-ink --pf-hit --pf-rule`. The non-colour tokens: `--pf-sans --pf-mono --pf-radius
  (3px) --pf-pad --pf-section-pad --pf-bar-height (68px) --pf-beat (70ms) --pf-ease`.
- Tokens are declared on `.pf-page` (light, the default) and `:root[data-theme="dark"] .pf-page`,
  **not on `:root`**, so they cannot reach the workstation before the §14 re-skin. As a result
  they do not exist outside `.pf-page`, so a portal rendered to `document.body` will not see them.
- `homeStyles.test.ts` enforces: exact token values; design tokens declared only on the two
  root rules; `home.css` reads no non-`--pf-*` variable; no `url(`, `@import`, gradients or
  non-`none` shadows; the focus outline; the button reset. It also fails on any `pf-*` class a
  `.tsx` renders that `home.css` does not define. Copy words such as `pf-guard`/`pf-run` are
  allowlisted in `notClasses`, and the scan skips `--pf-*` custom properties.
- **Button contract.** `styles.css` skins every `<button>` plus `:hover:not(:disabled)` (0,2,1),
  `[aria-pressed="true"]` (0,1,1/0,3,1) and `:active…` (0,5,1). `.pf-page :where(button)`
  resets layout and type at (0,1,0), so any later single class overrides it. Background, border
  and ink are routed through `--pf-btn-bg`, `--pf-btn-border` and `--pf-btn-ink` in **every**
  state. A page button is restyled by setting those variables on its class, `:hover` or
  `[aria-pressed]`, never by setting `background` directly, which the state resets would beat.
  Real Chrome asserts the hovered toggle stays transparent with a `--pf-ring-strong` border.
- `.pf-page :where(a) { color: inherit }` is (0,1,0) for the same reason: a single class
  (`.pf-mark`, a Lava CTA link with `--pf-on-lava` text) must be able to colour a link.
- **Do not mount workstation components (`SecureCodeSignIn`, `btn-*` buttons) inside
  `.pf-page`.** The reset strips their skin (it ties `.btn-primary` and wins on order, and its
  state rules beat every workstation hover). Restyle them through `--pf-btn-*` or build
  pf-* counterparts.
- Every selector in `home.css` must contain `.pf-` (guarded): a bare element rule would leak into
  the workstation through the shared bundle.
- Vitest blanks CSS unless it matches `css.include` in `vite.config.ts`. That list now holds
  `styles.css`, `home.css` and `@fontsource/dm-(sans|mono)/`, so `?raw` reads real source.

## Top bar breakpoints
- The five Home links need about 1040px beside the mark and the actions. The reference bar has
  no toggle and already overflows from 901px to about 980px. Home's links therefore hide at
  `max-width: 1080px`, and Launch's single link stays until 900px. Below 900px all links hide
  and "Open workstation" plus the toggle stay (they fit in 390px with a 12px gap and 12px
  padding).

## Fonts
- `@fontsource/dm-mono` 5.3.1 (OFL-1.1) is imported at weights 400 and 500 in `main.tsx`, next
  to DM Sans. Font files are fetched only when a face is used. `npm install` writes
  `npm-proxy.cloud.databricks.com` into `package-lock.json`, so run `uv run --no-sync python
  scripts/rewrite_lockfiles.py` afterwards.
- The licences are in `frontend/licenses/DM-Sans-OFL.txt` and `DM-Mono-OFL.txt`, copied from the
  packages. `home/fonts.test.ts` checks them and checks that every `@font-face` `url()` is a
  bundled `./files/*.woff2|woff`.
- Bundle delta for this package against 8951382: main JS +0.94 kB gzip (116.14 → 117.08), CSS
  +1.11 kB gzip (11.60 → 12.71, mostly the DM Mono `@font-face` rules). This counts against the
  §8.4 25 kB budget.

## Real-Chrome verification
- `tests/test_e2e_home_shell_147.py` (skips without Chrome + `frontend/dist`) runs the live
  `DualListenerServer` with its real CSP. Its probe `_SHELL_VIOLATIONS_JS` checks that no
  descendant sits outside `.pf-page` or `.pf-bar`, that the mark, nav and actions do not overlap,
  and that the page does not scroll sideways. The test also checks that both fonts load with
  `document.fonts.load`, records every request that is not same-origin, collects
  `securitypolicyviolation` events, and drives the Home → workstation → Home round trip.
- **The bare URL is Home now.** Any CUJ that opened `/` expecting the workstation must open
  `/#attention`, as `tests/test_e2e_playwright_cuj.py` now does after asserting Home.
- Screenshots: `CODAF_CUJ_SCREENSHOT_DIR=.factory/code-a-f/cuj-screenshots/147 uv run --no-sync
  pytest tests/test_e2e_home_shell_147.py` writes `147-{home,launch}-{1440x900,390x844}-{light,dark}.png`.
