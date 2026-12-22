# Prefer same Sandbox when available: the switch (#318, frontend)

The frontend half of the shared Sandbox in
`docs/superpowers/specs/2026-12-22-open-chat-shared-sandbox-design.md`. The contract is in
`open-chat-contract-312.md`; the backend is #315. This replaces the two radios of
`sandboxes-ui-290.md`. Its picker, Stop, Delete, refusals and kept link are unchanged.

**Code:** `floor/SandboxSettings.tsx` (`PREFER_LABEL`, `PREFER_COPY`, `boxWords`, `boxLoad`,
`closesChats`), with its styles in `sandboxes.styles.css`. The fake is `api/fake/sandboxes.fake.ts`
plus the `reuseSandbox` scenario.

## What the owner sees
- **One switch**, "Prefer same Sandbox when available", with the design's one line under it:
  "New runs join this Sandbox when there's room, each in its own folder. Otherwise they get their
  own."
  - It is the stored `SandboxSettingsView.mode`: on is `reuse` with `sandbox_name`, off is
    `new_each_run` (#312). There is no second boolean.
  - Turning it on only opens the picker. **Nothing is written until a Sandbox is picked**, as the
    old Reuse radio did. Until then the switch reads on (`aria-checked`), the picker says "Pick
    one: new runs join it from then on.", and that line describes the switch too. Turning it off
    writes `new_each_run`.
  - **Once `mode` is `reuse`, the local "on" is cleared** (review finding): the switch then
    follows the saved setting only. Without that, deleting the picked Sandbox (the backend sets
    `new_each_run`) left the switch reading on.
  - It is a `button role="switch"` with the sheet's `.fp-switch` drawing, like Pause new runs.
    While a setting write is in flight it is `aria-disabled` with an early return, not
    `disabled`, so focus stays on it (the #290 rule for the radios).
- **Runs out of room.** `ReusableSandboxView.active_runs` and `capacity` read "2 of 4 in use",
  open chats included. One slot per place is drawn beside the count, an SVG `rect` per place
  filled when a run holds it (up to 8 slots, past that the count alone). The row's radio is
  described by the state words, the count and the line.
  - **Null draws nothing.** A backend before #315 leaves both null, so its rows still say "In use
    by run …". Once both are set (#315 always sets them), the count replaces it (`boxWords`).
  - No count for a Sandbox no run can be in: being created, failed, retired, or stopped or gone
    with none in it.
- **Delete warns about open chats** from `active_runs`, the only field there is (no
  per-Sandbox chat count): "1 run is in it now. Deleting it closes that run's chat." or "N runs
  are in it now. Deleting it closes their chats." It sits in the confirm, in `--warn`, bold, and
  the hold button is described by it too.
- **Stop warns too** (#315 lets a Stop close open chats). It reuses Delete's confirm: the opener
  with `aria-expanded`, a `role="group"` (Escape steps back to the opener), the copy and the warning
  describing the `HoldButton` ("Hold to stop"), and Keep it. It asks only when chats may be open:
  `active_runs` above 0 ("Stopping closes 2 open chats."; Stop is offered only while no run works
  in it, so then the count is open chats alone) or null ("Stopping closes any open chats in this
  Sandbox."). With 0 it stops at once, as before. One confirm is open at a time (`confirming`).
- **No busy-Sandbox hold of its own.** The Floor's queued caption is `held_reason.caption`, the
  backend's words (#302). The frontend never had a caption for a busy reusable Sandbox, so there is
  nothing to remove in production: since #315 the backend never sends `reusable_sandbox`. A hold the backend does send is still shown, because hiding it would hide
  why a run waits. Only the fake's hold and its `runsModel` test went.

## Why the jsdom tests slowed down past a stylesheet's size (fixed on main by #316)
Adding this PR's first CSS made `Floor.test.tsx` + `Archive.test.tsx` take 26 s of test time
instead of 7 s, and pushed about 11 tests over the 5 s timeout.
- **The cause: nwsapi's selector cache is an LRU of 1000** (`CACHE_LIMIT` in `nwsapi` 2.2.28,
  used by jsdom 26.1). jsdom's `getComputedStyle` matches the element against every top-level
  rule's `selectorText` (`style-rules.js`: `forEachMatchingSheetRuleOfElement`), and Testing
  Library calls it for each element a role query checks. Past 1000 distinct selectors the
  in-order walk evicts the key it needs next, so every match recompiles. Six dummy rules on a
  main at 970 selectors (851 in the Floor's sheets, 119 in jsdom's default sheet) did it.
- **#316 fixed it for good:** `vite.config.ts` `css.include` now takes only the `?raw` reads, so a
  sheet a component imports is blank in jsdom. A Floor stylesheet no longer costs the jsdom tests
  anything. (Before that landed, this PR had also cut its own rules to one net selector: SVG
  slots, the count inside `.fp-box-state`, the warning as `.fp-box-copy fp-box-warn`.)

## The fake (as #315 answers)
- `active_runs` is always filled: the runs working in a box (`dispatched`, `running`,
  `publishing`) plus the open chats (`chatLive`, #316's `world.chats`); `capacity` is 4.
- **An open chat refuses neither Stop nor Delete**, as #315: both close it first, with the reason
  on the run ("The shared Sandbox was stopped." / "… deleted."). Only a working run refuses them.
- No `reusable_sandbox` hold, and `waiting_for_sandbox` is always null.
- `reuseSandbox`: two runs work in `pf-box-1a2b3c4d5e` (2 of 4), one shipped run's chat is open in
  `pf-box-5e4d3c2b1a` (1 of 4, its Delete warns; its row is a chat-open row), and
  `pf-box-9f8e7d6c5b` is stopped. That is the backend's 3-Sandbox cap, so Create says why it can't.

## The CUJ
The first-session CUJ's step 9 (`_check_sandboxes_290`) checks the switch off, its line, turning
it on (nothing written), Create, pick ("New runs join Sandbox … when there's room."), the matrix
(`318-sandboxes-*`), Stop, Delete behind the hold, and the switch back off. The live backend
fills `active_runs` and `capacity` since #315, so the step checks "0 of 4 in use" on the new Sandbox.

## Follow-up
- `active_runs` mixes working runs and open chats. Delete is refused while a run works
  (`can_delete`), so the warning's "closes … chats" is exact today; a separate open-chat count
  would keep it exact if that changes.
