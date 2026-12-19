---
description: Chat starter chips and readable Learned Preferences (#114). One-tap starters that send, or only fill the composer while another thread's turn runs; plain-English scope/status/source badges for every source_type the backend writes; why `text-overflow` ignores an inline-flex pill; `1fr` vs `minmax(0, 1fr)` for long values; bare answer URLs on a 390px phone; tapping chips without duplicate locators in Playwright; and the pgserver a full pytest run can leave behind.
---

# Chat Starters & Learned Preferences UX Know-How

Verified while building issue #114 (`components/ChatStarterChips.tsx`, `components/PreferencesPanel.tsx`,
`App.tsx` empty-Chat block, `styles.css`). Tested with `ChatStarterChips.test.tsx`,
`App.chatStarters.test.tsx`, `PreferencesPanel.test.tsx`, `styles.test.ts` (was `styles.onboardingPrefs.test.ts`), the CUJ, and
real headless Chrome at 1440×900, 1024×768 and iPhone 390×844 (light and dark) against the live
`DualListenerServer` + pgserver.

## Starter chips: send vs fill
- The empty state renders when `turns.length === 0 && !liveTurnOnScreen`. That includes the case
  where **another thread's turn is still running** (New Thread during a turn), so `submittingTurn` can
  be true while the chips are visible.
- No turn in flight: `void runGuarded(() => handleSubmitPrompt(starter, mode))`. Pass `mode`
  explicitly: the chip belongs to the mode it was shown for.
- Turn in flight: only `setPrompt(starter)` + `composerRef.current?.focus()`. Calling
  `handleSubmitPrompt` there would show the "Wait for the running turn" notice. The composer is enabled
  in this state because only `liveTurnOnScreen` disables it.
- Chips must be `type="button"`. They sit next to the composer `<form>`, and a default `submit`
  button would send whatever is in the textarea.
- `App.tsx` has a local `PromptMode` that it does not export. The component declares its own
  `StarterMode` union, which matches it structurally, so it never has to import from `App.tsx` (that
  would be a circular import).

## Preference badges
- The backend writes `human_prefer` (API default), `owner_turn_distilled` (turn distiller) and
  `llm_suggested` (A2UI `save_preference_suggestion`). The issue also named `auto_distilled`, `review`
  and `pr_review`. Map all of them, and turn anything else into words (`_`/`-` become spaces, first
  letter capitalised) so a new source never shows up as snake_case.
- Promoting to global sets `factory_id = NULL`, so the scope badge reads `Global` with no id. A factory
  pref without an id falls back to `Factory`.
- Cards carry `data-pref-id` and badges carry `data-testid="pref-status|pref-scope|pref-source"`. The
  CUJ used to wait for the raw `'[global'` substring. It now waits for the scope badge to read `Global`.

## CSS pitfalls found in real Chrome
- **`text-overflow` does not reach an inline-flex pill's text.** `.codaf-pill` is
  `display: inline-flex` with `overflow: hidden; text-overflow: ellipsis`, but the text is an anonymous
  flex item, so a long `Factory: <id>` was cut mid-word with no `…`. `display: block` on
  `.codaf-pref-badges > .codaf-pill` brings the ellipsis back, and the full text goes in `title`.
  Other single-line pills have the same latent issue.
- `grid-template-columns: 1fr 1fr` keeps a min-content floor. Use `repeat(2, minmax(0, 1fr))` and
  `min-width: 0` on the boxes, then `overflow-wrap: anywhere` on the key, value and signal.
  `white-space: pre-wrap` on the verbatim value keeps the owner's line breaks.
- Drop the inline-chip styling (border, background, padding, `box-decoration-break: clone`) from the
  global `code` rule when a `<code>` is a block value. Otherwise every wrapped line gets its own
  bordered fragment.
- The mocked Genie answer has a bare `https://github.com/...` link with no break opportunity, and it
  ran past the Chat card at 390px. `.codaf-md-link { overflow-wrap: anywhere; }` fixes it. Only the
  tapped-starter answer at phone width exposed this.
- A chip's `:hover` must be `.codaf-starter-chip:hover:not(:disabled)`, (0,3,0), to beat the global
  `button:hover:not(:disabled)`, (0,2,1). Phones get `width: 100%` and `min-height: 44px` chips through
  a separate `@media (max-width: 640px)` block, so the shared 860px block stays untouched.

## QA harness notes
- `python -I` ignores `PYTHONPATH`, so it hides the Playwright copy in `/tmp/codaf-visual-qa/pylib`.
  Run QA scripts without `-I`.
- Once a starter has been tapped, the History rail gets a button with the same accessible name.
  Scope chip locators to `get_by_test_id("chat-starters")`, or strict mode fails.
- Use `locator.tap()` in `is_mobile`/`has_touch` contexts and `expect_request` to assert that the tap
  POSTs `/api/a2ui/turn` with the starter and the active mode.
- `PreferenceStore` rejects a `pref_key` over 64 characters, so long-key seed data has to stay under
  that.
- After a full `.venv/bin/pytest -q`, the session's pgserver Postgres (`/tmp/codaf_pg_*`) was still
  running. Its `.handle_pids.json` named a dead pid, and the fixture's `rmtree` had not run. A
  single-file CUJ run cleaned up fine. Check `pgrep -af "postgres -D"` after test runs and stop
  leftovers with pgserver's `pginstall/bin/pg_ctl -D <dir> stop -m fast`.
