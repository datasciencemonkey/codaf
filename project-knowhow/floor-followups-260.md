# Floor follow-ups after S9 (#260)

Builds on `floorplan-s9-249.md` (the flip), `github-gate-258.md` (`connect_github`),
`floorplan-followups-236.md` and `floorplan-s7-motion-228.md` (`data-flip`, turns).

## Desktop notifications
- **`hooks/useAttentionNotifications.ts` is generic now.** It takes `DesktopNotice`s
  (`key`, `title`, `body`, `once?`) and keeps only the mechanics: the first ready batch seeds
  silently, a key new since the last batch pings, a key that leaves and comes back pings again,
  a `once` key pings at most once a session. The legacy attention kinds and their "Attention
  Queue" copy went with their tests.
- **Never while the tab has focus:** `document.hasFocus()` is checked at fire time. Seen keys are
  still recorded, so looking away later replays nothing.
- **The Floor's words** (`floor/floorNotices.ts`) come only from the bay number, the repo
  (`repoLabel`, markup and controls stripped, 64 chars), the PR number and the card's kind.
  Questions, reasons and summaries are untrusted and may carry a pasted secret.
- **A ship is a run this session saw without a PR that now has one** (`useFloorNotices` keeps
  the ids it saw unshipped). An old shipped run back on the server's newest-20 page is not a
  ship, and `once` stops a re-ping if it leaves the page and returns.
- **A backgrounded tab must keep polling:** `useLiveSync(…, { pollWhileHidden: enabled })`.
  Without it a hidden tab makes zero requests and nothing could ever ping.
- **The opt-in** is "Notify me" in the Agent sheet's Work section (`NotifySwitch`). The browser's
  prompt needs the owner's gesture: `requestPermission()` runs synchronously inside the click
  (no `await` before it). `enabled` is the stored opt-in AND `permission === "granted"`, computed
  every render, so a site blocked while the page is open reads off.
- **A click** opens the bay (a ship) or Needs you's card by `cardAnchorId(key)`, falling back to
  the first card. Focusing goes in a `setTimeout(0)` after `navigate({ overlay: null })`, so the
  closed overlay has given the Floor back first.

## Testing notifications in real Chrome
- **Headless Chrome says every tab is focused** (`document.hasFocus()` true, `visibilityState`
  "visible", even for a tab behind another). Turn focus emulation off over CDP, then bring
  another page to front: `ctx.new_cdp_session(page).send("Emulation.setFocusEmulationEnabled",
  {"enabled": False})`; `other.bring_to_front()`. Now `hasFocus()` is false (verified). The tab
  still reads "visible", so a re-read needs `_glance`, not the hidden poll.
- **Record notifications through the real constructor** with an init script that subclasses it
  (`window.Notification = class extends Real { constructor(t, o) { super(t, o); … } }`); the
  statics (`permission`, `requestPermission`) are inherited. Grant with
  `ctx.grant_permissions(["notifications"], origin=origin)`.
- jsdom: `vi.spyOn(document, "hasFocus")` drives the focus rule.

## Runs held for GitHub (`needs_you.reason` `connect_github`)
- **They stay bays under Working**, with the caption "Waiting for GitHub. Connect it to start."
  (or "It isn't set up on this install." when `github` is `not_set_up`, where the owner can't
  connect; plain "Waiting for GitHub." when the state is unknown). The caption needs the
  install's GitHub state: `trackOf(run, now, github)`, threaded as an optional `github` prop
  (FloorShell → Floor → ListContext → RunBay/RunDetail → StationTrack). The attempt suffix goes
  before the sentence: "Waiting for GitHub · 2nd try. Connect it to start."
- **Not the owner's turn:** the motion pass plays no Lava turn for it (`NOT_A_TURN` in
  `floorMotion.ts`; the Next line's Connect is the one next action), the live region says
  "Run NN is waiting for GitHub.", and the Cell says "Waiting for GitHub." (still dashed: it
  does wait).
- **Next line:** `not_set_up` with queued runs says "GitHub isn't set up on this install, so
  queued runs can't start." with no button, in rule 4's place (before the sign-in rule: signing
  in would not start them).
- **On a phone a caption wraps** (`white-space: normal` under 640 px) instead of ellipsizing
  away its instruction.

## The section rule: needs_human is not Working
- **Live contradiction (2026-12-21):** run 01 read "Waiting for you" under Working while the Next
  line said "2 runs working. Nothing needed from you." The retry route
  (`POST /api/runs/{id}/retry`) leaves the parent in `needs_human` and queues attempt+1 with
  `parent_run_id`. The parent is no longer the latest attempt, so `needs_you` is null (nothing
  waits, and the Next line agrees), but the Floor's `WORKING_STATES` held `needs_human` and the
  mark keyed on the state alone.
- **Fix:** `WORKING_STATES` matches `RunView`'s section rule (no `needs_human`): the latest
  attempt is a stopped ask in Needs you, a tried-again one is Stopped. `runMark(run)` says
  "Waiting for you" only while `needs_you` says so; without it `needs_human` reads Stopped and
  `awaiting_input`/`paused_auth` read "Resuming" (answered, or every request decided: the worker
  resumes it as a new attempt on its next tick). The focused bay's word and the agent panel's rail
  use `runMark` too.
- The approve-and-resume paths do not leave this state: `_resume_one` cancels the parent and
  `resume_answered_runs` marks it done, in the same transaction as the child's insert.

## Repo counts match the sections
- `floorModel` computes `repos: RepoCounts[]`: `needs_you` = the repo's entries in Needs you
  (pending known-kind cards by `ApprovalView.repo`, plus its stopped asks), `working` = its bays
  under Working, `shipped` = the server's, `unfinished` = bays + stopped asks (the chip's number;
  equal to the server's `needs_you + working`, a partition of unfinished runs).
- So a run waiting on an approval counts in both (its card and its bay, as Sketch B draws it),
  and a run held for GitHub or a sign-in counts as working, with no waiting ring on its chip.
- The fake's `RepoSummary.working` counted a run that needs the owner as working too (8
  unfinished in `multiRepo` for 6 runs); it now excludes them, as live.

## Smaller ones
- **`repoLabel`:** live, a run asked for by URL kept `https://github.com/owner/name` as its
  `repo` (the contract says owner/name). The Floor shows `owner/name` (https or SSH, `.git` and a
  trailing slash dropped); filters, keys and lanes keep the raw value.
- **An ended Omni session keeps its link** ("Omni session ↗ · ended 01:44"): the session
  outlives its Sandbox and `_omni_session` sends its URL. The note's leading space needs
  `white-space: pre` inside the `inline-flex` slot.
- **Feed lines that are raw JSON** (`floor_stream.row_view` dumps `data` when there is no text):
  `eventWords` words `run_retried` ("Retry of run 01 · attempt 2") and `approvals_resumed`
  ("Continued as run 02 · attempt 2"), naming the run by bay number through a `RunBayLookup`
  context the Floor provides (else its id). Any other flat JSON object reads as its fields; one
  with a nested value is shown whole. `line_view`'s `_rest_json` fallback puts an agent's
  stream-json `tool_use` line there (`{"message": {… "input": {"command": …}}}`), and listing
  only the flat fields left "session id 8f1c…": the command was gone (#260 review).
- **Skill review paths on a phone:** `overflow-wrap: anywhere` plus a size column took
  `assets/logo.png` to `assets/logo.pn` / `g`. Now the path has `<wbr>` after each slash,
  `overflow-wrap: break-word`, and under 640 px the size sits under the path (`grid-row: 2`).

## The focused bay (the owner's screenshots, 2026-12-21)
- **"Watch live in Omni ↗" leads the focused bay** while `omni_session.state === "live"` on an
  allowed https host (`OmniWatch` in `RunLinks.tsx`, the first child of `RunDetail`). It draws in
  with the link reveal (`useArrived`: only when it turns live while the bay is open), and the
  Floor's live region already says "Run NN: its Omni session is live." once, so the bay adds no
  second live region. Ended, it goes; the footer says "Omni session ↗ · ended 11:03".
- **The focused title never overlaps the state and close button.** `.fp-run-repo` was
  `flex: none` (its base rule), so a repo with no spaces (a URL) kept its max-content width and
  ran under "Waiting for you · just now ×". Focused, the repo is its own line
  (`flex: 0 0 100%`, `max-width: none`, one line with an ellipsis; its base `max-width: 60%` had
  let the intent onto the repo's line) and the separator is visually hidden, so the button's
  name still reads "owner/name · what it checks".
- **The agent's own words read as prose** (`feedVoice`): Claude `assistant` and `result` lines
  (the server already picks their text) and Codex `item.completed` `agent_message` span the
  feed's width under their time and kind in the reading face (`data-voice="agent"`). A Codex
  `command_execution` reads `$ <command>`. Everything else stays in the mono columns; an
  `assistant` line that is still JSON (a tool call with no text) is not prose.

## Pitfalls
- **A relative selector inside `:is()` is dropped without a word.** `.fp-run[data-focused]
  :is(.fp-run-out, > .fp-mark)` matched only `.fp-run-out` (`:is()` takes a forgiving list, and
  `> .fp-mark` is valid only in `:has()`). On a phone the focused shipped run's mark had no grid
  area, landed in an implicit column, drew a stray square at the sheet's bottom right and
  narrowed the detail by its width. Write the two selectors out; `styles.test.ts` now rejects
  `>`, `+` or `~` at the start of an `:is()`/`:where()`/`:not()` argument.
- **An optional parameter on a click handler gets the event.** `reviewNeedsYou(card?)` passed
  straight as `onClick` received the MouseEvent as `card` (TypeError in `cardAnchorId`); TS
  accepts `(card?: string) => void` where `() => void` is expected. Wrap it: `() => f()`.
- **No regex lookbehind in the bundle:** Vite 6's default targets include Safari 14, and esbuild
  leaves `(?<=…)` as a `RegExp` that throws there (before 16.4).
- **A CSS edit and a capture in the same shell call can shoot the old sheet:** Vite's watcher
  had not picked the change up. Probe `getComputedStyle` when a shot looks unchanged.
- **Arca load:** at load average 30+ on 8 vCPU, `main.test.tsx`'s 1 s `vi.waitFor` failed (on
  `origin/main` too; it waits 10 s now) and some Floor tests hit the 5 s timeout. They pass
  alone or with `--testTimeout=30000`. The shell CUJ's "no frames after the Cell's pulse" check
  failed twice at load 35-40 and passed 4 of 4 at load 20-25 (and on `origin/main` at 30).

## Not done here (asks)
- **The attempt chain on one bay** needs a link between attempts in the contract: the database
  has `codaf.runs.parent_run_id` (retry and both resume paths set it), but `RunView` does not
  carry it. Ask: `RunView.parent_run_id: str | None` (additive, required-nullable on a view).
- **The install readout** (Sandbox reachability, the injection judge's warehouse and bands) is
  only on the legacy `/api/setup/status`; no view carries it, and the Agent sheet has no
  Advanced section yet.
- **dispatch_run's repo:** store `owner/name`, not the URL the owner typed.
