# Floorplan follow-ups (#236): honest with #230, #235, #241 and #243, plus two flakes

Seventeen small fe- items that make the Floor use backend fields that are now live. Builds on
`floorplan-asks-220.md` (the backend half), `skills-asks-233.md` and the S1–S8 notes.

## Where things are
- **Run stream.** `api.views.openRunStream(runId)` opens `/api/floor/runs/{id}/stream`, and
  `floor/useRunEvents.ts` follows it. `runEvents.ts` reads the contract frames only (`readRunEvent`,
  `readRunEnd`). `run_end` with `state: null` means the run no longer exists, and the feed ends
  cleanly. A browser with no EventSource says "Couldn't connect"; the old text fallback is gone.
  The legacy `api.runs.openStream` stays for the workstation (`useRuns`).
- **Approvals.** `useApprovals` has `decided` (the view's own decisions of the last 24 h, from any
  tab), `receiptFor(id)` (this tab's, then the view's, then a looked-up one) and `lookUp(id)`
  (`api.views.getApproval`, once per id). `receiptOfView` maps `status` plus `kind` to the
  Floor's own verb, and `expired` (never emitted) maps to no receipt. An answered question names
  the question, because the view never carries the answer.
  - Needs you shows any receipt from the last 10 minutes. A card decided in another tab
    collapses into its receipt, since it has the same `card:<id>` flip key.
  - Announcements cover this tab's receipts and the view's. The keys present at the first read
    are not news.
  - Under turns, `AgentPanel`'s `TurnApproval` looks up an id only after the list has loaded and
    has neither a receipt nor a pending card for it.
- **A local receipt hides only the same approval** (`pending` compares the receipt's
  `createdAt` with the view's `created_at`). A flag's id is `flag:<run_id>`, so newer flags on a
  dismissed run come back under the same id with a later `created_at`. They must wait again, and
  in Needs you a card under an id wins over a receipt of it. Found by the #236 review: hiding by
  id kept the newer flags out of sight, and the old "Dismissed" receipt up, until a reload.
- **Lookups.** A lookup that fails on the network or with a 5xx is asked again on the next list
  read; a 404 is final. One GET goes out per old turn that names an approval, with no concurrency
  cap. That is fine at a single owner's scale; look ids up lazily if histories grow.
- **Dismiss.** `api.runs.dismissFlags(runId, results_event_id)` dismisses flagged content.
  - `dismiss_judge_flags` answers 409 in two cases. "Already dismissed" (another tab, a lost
    reply) counts as done. Any other 409 means newer flags arrived: "Newer flagged content
    arrived since you looked. Review it, then dismiss." The re-read shows the newer flags.
  - Flagged content sorts last in Needs you by `kind`. Sorting by `actions.length === 0` broke
    once flags gained `["dismiss"]`.
- **Agent sheet.**
  - `checkShownBundle` uses each image's `files[].sha256` in place of hashing its bytes. A null
    hash gives "unshown"; a malformed one is a mismatch.
  - `AddSkill` takes `maxUploadBytes`.
  - `SkillList` shows `list_failed_reason` with a "Read again" button. The reason text already
    ends in "Try again.", so a second "Try again" read oddly.
  - `builtin.failed_reason` appears under the failure line. Only a failure seen on this page is a
    `role="alert"`.
  - `SkillsLocation` prefills from `default_catalog` until the owner types. The field is
    `typed ?? catalog ?? default_catalog`, so a default that arrives after sign-in still fills it.
  - The reviews count is `pending_total`, followed by "N more are waiting."
  - `LearnedList` shows `pref_key` and words `scope`. A one-repo preference with a null
    `scope_repo` reads "A repo no longer known". A suggestion says when it would replace the
    active preference with the same key and repos.
- **Memory.** `floor/MemoryReset.tsx` sits in the sheet's Memory section and asks in place.
  - It says what is cleared: only the agent's summary of older messages. Runs, their history and
    the panel's messages stay, and the agent still sees its latest few messages.
  - Focus starts on Cancel. Escape calls `stopPropagation`, so the Overlay stays open.
  - The confirmation calls `api.conversation.resetMemory` (204).
  - Focus after success goes through `onDone`. The sheet's generic `focusAfter` check runs on the
    render after `perform` returns, before the question closes, so it never saw the button go.
- **Ledger.** `RunLinks.PrState` shows Merged, or Closed ("Closed without merging" in the
  focused bay). Open or null shows nothing.
- **Mode.** `sendOwnerTurn` no longer sends `mode`. `schema.ts` still types `TurnRequest.mode`
  as required: openapi-typescript's default `defaultNonNullable` treats a property with a
  `default` as present. The Floor's turn body is not typed against it, so this is harmless.

## The two flakes, root causes
- **`FirstRun.test.tsx` (about 1 run in 5 under load).** React's scheduler runs a render's
  passive effects in a later task once the render took over 5 ms (`frameInterval`). The
  MutationObserver that `findByRole` uses fires in between, so the test clicked Skip before the
  render's effects ran.
  - The stale effect then called `setMemory("started")`, queued behind Skip's `"done"`, and won.
    The tutorial came back. A slow device could do the same to an owner.
  - The fix: the effect only moves memory away from null (a functional update), and writes
    localStorage only when nothing is stored there.
  - **Deterministic reproduction:** mock `performance.now` with a clock that moves 10 ms per read
    (`Math.max(real(), t + 10)`), which makes the scheduler yield after every task. Then click
    from a `MutationObserver` the moment the button is drawn (`clickWhenDrawn`). It was red 3/3
    before the fix.
- **S2's "docks beside the Floor…".** The first `waitFor` (1 s) timed out while a cold file's
  first Floor render took longer.
  - The fix: `await act(async () => void renderFloor(api))` (`openFloor`). The fake answers in
    microtasks, and React's async `act` flushes its queue again after every macrotask until
    nothing is left (`recursivelyFlushAsyncActWork`). The whole load lands inside one `act`,
    whatever the CPU.
  - The same runs showed a real glitch. `useConversation.loaded` was `view !== null`, one render
    before an effect merged the view's turns. So the panel flashed "What do you want validated?"
    and set its stretch baseline to `null`, which would take a wide history reply for a fresh
    one. `loaded` now flips with the merge.
- **Stress harness (throwaway).**
  1. Copy each flaky file 16 times (`FirstRunStress$i.test.tsx`).
  2. Run them under `taskset -c 0-3 npx vitest run <prefix>`.
  3. Delete the copies before committing.

  Before the fixes: 3 failures in 9 runs (144 tests each). After: 0 in 5. CI's 4-vCPU runner
  never showed either flake; parallel worktrees on the Arca did.

## Fake (`api/fake/`)
- `World.decisions` holds decided `ApprovalView`s. `deciding(id, status, receipt, write)` in
  `backend.fake.ts` snapshots the pending view, runs the write, and keeps the snapshot as decided.
  `approvalsView` lists pending items plus 24 h of decisions; `approvalLookup` finds an approval
  at any age.
  - `needsApproval` seeds `proposal:2`, approved 4 minutes ago and linked from an earlier turn,
    so a reload shows receipts in both places.
  - An answered question is no longer pending, as the backend has behaved since #220.
- `World.flagEvents` holds each flagged run's `results_event_id`. The dismiss route checks it,
  like `attention.py` does (409 on a newer event).
- The contract run stream: frames carry SSE ids `f:<n>` (`FakeEventSource.emit` takes
  `lastEventId`). `text` is the line's text, else `$ <command>`, the way `line_view` picks it.
- A 204 needs `new Response(null, { status: 204 })`. A body on a null-body status throws.
- `pr_state` on `FakeRun`; `prShipped` seeds merged and closed PRs. The `errors` agent seed has a
  failed turn-on reason and an unreadable schema.

## CUJ
- `test_floor_needs_you_decisions_in_real_chrome` also seeds a flagged `run_results` event (a
  0.84 flag, not blocked) and dismisses it, then checks `codaf.judge_flag_dismissals`. It reloads
  and finds all five receipts (Approved, Allowed, Answered, Denied, Dismissed) from the server.
- `test_floor_agent_sheet_in_real_chrome` resets memory through the live route (owner, Origin
  and CSRF; 204 even with no turns yet).
