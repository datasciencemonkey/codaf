# Floorplan S7: the motion pass (#228)

Spec §4.1–4.2. Builds on S0–S6 (`floorplan-s{0-201,1-209,2-agent-panel-210,3-211,4-212}.md`).

## Where things are
- `frontend/src/motion/curves.ts`: `BEAT_MS`, `DUR` (`--dur-1…4` in seconds), `cubicBezier`, `EASE_OUT`,
  `EASE_SNAP`. Home (`home/motion.ts`) and the agent panel import from here.
  - **Why it is its own file.** Home is in the entry chunk. When it imported the curve from
    `floorMotion.ts`, Rollup pulled the whole motion pass into the entry (455.9 kB instead of
    448.9 kB). Check with `grep -c fp-flip-ghost dist/assets/index-*.js`; it should print 0.
- `frontend/src/motion/floorMotion.ts`: the planner and player.
  - `readFloor(root, gsap|null)` takes the snapshot.
  - `planMotion(before, after, launched)` is pure.
  - `playPlan(gsap, plan, read)` plays one GSAP timeline per commit.
  - `markCues` sets the cues that are colour or outline. They stay under reduced motion.
- `frontend/src/floor/FloorMotion.tsx`: a class component that renders `null`, mounted inside
  `Floor` with the live-region `<p>` as its anchor (`.fp-floor` is the root it reads).
  - It uses `getSnapshotBeforeUpdate` for the FLIP "first" and `componentDidUpdate` for the
    "last".
  - It updates in every commit the Floor's data takes part in: runs, approvals, receipts,
    notices. Needs you is in the same column, so a single instance sees the cards too.
  - A commit that changes the owner's own view (focus, filter, grouping) plays nothing.
- `frontend/src/floor/motion.styles.css`: the ghost frame, the ship sweep, the ping ring at
  rest, and the `data-turn` / `data-spawned` / `data-just-stopped` cues.

## The `[data-flip]` contract
- Every block the pass reads carries `data-flip="<key>"` plus `data-flip-kind`. The kinds are
  `bay`, `shipped`, `stopped`, `card`, `stop-card`, `receipt`, `section` and `block`.
- Runs also carry `data-state`, and a bay carries `data-needs` (`needs_you.reason`).
- **A card and the receipt that replaces it share a key** (`card:<approval key>`). That is how
  the planner tells a collapse from a card that left.
- `data-launched` on a receipt is the run ids the write's reply named:
  - a proposal's `tickets[].run_id`;
  - a retry's `run_id`.

  These come from `Decision.launched` → `Receipt.launched`. The new bay with that id arrives
  from the card's rect, which is remembered for 10 s, so it does not matter which commit the
  bay lands in.
- `data-tick="section:<id>" | "chip:<repo>"` marks a count. The planner ticks it when the number
  changes.

## Decisions worth knowing
- **Per-element ownership, not a revert of the whole region.**
  - Reverting the last commit's timeline at each new commit cut an approve's collapse short,
    because `refreshAll` lands 50–300 ms after the receipt.
  - Each commit gets its own timeline instead. A newer commit takes over only the elements it
    moves (`owners` map, `killTweensOf`).
  - A timeline's settle clears only the elements it still owns.
- **Measure layout with in-flight transforms lifted.**
  - Both reads set `style.transform = "none"` on every owned element, measure, and put it back
    before anything paints.
  - Each block's own GSAP `x/y` is recorded as `offset`. A receipt mid-snap is scaled, so
    without lifting, the next commit read it as a 9 px move, took it over and froze it at 0.975.
- **One timing per commit.**
  - A commit that moved anything re-flies every block still in flight, from `layout share +
    offset`.
  - Re-flying only the blocks that moved left siblings on two schedules, and rows overlapped for
    a moment.
  - A commit that moved nothing leaves every flight alone.
- **The snap and the collapse play together, not one then the other.**
  - The receipt replaces the card in the same commit. A one-beat hold before the collapse (the
    spec's "140 ms, then 280 ms") therefore showed an empty card-sized box, not a snap (motion
    review).
  - So the receipt snaps while the card's corners close on it and the rows below slide up.
- **A new block opens in step with the room it takes.** A spawned bay and a new card are both
  revealed with `clip-path: inset(0 0 100% 0) → 0`, at the same start, length and curve as the
  rows sliding down. Fading the bay in drew it over the row it displaced.
- **The ghost** is the card's two ink registration corners: top-left and bottom-right, 10 px,
  like the card's crop marks.
  - It is a fixed SVG `<path>`. GSAP tweens a plain `{x, y, w, h}` object and rewrites `d` in
    `onUpdate`, so the stroke stays 1 px at any size.
  - A full 1 px box at ink 0.6 read as a torn card while it crossed other cards (motion review).
  - Every ghost runs on the commit's `pace`, from 0, like the slides. A collapse ghost on 4 beats
    beside 6-beat slides drifted about 48 px apart.
  - The SVG is only as big as the area it crosses. A full-viewport one cost headless Chrome
    about 150 ms of raster per frame.
  - It is positioned through CSSOM (`svg.style`), not a `style` attribute.
- **GSAP on SVG** leaves `transform-origin: 0px 0px` and `data-svg-origin` behind after
  `clearProps: "transform"`. Settle removes both, or the ping ring keeps an inline style at rest.
- **What stays CSS:**
  - S1's segment draw, tick, quiet mark and link reveal;
  - S3's hairline;
  - S4's hold ring.

  The CSS one-shots S7 replaced are gone:
  - S4's `::after` ping, now one SVG ring in `MarkShape("waiting")`;
  - S4's receipt snap and settle, now GSAP;
  - S1's on-mount stop-edge fade, which played on every page load. Now it plays only on
    `data-just-stopped`.
- **Honest triggers:**
  - A link reveal fires on the run's own URL turning non-null, not on `allowed_link_hosts`
    arriving after the bay.
  - A card's Lava turn colour ends on its own 2 s timer. Before, it waited for the next refresh,
    up to 15 s.
  - The live region says every change it animates: added, shipped, stopped, cancelled, waiting
    for you, Sandbox ready, Omni live (`runsModel.announcement`).
- **The stopped run's card** carries the 2 px Stop edge (`inset` box-shadow, because the card's
  `::before`/`::after` are its crop marks).
- **Lava.** For 2 s while a run turns to the owner, its bay is outlined Lava and its mark is
  Lava. The ship's sweep is Lava for 700 ms, per the issue. Neither is a resting state.

## Found in review (#228)
- **A transformed ancestor becomes a `position: fixed` child's containing block.**
  - On a phone the focused run is a fixed full-screen sheet inside its section. A section
    sliding under it shrank the sheet to 0 px for the length of the slide.
  - So nothing is measured or moved while `[data-focused]` computes to `position: fixed`. The
    sheet covers the Floor anyway.
  - Any future fixed child inside a `[data-flip]` block needs the same care.
- **Ghosts mount in `.fp-stage`, not `body`.** They pass under the agent panel (z-index 15,
  outside the stage) and dim with a covered Floor. The stage's `opacity: 0.4` is not a containing
  block, so they stay viewport-fixed.
- **A takeover kills only what it re-tweens** (`killTweensOf(el, "x,y")`).
  - The older timeline lands its other tweens: a snap, a reveal, a fade.
  - A flight's `data-flying` mark moves to the new timeline.
  - An element nobody owns any more is cleared by whichever timeline lands last. Otherwise a mark
    or a `scale(1)` could stay on a row for good.
- **"Added" means first seen this session.** The view holds only the newest 20 Shipped runs. When
  a PR closes unmerged, an older Shipped run returns to the page, and the announcer must not call
  it new. It keeps every run it has seen this session.
- **Timers vs `Date.now()`.** A `setTimeout` can fire about 1 ms before `Date.now()` reaches its
  target, so a re-render keyed on "now ≥ target" can miss. Set the clock to `max(now, target)`.

## Verifying motion
- **Evidence is real time.** Use CDP `Page.startScreencast` (JPEG, `everyNthFrame: 1`); each
  frame carries its timestamp. At 1440×900 headless Chrome delivers nearly every 16 ms frame.
  Several other routes gave false pictures:
  - Slowed GSAP plus screenshots froze the clock. A screenshot blocks the main thread for more
    than 500 ms, and GSAP's `lagSmoothing(500, 33)` then advances only 33 ms.
  - Pausing `globalTimeline` and stepping it defers first renders, because lazy renders don't
    flush on a paused root. The next commit then read offsets of 0 and mis-planned, which showed
    as a fake overlap.
  - Playwright's own video needs `playwright install ffmpeg`, a download.
- **In-page samples are the ground truth.** Record values every `requestAnimationFrame` from
  `page.evaluate` without awaiting, for example the gap between Working's last bay and
  Shipped's top. Never return a GSAP object from `evaluate`: `timeScale(1)` returns the
  timeline, and Playwright hangs serialising it.
- **The at-rest proof** (`_at_rest` in `tests/test_e2e_floor_cuj.py`):
  1. Wait 2.5 s for GSAP's ticker to auto-sleep (120 idle frames).
  2. Check there is no `.fp-flip-ghost`, no inline style on `[data-flip]`, `[data-tick]`, the
     sweep or the ping, and that `document.getAnimations()` is empty.
  3. Count `requestAnimationFrame` calls from an init-script wrapper; there must be none in 1 s.
- **Init scripts run before `document.documentElement` exists.** Observe `document` itself in a
  `MutationObserver`.
- **A capture harness that can steer the fake world:**
  - Put `frontend/.factory/motion.html` + `harness.tsx` (git-ignored) on the fake dev server.
  - The harness mounts `FloorShell` on `createFakeApi` and exposes `window.__fake` and
    `window.__motion`.
  - Mutate `__fake.world` to change state, then `window.dispatchEvent(new Event("focus"))` to
    make the Floor refetch at once.
- **Reduced motion, measured:**
  - None of the Floor's state changes starts a CSS animation or transition.
  - At page load, the workstation's `body` transitions fire (old UI, outside `.fp-shell`), and so
    does S3's hairline. Its duration is 0 s with only a delay, so it jumps rather than moves.

## Tests
- vitest (+14 net: 15 written, one moved):
  - `motion/floorMotion.test.ts` (10, including the curve test moved from `home/motion.test.tsx`);
  - `floor/FloorMotion.test.tsx` (3: a collapse then a spawn across two commits that settles;
    nothing moves behind a phone's fixed focused sheet; reduced motion);
  - `floor/useFloorRuns.test.tsx` (1: "added" only on first sight this session);
  - `RunLinks.test.tsx` (+1, the link arrives on the run's URL).

  These were updated: `approvalDecisions.test.ts` (`launched`) and `runsModel.test.ts`
  (announcements).
- **CUJ.** `test_floor_needs_you_decisions_in_real_chrome` adds about 4 s.
  - The approve draws a ghost frame, and the launched bay's `data-run-id` equals the receipt's
    `data-launched`.
  - The page is at rest after the approve and again after the hold.
  - `page.emulate_media(reduced_motion="reduce")`, then the answer and the deny reach their
    receipts with nothing animating and no new ghost.
