# Floorplan S6: the first-run tutorial level and the Guardrails sheet (#224)

Spec §2.2, §2.9, §4.2 #1/#19/#21 of `docs/superpowers/specs/2026-12-20-partyfact-floorplan-design.md`.
Builds on S0 (`floorplan-s0-201.md`), S3's cards (`floorplan-s3-211.md`), S4's cards
(`floorplan-s4-212.md`) and S2's panel (`floorplan-s2-agent-panel-210.md`).

## Where things are
- `frontend/src/floor/firstRunStep.ts` (pure): `firstRunStep(facts)` gives the stations, the
  current one, the run it follows, the pending proposal and step-in ask, and the Next line's rule
  10 words. `firstRunGate(memory, runs)` decides show / hide / wait.
- `frontend/src/floor/useFirstRun.ts`: localStorage memory (`pf-first-run-started`,
  `pf-first-run-done`), the conversation read, `send` (the hand-off), `skip`, `finish`,
  `stage` and `holdsPanel`.
- `frontend/src/floor/FirstRun.tsx` + `firstRun.styles.css`: the stage (track, Display headline,
  S3's two `DeviceCodeCard`s inline, `StartComposer`, the ghost detector, examples, skip) and the
  strip (track + one hint line). `StartComposer.tsx` is Launch's request beam.
- `frontend/src/floor/agentHandoff.ts`: the S6 ↔ S2 seam (below).
- `frontend/src/floor/GuardrailsSheet.tsx`, `guardrailsText.ts` (Home's copy, word for word),
  `guardrails.styles.css`; `#floor/guardrails[/<run_id>]` in `floorRoute.ts`, plus
  `guardrailsHashFor(runId)` for plain links.
- `frontend/src/api/fake/firstSession.fake.ts`: the `firstRun` scenario's first session.

## Every station from real state
| Station | Done when |
|---|---|
| Connect | the background sign-in is `on` and GitHub is `connected` (spec §2.9; not `ready_for_runs`, which also needs every required tool: a missing tool is said on the joined line instead) |
| Ask | an owner turn in `GET /api/conversation`, or any run exists |
| Approve | any run exists |
| Watch | a run's `stage` is working, publishing or shipped |
| Step in | shown only once a pending `command` or `question` names one of the runs (what a run stops and waits on; a judge flag is reviewed, never waited on, and could leave the station undecidable); done when none is pending |
| Collect | a run has a `pr` |

- **Step in needs one remembered fact.** After the decision nothing in the views says an approval
  ever arose, so `steppedIn` is set (during render) the first time one is seen. A reload after the
  decision drops the station from the track; that is honest, not lost state.
- **Ask counts any run too**: a run can only exist if someone asked, even from the old workstation.
- **A run that ended is never "starting" or "working".** The backend gives a stopped run the
  furthest `stage` it reached, so the stations alone would leave a failed or cancelled first run
  at Watch or Collect with "Your first run is working." The tutorial follows the first shipped
  run, else one still going, else the newest, and says `ended` ("Your first run stopped." with
  "See why, and try it again, in Needs you"; "was cancelled", ask for another). Found by review.
- **The gate.** Done → never. Runs not read yet → wait. Started in this browser → show (its own
  first run must not count as "the install already had runs"). Otherwise show only on an empty
  install (`runs` empty and `shipped_total` 0); an install with history writes done and never sees
  it. The first shipped run writes done at once, but the finale stays up until the owner closes it.

## The stage and the strip
- **Stage = no owner message yet.** The Floor is the tutorial: `FloorShell` hides S1's `Floor`
  (Working, Shipped, Stopped) while `firstRun.stage`; Needs you stays (it is hidden when empty).
  After the first send the Floor takes its normal shape under the strip.
- **The Next line on the stage.** Rules 4 and 5 (Connect GitHub / Sign in) would duplicate the inline
  cards, so `nextLine({ firstRun, firstRunInline })` names the step with no button; rules 1 to 3
  still win. With no Next-line action the composer's send is the screen's one Lava element, and
  only once there is text (`.fp-beam[data-primary]`).
- **The stage borrows the dock gutter** for the detector: `.fp-stage:has(> .fp-floor >
  .fp-first[data-mode=stage]) > .fp-floor { grid-column: 1 / -1 }`, and every other child of the
  column keeps `max-width: var(--floor-w)`, so the Next line never moves at the hand-off. The
  CUJ's `_FLOOR_VIOLATIONS_JS` still passes because `.fp-floor` itself is wider then.
- **The beam lands on the core.** The stage grid is `720 | 48 | 200 | 200`; the beam spans the first
  three columns with `margin-right: -28px` (half the 56 px send button) and the detector spans the
  last two, centred on the beam row with negative block margins so it reaches into the empty gutter
  above and below. `_VERTEX_ON_CORE_JS` checks centre to centre within 1.5 px at 1440.
- Below 1180 px the detector takes its own row height beside the beam (no gutter to reach into);
  on a phone it is a 104 px figure beside the headline and the beam is sticky at the bottom. Its
  ground runs to the screen edges as box-shadows, so the beam's box stays inside the column.

## The S2 seam (`agentHandoff.ts`)
- One module-level receiver. `AgentPanel` registers `useAgentReceiver(({ text, from }) => …)`:
  it opens to the dock, remembers `from` (the stage composer's rect) and sends through its own
  `useConversation().send`. FirstRun calls `handOffToAgent({ text, from })`. One send path, one
  conversation; the panel owns the reply, its errors and "Try again" from then on.
- **`held` on the panel.** S2 docks by default on wide screens and always shows a pill composer,
  which would sit on the stage's detector and be a second composer. FloorShell passes
  `held={firstRun.holdsPanel}`; the panel keeps all its state and its receiver but renders nothing.
  `holdsPanel` is also true while the gate still waits (runs not read) and this browser is not past
  the tutorial, so the dock never flashes in and out on a first visit; a failed runs read releases
  it, so the panel never stays hidden behind an error.
- **`covers` must include `!held`.** The receiver opens the panel while it is still held, so on a
  phone `covers` (the sheet makes the Floor inert) turned true while `panelRef` was null, and the
  layout effect never ran again when `held` dropped: the Floor stayed focusable behind the sheet.
  Folding `!held` into `covers` makes the change that matters fire the effect. Found by review;
  `FirstRun.test.tsx` stubs `matchMedia` for the phone.
- The stage's composer honours `AgentView.agent.not_ready_reason` like the panel's own: the send
  waits and the reason shows under the beam.
- **The FLIP** (§4.2 #1) is translation only, from `from` to `.fp-agent-foot`, 420 ms `expo.out`,
  in a layout effect keyed on `open` and `held` (the panel is held when the receiver dispatches
  `open`, so the effect fires when `held` drops). No scale: scaling the composer squashes its text.
  `scope.play` skips it under reduced motion.
- S2's `send` returns true even when the turn fails (it shows its own error turn), so "Couldn't send
  that." on the stage means only that no panel could take it, and the strip's Ask hint says only
  where the message is ("its reply is in the agent panel"), never that it was sent.
- **The conversation read never stalls the Floor.** It is bound only while the tutorial shows, and
  its `poll` is its `load` (which commits a failure instead of throwing): the session's pinned-tab
  poll is a `Promise.all`, so a rethrowing `/api/conversation` would stop every slice and flip the
  Next line to "Can't reach PartyFact." for the whole tutorial (found by review).
- **The owner's turn shows in `GET /api/conversation` only once its reply surface is stored**
  (`codaf.a2ui_surfaces`), a moment after the 202. One re-read right after the send raced it on
  the live backend after #221 (the CUJ caught it), so after the hand-off the hook re-reads every
  2 s until the Ask station fills, for 20 s at most; the 15 s poll covers anything later.

## Pitfalls
- **An example's selection must land in the same commit.** Selecting `org/repo` in a
  `requestAnimationFrame` lost the first typed character on a phone in real Chrome; a
  `useLayoutEffect` keyed on the pick runs before the next key event.
- **The detector at 96 px** (the sheet) draws hairlines too thin to see: its rings take
  `vector-effect: non-scaling-stroke` and the module bands are hidden. At 400 px its quadrant names
  and ring numbers need a larger drawn size (19 / 18 user units).
- **The detector's CSS lives in `home.css`; never import it statically into the Floor.** vitest's
  `css.include` lists `home.css`, so a static import injects its 1.7k lines into every Floor test's
  document, and every Testing Library role query then runs jsdom's cascade over them: S1's Floor
  tests went from 0.7 s to 4 s each and timed out under the full suite. `useDetectorStyles()`
  (`floor/detectorStyles.ts`) imports it dynamically, only where a detector is drawn; in the app
  it is already in the entry bundle while Home exists (no extra request), and S9 moves it with the
  detector. Wrap the figure in `.pf-tokens` for the `--pf-*` colours until S9 moves them to `:root`.
- **floor.css's reduced-motion rule only zeroes transitions.** A keyframe animation (the joined dots)
  needs its own `animation: none`.
- **Focus moves to the composer when Connect fills only from the stage or the body**, never out of
  an open dialog (the Connections popover is `aria-modal`).
- Closing a run's Guardrails sheet goes back to that run (`focusedRunId: guardrailsRunId`).
- **Every animation from a state change, not a mount.** The joined dots draw in only when Connect
  turns done while the page is open (`data-fresh`); a reload that is already connected draws them still.
- **S2's CUJ ran on an empty install**, which now opens on the tutorial with the panel held: it opens
  its pages with `_PAST_FIRST_RUN` (an `_open_page(..., init=…)` script setting the done flag).
  `ConnectionsPopover.test.tsx` sets the same flag for its Next-line Connect test.

- **A CUJ must not depend on the host's tools.** `ConnectionsView.missing_tools` comes from
  `shutil.which` over the tool manifest (`databricks` is required). The Arca has the CLI; GitHub's
  runner does not, so CI's view said "This install is missing databricks" and the CUJ's wait for
  "Runs can start." timed out (it passed locally). The CUJ pins
  `codaf.api.floorplan.inspect_installed_tools` with `monkeypatch`, the server runs in-process,
  and `FirstRun.test.tsx` covers the missing-tool line. Reproduce CI with the full chrome suite at
  `-n 4` and `/usr/local/bin` dropped from `PATH`.

## Guardrails sheet
- Copy is Home's, word for word (`guardrailsText.ts`); S9 deletes `HomeSections.tsx`.
- Opened for a run (`#floor/guardrails/<run_id>`), layers 2 and 3 say what that run's hooks and
  judge did ("This run: 1 command blocked."). Links: S1's focused-bay guardrail line ("What these
  catch"), S4's flagged-content card ("What the guardrails catch"), the stage's "What the rings
  are", and ⌘K "Guardrails". `guardrailsHashFor` keeps the filter, grouping and fake in the link.

## Fake
- `firstRun` sets `world.firstSession`: every run queued there follows `firstSessionScript`
  (dispatched, running, a blocked `rm -rf ./build` with its real sha256, held until decided, then
  re-timed from the decision, publishing, PR #1). Denied, it stops. S2's fake already proposes a
  run for `validate org/repo: what`. `#floor?fake=firstRun` therefore walks the whole tutorial
  (about 45 s of real time; the Floor's runs poll is 15 s).

## Tests
- vitest: `firstRunStep.test.ts` (6), `FirstRun.test.tsx` (5), `GuardrailsSheet.test.tsx` (2),
  `agentHandoff.test.tsx` (1), one FloorShell test (the sheet from a run), cases added to
  `nextLine.test.ts`, `useFloorRoute.test.ts`, `ApprovalCard.test.tsx`.
- CUJ: `test_floor_first_run_in_real_chrome` (live backend, real secure-code IdP and mock GitHub
  vault, the orchestrator's model call mocked as in S2's CUJ).
