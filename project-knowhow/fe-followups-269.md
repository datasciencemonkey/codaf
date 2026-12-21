# Frontend follow-ups from the CUJ tour (#269)

Builds on `builtin-skills-pack-280.md` (the pack switch), `backend-followups-278.md` (the install
readout, the runway hold), `genie-routing-272.md` (the Genie line, Start) and
`floor-followups-260.md` (the GitHub hold).

## Honest empty states (item 1)
- `Floor` takes `runsFailed` (`runs.error !== null`, one prop from `FloorShell`). An empty Working
  or Shipped list then says "Couldn't read the runs."; Working adds Try again
  (`session.refreshAll()`). A list that has runs still draws them: a failed poll keeps the last good
  view (`useView`).
- `Section` takes `count: number | null`: null draws "–", never 0. The Floor passes null only while
  the runs were never read (`runsFailed && view === null`).

## Words that agree with the controls (items 3, 10)
- Connections: "Signed in as X" only while `background.state` is `on`. Off: "Not signed in yet.
  You'll sign in as X." Ended: "Not signed in. …". Unavailable: "You use this workspace as X."
  The SSO identity is not the background sign-in.
- Proposal cards: "Start this run?" and "Start run" / "Start N runs" (busy "Starting…"), as the
  agent asks ("Ready to start…?"). The receipt stays "Approved": it is the backend's word
  (`floorplan.py` `_decision(approved="Approved")`), and a reload must read the same. The
  tutorial's station is still named Approve; its line says "Start the run the agent drafted."

## Retired A2UI actions (item 7)
- `A2UISurface` still sends only allowlisted actions (invariant 8). A non-allowlisted
  `invoke_codaf_action` or Form `action` now calls `onUnavailable(action)` instead of doing
  nothing; `TurnList` passes it up and `AgentPanel` says "That action isn't available here."
  Cards stored before #274 carry `open_factory_form` and `sync_factory_issues`.

## The Agent sheet (items 8, 9, 15)
- One `role="switch"` "Built-in skills" at the top of Built in (`SkillList` `BuiltinSwitch`),
  written by `agentAct({type: "set_builtin_skills", enabled})` →
  `skillsClient.setBuiltinSkills` → `PUT /api/agent/builtin-skills`, then the view is read again.
  - On from `state === "on"`. It turns off only while `can_turn_off === true` (null holds it), and
    back on whenever `state === "off"`. `can_turn_on` is never read: it is the old share's flag,
    always false.
  - The rows' In use / Off are the view's `SkillView.status`, which follows the pack server-side.
  - The off copy is the owner's: "Off: new runs and the agent in chat won't use built-in skills."
- Gone: `BuiltinBox`, `turn_on_builtin`, `turnOnFailed` (and `useAgentView`'s 2 s turning-on
  poll with its tests), the "Built-in skills are on…" line, `.fp-builtin*` CSS.
- Advanced (`AgentAdvanced.tsx`), the sheet's last section:
  - The install readout from `AgentView.install`, worded by `sandboxesLine` / `judgeLine`
    (`agentSheetText.ts`). `sandboxes: null` is "Unknown: PartyFact couldn't check", never
    "unreachable"; `TimeoutError` reads "timed out". The bands come from the view, not constants.
  - "Share built-in skills to Unity Catalog (for other tools)": `share_builtin` →
    `POST /api/skills/publish-vendored`. Blocked signed out (Sign in) or with no catalog (Choose
    where, which opens Where skills are stored). It changes nothing the agent or runs use.
  - With the sheet reading `install`, nothing in the frontend needs `/api/setup/status`: a
    `contract-` PR can drop it and `setupStatus()` (`backend-followups-278.md`).

## Chat turn content (items 11, 12)
- The backend puts `GENIE_PREAMBLE` in the turn's progress cards and its final card, but the Genie
  One card that stands in between (a `render_surface` card, `push_live`) does not carry it. A
  `TurnView.surface` is only the newest envelope, so the line used to vanish there. `AgentTurn`
  remembers (a ref) that the turn said it and draws it above any later card that doesn't; the
  final card says it itself, so it shows once. The constant is duplicated from
  `agentbricks/prompt.py`: change both together.
- A run chip whose run is `queued` with Needs you `sign_in` adds "Sign in to start".
- A queued bay with Needs you `sign_in` (signed out, #272, or the runway hold, #278) captions
  "Sign in again so this run can finish" (`runsModel.trackOf`; a later try adds " · 2nd try").
  The bay can't tell the two apart without the Databricks state, and `StationTrack`/`RunBay`
  (#293) don't pass it, so both read the owner's #278 words.

## The fake (items 4, 5)
- `errors` borrows two of `needsApproval`'s cards, so it carries their factories too: a card never
  shows `unknown/repo` (a test checks every scenario's approvals).
- A queued seeded run has no events: no Sandbox has started (a retry's `run_retried` is allowed).
- `queueRun` gives a new run `seq` one past the install's highest, as live numbers runs by launch
  order: a first run is bay 01, not its issue number. `parent_run_id` is set for retries and
  resumes.
- The worker holds a queued run while GitHub is disconnected (#260 already did) and now while
  `signInHolds` (signed out, or less than the 240-minute wall clock left), with Needs you
  `sign_in`, as Gate #6 does.
- `agent.fake.ts` models the pack as `builtinOn` (on in every seed), answers the PUT (a strict
  boolean, else 422) and records a share (`builtinShared`) without changing the state.
- `conversation.fake.ts` routes "how many…/who…" to a Genie reply: progress card with the line,
  Genie's card, then the final card leading with it.
