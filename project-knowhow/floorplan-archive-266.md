# The Archive page and the bay's Archive action (#266, frontend)

The backend half is `run-archive-266.md`. Code: `floor/ArchiveAction.tsx` (the bay action, the
open bay's `DetailActions`, the "Archive · N" link), `floor/ArchivePage.tsx` + `floor/useArchive.ts`
(the page), `floor/archive.styles.css`, `api/fake/archive.fake.ts` (the fake's three writes).

## What the owner sees
- **Archive** is offered only in an open bay (Shipped, Stopped, or a working-list bay), only
  when `can_archive`. The chain goes together, so a chain of N says "Archive all N attempts"
  (aria: "Archive run 07 and its other attempt"). Success says "Run 07 is in the Archive." in
  the Floor's notice and closes the bay (an archived run is still readable by id, so the
  focused-orphan read would otherwise keep showing it). A 409 shows the backend's own words.
- **"Archive · N"** (`RunsView.archived_total`, only when N > 0) is a plain link under Shipped
  (status grouping) or after the lanes (repo grouping). ⌘K has "Go to · Archive" always.
- **`#floor/archive`** replaces the runs (Next line, Needs you and the lists are not mounted; the
  top bar, the agent panel and the notice stay). "Back to the Floor" returns. One row per
  chain (grouped by `chain_run_ids[0]`, the newest attempt shown, "2 attempts"); the PR link
  stays; "Show older" follows the contract's opaque `cursor`. The section count is runs, as
  `archived_total` counts them.
- **Delete** first reveals its copy ("Deletes this run and its history from PartyFact. The pull
  request on GitHub and the Omni transcript stay.") with `HoldButton` ("Hold to delete"; two
  presses from a keyboard or with reduced motion) and "Keep it". The HoldButton is the ink pill,
  not Lava.
- **Refusals on the page go on their row** (`role="alert"`), not in the Floor's notice: the
  notice is static at the top of a long page, so a refusal for a row far down was out of view.
- An archived `needs_human` run reads **Stopped** with the stopped mark: `stateMarkOf` says
  "Waiting for you", which is only true on the Floor.

## Routing
`FloorRoute.archive?: true` (optional, like `guardrailsRunId`, so existing `toEqual` route tests
stand). `navigate` clears it when a run is focused or an overlay opens, and opening it clears both.

## Fakes and tests
- The `archive` scenario: 11 archived runs (page of 10 in the fake, then one older), a
  two-attempt chain (custom run ids, since `seedRun` derives the id from `n`), a cancelled run
  to archive, a failed attempt whose retry still runs (no Archive), and
  `world.failures["DELETE /api/runs/run_03mcp"]` for the Sandbox 409. The fake's cursor is an
  offset; the backend's is a bay number. `views.test.ts` checks `ArchivedRunsView` too.
- `npm run api:gen` also brought #280's `can_turn_off` (and #286 filled the new `RunView` fields
  in the fakes): after a rebase, keep one copy of each.
- A palette option's accessible name is its group and label run together ("Go toArchive"):
  match it with `/Archive$/`.
- The first-session CUJ ends with step 8: archive the shipped chain from its bay, the link,
  the page at 2 viewports x 2 themes, Restore, archive again, hold to delete. It reads the run
  rows before the delete, and asserts no GitHub call during it and two `run_deletions` rows.
  Wait for the archived row to detach: the notice lands before the refresh does.
