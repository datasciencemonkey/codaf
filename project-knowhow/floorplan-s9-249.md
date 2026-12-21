# Floorplan S9: the Floor is the default, the old screens are gone (#249)

Spec §2.1 (after S9), §3.2, §3.4, §7.5 of `docs/superpowers/specs/2026-12-20-partyfact-floorplan-design.md`.
Builds on S0 (`floorplan-s0-201.md`) and S6 (`floorplan-s6-224.md`).

## The flip
- **`main.tsx` mounts the Floor for every URL.** `parseFloorHash` already stripped `#`/`#/` and
  `floor/`, so the §2.1 legacy map (`LEGACY_FLOOR_REDIRECTS`) works on bare hashes with no
  change: `useFloorRoute` replaces the hash in place (`history.replaceState`, no history entry).
  The bare URL becomes `#floor` (`#home` since #301, with the old Home's anchors, `#launch` and
  unknown hashes: `home-271.md`); `#workspace` docks the agent panel (it opens at `dock`, which a
  phone shows as the bottom sheet); `#settings` opens Connections; `#skills` and
  `#settings/preferences` the Agent sheet; everything else (Home's anchors, the old tabs,
  `#terminal`, unknown) the plain Floor. `Root`/`routes.ts` went; `HOME_SECTIONS` moved into
  `floorRoute.ts`.
- **The Floor stays its own chunk.** `main.tsx` calls `import("./floor/FloorRoot")` at module
  evaluation and hands that promise to `lazy()`, so the download starts as the entry runs (no
  waterfall behind React's first render). A static import would have made the entry 447.75 kB
  (raw smaller than before, but gzip +3 kB): the "entry must not grow" rule is about both.
  Measured, `npm run build`:

  | chunk | before | after |
  |---|---|---|
  | entry JS `index-*.js` | 449.16 kB / 138.43 gzip | 226.75 kB / 70.81 gzip |
  | entry CSS | 86.77 / 17.34 | 25.55 / 5.56 |
  | Floor JS `FloorRoot-*.js` | 174.76 / 55.75 | 226.60 / 72.45 (A2UI, state and api code the old entry carried; #255's follow-ups) |
  | Floor CSS | 83.57 / 13.84 | 87.70 / 14.84 (the detector's sheet; #255) |
  | `xterm` (332.63 kB), `addon-fit`, `eventScene` | built | gone (nothing mounts them) |

- **The `main.test.tsx` probe.** It imports the real entry with `fetch` stubbed to a promise that
  never settles and waits for `.fp-shell`: the shell must draw before any read lands.
- **Now that the chunk is the whole app,** `main.tsx` wraps it in `LoadBoundary` (a failed fetch
  says "PartyFact didn't load" with a Reload button; a failed dynamic import stays failed for the
  page's life, so retrying in place is pointless) and sets `data-theme` from `initialPageTheme()`
  before rendering (Home used to, from the entry; without it a dark owner saw a light page until
  the chunk mounted). The top bar's brand is the page's `h1`.

## What went, what stayed, where things moved
- **Deleted** (each with its tests): `App.tsx` (16 `App.*` tests), `AttentionQueue`, `SetupPanel`,
  `PreferencesPanel`, `RunsPanel`, `LiveEventStrip`, `ChatStarterChips`, `NoticeBanner`,
  `StatusPill`, `ThemeToggle`, `auth/SecureCodeSignIn`, `skills/SkillsView`,
  `eventAdapters/runsToEventModel`, every `home/` page module (Home, Launch, PageShell,
  SignInStep, handoff, motion, MotionSlot, …), Home's WebGL `EventDisplay` + `eventScene`, the
  `RunResults` card and its sheet, `api/installStatus`, the legacy state hooks nothing imported
  (`useAgentConversation`, `useAttention`, `useConnections`, `usePreferences`, `useRuns`,
  `useSkills`, `workerTruth`), the workstation-only motion recipes (`revealView`,
  `revealNotice`, `pulseStatus`, the nav pill) and hooks, 11 unused icons, `countUrgentAttention`,
  `isTrack`, `failOn5xx`, and the palette's "Open the workstation" command (it would have
  redirected to the Floor: a dead command).
- **Moved:** `formatRelativeTime` to `floor/runText.ts` (the transcript readers beside it went
  when #255 put the focused bay on the contract run stream); `formatRenewsUntil` to
  `floor/connectionsText.ts`; the legacy wire types (`AttentionItem`, `PreferenceItem`,
  `SetupStatusData`, …) into `api/types.ts`; `parseEvidence`/`judgeScore` to `runs/evidence.ts`;
  `theme.ts`/`tracks.ts` to `floor/`; `home/eventDisplay/` to `cell/eventDisplay/`;
  `fonts.test.ts` to `src/`.
- **Kept on purpose, unimported:** `hooks/useAttentionNotifications.ts` (spec §2.10 says keep it,
  fed by approvals; the Floor wires it since #260, `floor-followups-260.md`).
- **Find what is dead with a reach graph, not by eye.** A 40-line node script that follows
  static and dynamic imports from `main.tsx` + `terminal/TerminalHost.tsx` lists every
  production file nothing reaches; a second pass lists exports no other production file names.

## The hidden terminal
- `terminal/TerminalHost.tsx` is App's terminal wiring (`useSession` + `useTerminal` +
  `useLiveSync` around the untouched `TerminalView`, notices as a status line). Nothing imports
  it. `App.terminalAgents/Truth.test.tsx` became `terminal/TerminalHost.{agents,truth}.test.tsx`
  (the palette half of the #128 test went with the workstation's palette).
- **Its three CUJs are `xfail(run=False)`, not skipped.** `CODAF_REQUIRE_CHROME=1` turns any skip
  of a chrome test into a failure (conftest), but an xfail report carries `wasxfail`, which it
  lets through, and `run=False` never starts Chrome. One reason, `TERMINAL_HIDDEN`, lives in
  `test_e2e_floor_cuj.py`, which also holds the helpers they import (`CHROME_PATH`,
  `FRONTEND_DIST`, `_free_port`, `_assert_contained`). They are still collected, so an import
  that breaks fails the run.

## Pruning dead CSS
- **Static, by class token.** postcss + postcss-selector-parser (installed in `/tmp`, never in
  the repo) parse `styles.css`; every word-like token in the remaining non-test `.ts`/`.tsx`
  counts as a used class, plus every `prefix-${…}` template prefix. A selector dies when one of
  its classes is unused; a rule dies when all its selectors do. Classes inside `:not()` never
  count (an unused class there always matches). 226 rules, 3 selector-list trims, 3 keyframes:
  3014 → 1321 lines. Then the Floor's screenshots, the A2UI table and the palette were looked at.
- **Pitfall: comments inside rules.** A "drop the comment before a removed rule" pass also
  matched declaration comments inside `:root` (their next sibling is a declaration) and stripped
  the token docs. Only touch comments whose parent is the root or an at-rule. Section headers
  whose first rule died still need restoring by hand.
- **The guard:** `styles.test.ts` fails on any `.codaf-*` class in `styles.css` that no `.tsx`
  renders. It caught `.codaf-nav-btn` left inside the global `button:active:not(...)` rule.
- **The detector owns its sheet now.** `cell/eventDisplay/eventDisplay.styles.css` (190 lines:
  the `--pf-*` palette on `.pf-tokens`, the `.pf-det-*` marks), imported statically by
  `EventDisplaySvg`. S6 loaded `home.css` dynamically because 1.7k lines in every Floor test's
  document made role queries slow; at 190 lines the full vitest run went from 26 s to 16 s
  anyway. The `--pf-*` set stays scoped to `.pf-tokens` rather than moving to `:root`
  (spec §3.2): only the detector reads it, and `:root` already restates the values.

## The first-session CUJ (`test_floor_first_session_in_real_chrome`)
- **Runs once, shoots four times.** The flow runs at desktop light; each step's state is opened
  in fresh tabs at 2 viewports × 2 themes (only with `CODAF_CUJ_SCREENSHOT_DIR`). A fresh tab
  needs `localStorage['pf-first-run-started']` to keep the tutorial (an install with runs
  otherwise hides it).
- **`_live_floor(components=…, worker=True)`.** Slots are registered after it swaps in a fresh
  component registry (registering before is lost), and the real worker loop runs in the server's
  event loop (0.25 s tick).
- **Ask uses the real `dispatch_run`.** The `main_agent` slot is an `AgentBricksMainAgent` on a
  `FakeGateway` whose first step calls `dispatch_run` (repo lookup faked as found), so the
  proposal in Needs you comes from the chat, not a seed. This also covers the Agent Bricks main
  agent in the default `-m chrome` run.
- **One GitHub vault.** `_live_floor`'s `app_state` vault would be a second vault the publisher
  never sees; monkeypatching `runtime.GitHubTokenVault` to a mock transport makes the runtime's
  own vault the one the owner connects and the publisher pushes with.
- **The Omni link needs an https workspace on an allowed host.** The secure-code IdP is loopback
  http, so the CUJ patches `floorplan._workspace` (the https base and `?o=` id) and
  `floorplan._hostname` (the IdP's address reads as that host in `allowed_link_hosts`); with only
  the first, the view has the URL and the Floor (rightly) shows it as plain text.
- **Re-read without waiting 15 s:** dispatch `focus` on `window` (`_glance`), the same refetch a
  returning owner triggers in `useLiveRefresh`.
- **An approvable command can't carry markup.** `approvals.assess()` refuses anything not plain to
  read (a `<`, a `'`, a redirect), and with no approvable request the attempt surfaces as a
  question. The hostile text goes in the request's `reason` (the card's "Why:" line).
- **The paused attempt ends `cancelled`** once the resumed one takes over; the resumed one is a
  new run with its own bay number (02) and the paused one is listed under Stopped.
- **Expected console lines:** a wrong confirmation code logs Chrome's one 400 (assert it came from
  `/api/auth/secure-code/`, then clear it); the deliberate CSP probe logs one refusal line.
- **The CI step that ran `test_e2e_playwright_cuj.py` under `CODAF_MAIN_AGENT=agentbricks`** still
  exists in `ci.yml`, which an `fe-` branch may not edit. The file is now a forwarding shim that
  collects the first-session CUJ only under that env var; delete both together.

## Where S9 departs from spec §7.5
- **Secure-code states in real Chrome:** only the wrong confirmation code (tries left) survives,
  in the first session. Sign-out deleting the encrypted credential row, "not enabled", a start
  error and the 24 h "sign in again" are covered by the backend's secure-code tests and by
  `ConnectionsPopover`/`DeviceCodeCard`/`useConnectionFlows` vitest, not through Chrome.
- **The v1 loop's evidence pack and judge marks:** the first session collects a PR only (its
  `dispatch_run` factory has no track, so no pack is built). The Floor's pack and guardrail
  rendering is vitest (`ShippedRow`, `RunDetail`, `runs/evidence`); the pack's build and download
  routes are backend tests.

## Gaps left for follow-ups
- **The Marketplace target can't start a run from the Floor.** `databricks.yml`'s `marketplace`
  target runs `main_agent: orchestrator`, which has no `dispatch_run`: its only ways to a run were
  the workstation's Factories form (`open_factory_form`) and drafted tickets synced into the
  Attention Queue (`sync_factory_issues`, then ticket approval). Both screens are gone, and Needs
  you lists proposals only from `codaf.intake` (Agent Bricks `dispatch_run`). The `dev` target
  (`agentbricks`) works end to end. Needs a backend/config change: Marketplace on `agentbricks`,
  or `dispatch_run` on the orchestrator, or orchestrator tickets as `run_proposal` approvals.
- Desktop notifications: the Floor never wired `useAttentionNotifications` (spec §2.10: fed by
  approvals, toggle in the Agent sheet's Work section). Done in #260.
- ~~`open_factory_form` / `sync_factory_issues` are still in `shared/a2ui-catalog.json`.~~ Removed
  by #257's contract PR (the hand-off stopped emitting the sync button in its PR B).
- Text that still points at retired screens, all outside `frontend/`: `PRODUCT.md`'s workstation
  views; `codaf_wrapper.py`'s "Approve or reject each one in the Attention Queue";
  `plan_handoff.py`'s "Sync issues into Attention Queue" button; `skills/codaf/SKILL.md`'s
  Attention Queue and "Setup & Auth tab".
- The Launch page's "This install" rows (Sandboxes reachable, the injection judge's warehouse and
  thresholds) have no Floor equivalent: `ConnectionsView` has no field for them (contract).
- A resumed run shows as a new bay with the paused attempt under Stopped (backend views). #260
  asks for `RunView.parent_run_id`; the retry route's parent no longer sits under Working.
- The CI chrome job runs the first-session CUJ twice (the shim step): delete the step and the
  shim together.
