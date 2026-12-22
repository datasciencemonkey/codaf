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
  open chats included. One slot per place is drawn beside the count (ink when a run holds it, an
  outline when free; up to 8 slots, past that the count alone). The row's radio is described by
  the state words, the count and the line.
  - **Null draws nothing.** The #290 backend leaves both null, so its rows still say "In use by run
    …". Once both are set, the count replaces "In use by run …" (`boxWords`).
  - No count for a Sandbox no run can be in: being created, failed, retired, or stopped or gone
    with none in it.
- **Delete warns about open chats** from `active_runs`, the only field there is (no
  per-Sandbox chat count): "1 run is in it now. Deleting it closes that run's chat." or "N runs
  are in it now. Deleting it closes their chats." It sits in the confirm, in `--warn`, bold, and
  the hold button is described by it too.
- **No busy-Sandbox hold of its own.** The Floor's queued caption is `held_reason.caption`, the
  backend's words (#302). The frontend never had a caption for a busy reusable Sandbox, so there is
  nothing to remove in production: once #315 drops the one-at-a-time hold, the backend never sends
  `reusable_sandbox`. A hold the backend does send is still shown, because hiding it would hide
  why a run waits. Only the fake's hold and its `runsModel` test went.

## The fake (it runs ahead of the backend)
- `FakeSandboxes.capacity` (4 in `reuseSandbox`) turns on `active_runs` and `capacity`. Unset, both
  are null, as on today's backend.
- A box's active runs are the runs working in it (`dispatched`, `running`, `publishing`) plus
  `FakeRun.chat_open`, a shipped run whose chat is open. `RunView.chat` stays null here: the
  chat fields are #316's.
- **An open chat does not block Delete**, which closes it (`chat_open` goes false). It does
  block Stop, because Stop ends the chat and has no warning of its own (see Backend asks below).
- No `reusable_sandbox` hold, and `waiting_for_sandbox` is always null.
- `reuseSandbox`: two runs work in `pf-box-1a2b3c4d5e` (2 of 4), one shipped run's chat is open in
  `pf-box-5e4d3c2b1a` (1 of 4, its Delete warns), and `pf-box-9f8e7d6c5b` is stopped. That is the
  backend's 3-Sandbox cap, so Create says why it can't.

## The CUJ
The first-session CUJ's step 9 (`_check_sandboxes_290`) checks the switch off, its line, turning
it on (nothing written), Create, pick ("New runs join Sandbox … when there's room."), the matrix
(`318-sandboxes-*`), Stop, Delete behind the hold, and the switch back off. The live backend
reports no counts yet, so the CUJ does not check them: the count is covered by vitest on the fake.

## Merge order
The switch's line and the pick's "New runs join Sandbox … when there's room." describe #315's
behaviour. On a backend without #315 runs in the picked Sandbox still go one at a time (its
`reusable_sandbox` hold shows on the Floor in its own words), so this lands with or after #315.

## Backend asks
- Does a Stop of a shared Sandbox with open chats close them? If the backend lets it (`can_stop`
  true), the UI should warn on Stop as it does on Delete. The fake keeps Stop away meanwhile.
- `active_runs` mixes working runs and open chats. If Delete is ever allowed while a run is still
  on its first task, a separate open-chat count would let the warning say exactly what closes.
