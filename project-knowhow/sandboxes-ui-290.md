# The Sandboxes section, the queue caption and the kept link (#290, frontend)

The frontend half of #290. The backend is in `reusable-sandboxes-290.md`. **Since #318 the two
radios are one switch, Prefer same Sandbox when available, and no run waits for a busy one:**
see `prefer-same-sandbox-ui-318.md`. The picker, Stop, Delete, refusals and kept link below hold.

**Code:**
- `floor/SandboxSettings.tsx`, with its styles in `sandboxes.styles.css`;
- the write module `api/sandboxes.ts`, used by `agentActions.ts` (`set_sandbox_mode`, `use_sandbox`, `create_sandbox`, `stop_sandbox`, `delete_sandbox`);
- `runsModel.trackOf` for the caption and `RunLinks.SandboxLink` for the link;
- the fake `api/fake/sandboxes.fake.ts`, with the `reuseSandbox` scenario.

## What the owner sees
- **The Agent sheet, Sandboxes** (after Work). Two radios: "New Sandbox for each run (default)"
  and "Reuse a Sandbox".
  - Picking Reuse only opens the picker. **Nothing is written until a Sandbox is picked.** Going
    back to the first radio writes `new_each_run` ("stop using it").
- **The picker.** It shows the copy, then one row per Sandbox in `AgentView.sandboxes` (only the
  ones PartyFact recorded):
  - a radio to use it (`can_select`), its name, and its state in words (`boxWords`): "In use by
    run …", "Stopped · the next run starts it again", "Being created…", "Failed: …";
  - Stop, only when `can_stop`;
  - a small **Delete Sandbox**, only when `can_delete`. It opens the Archive-style confirm (what
    goes and what stays), then the `HoldButton` (hold, or two clicks), plus Keep it.
  - Below the rows, Create a reusable Sandbox, with `create_blocked_reason` beside it.
- **Refusals.** A 404 or 409 keeps the backend's own `detail` (`fromSandboxReply`): "Run … is
  using it. Wait for the run to end, or cancel it", sign in first, the cap. It shows on the row it
  is about. A bare "Request failed (HTTP n)" becomes a plain fallback.
- **The bay caption.** A queued run with `waiting_for_sandbox` says "Waiting for Sandbox
  <name>", plus " · 2nd try" and so on. It comes after the GitHub and sign-in holds, which ask
  the owner to act; this one only waits.
- **The kept link.** A `reusable` Sandbox in state `ended` is kept, not ended. It links when its
  URL is real and allowed (today `url` is always null); otherwise it reads "Sandbox kept", or in
  the focused bay "Sandbox <name> · kept for later runs". A run's own Sandbox that ended is still
  plain "Sandbox ended".

## Keyboard and screen readers (un-anchored review)
- **The Delete opener stays mounted**, with `aria-expanded` and `aria-controls`, as on the
  Archive page, so pressing it keeps focus. The confirm is a `role="group"`: Escape there calls
  `stopPropagation`, steps back and refocuses the opener (the sheet closes on Escape at the
  document). Keep it does the same.
- **Rows are named apart:** "Stop <name>" and "Delete Sandbox <name>". Each radio is described
  by its row's state words, then the copy.
- **Busy keys.** Every setting write (`use_sandbox`, `set_sandbox_mode`) shares the one
  `sandbox:mode` key, so two can never race. Stop and Delete have their own keys per row.
- **Busy radios are `aria-disabled`, not `disabled`, with an early return.** Arrow keys change
  a native radio, and a disabled one drops focus.
- **A stale confirm is cleared** when the box's `can_delete` turns false, so it never reopens on
  its own.

## Pitfalls
- **The workstation's global `input` rule.** `input { min-width: 190px; flex: 1 1 200px;
  padding; border }` (in `styles.css`) stretches a bare radio, so the labels and state columns
  collapse (seen in the first screenshots). Reset radios at (0,2,0) under `.fp-sheet-sections`,
  as the sheet's other inputs are.
- **The style audit.** `styles.test.ts` fails on an `fp-*` class that no stylesheet styles, so
  don't add marker classes.
- **`TrackInput` and `StationTrack`'s `TrackRun` are `Pick`s.** The field is added as
  `Partial<Pick<RunView, "waiting_for_sandbox">>`: the Cell's own model leaves it out, and the
  bay passes the whole `RunView` through.
- **The fake.** A new box is `creating` for 3 s of the fake clock (`statusOf`). Runs name their
  box in `FakeRun.box`, which `views.fake` turns into the kept link and `waiting_for_sandbox`.
- **The first-session CUJ (step 9).** The rig's prepare is now an object with `harden`, so the
  real worker creates a reusable Sandbox on the fake client. The step then:
  - reuses it and screenshots the matrix (`318-sandboxes-*` since #318);
  - stops it, and deletes it behind the hold;
  - leaves the CUJ's closing check (every fake client empty) passing.
