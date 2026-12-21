# Floorplan S2: the agent panel (#210)

The owner's one long-running conversation with the main agent, in a panel on the Floor (spec
§2.5, §2.8, D3, D6). Builds on S0 (`floorplan-s0-201.md`) and the contract
(`floorplan-contract-198.md`); the backend's one conversation per owner is #206
(`one-conversation-206.md`).

## Where things are
- `frontend/src/api/conversation.ts`: `sendOwnerTurn(text, conversationId, csrf)` (always
  `FLOOR_TURN_MODE = "plan_coding"`, `factory_id: null`) and `streamTurn(turnId, on, end)`, which
  yields `Partial<TurnView>` updates; `envelopeOf()` shape-checks an untrusted `surface`.
- `frontend/src/state/useConversation.ts`: turns as `TurnView` only (read through
  `useConversationView`); `send`, `retry`, `loadOlder`, `reload`, `inFlight`, `busy`.
- `frontend/src/floor/`: `AgentPanel.tsx` (sizes, stretch, keys, edge drag, rail, Floor cover),
  `agentPanelModel.ts` (pure: `panelReducer`, `initialSize`, `previewText`, `formatElapsed`),
  `TurnList.tsx`, `AgentComposer.tsx`, `agentPanel.styles.css`.
- **Decisions under a turn are S4's `ApprovalCard`** (`floorplan-s4-212.md`), rendered through
  `TurnList`'s `renderApproval` slot from the Floor's own `useApprovals` state (FloorShell passes
  the whole `ApprovalsState`): a pending id is the card, wired to `approvals.decide` (then the
  conversation re-reads, for the runs it started); a receipt in `approvals.receipts` is one mono
  line ("Approved 14:02"); anything else renders nothing. Deciding in either place resolves both.
  The panel's copy passes `anchor={false}`, so `cardAnchorId` stays unique and a bay's jump link
  lands in Needs you. In the dock the card takes S4's phone layout through (0,3,0) overrides,
  because `agentPanel.styles.css` loads before `needsYou.styles.css` (FloorShell imports
  `AgentPanel` before `NeedsYou`).
- `frontend/src/a2ui/A2UISurface.tsx`: `preferredWidth(envelope)`: "wide" for a `Table` or a
  Markdown pipe table of more than three columns, a `DiffPreview`, or a code line over
  `DOCK_CODE_COLUMNS` (40) in a `CodeBlock` or a fence; else "dock". A pure function, not a
  callback: the panel derives it from the newest agent turn. **It resolves `{"@path": …}` props
  against `updateDataModel` first**: the orchestrator's prompt tells the agent to prefer bound
  tables, so measuring raw props missed every real wide table (found in review). It checks
  lines and rows in loops: `Math.max(...huge)` throws `RangeError` and would crash the Floor.
- `frontend/src/api/fake/conversation.fake.ts`: the fake's conversation (see below).
- `tests/test_e2e_floor_cuj.py::test_floor_agent_panel_in_real_chrome`: its own server (the
  `_floor_server` context manager), so the S0 test body is untouched by the parallel slices.

## Wire facts (today's backend)
- An agent turn's `turn_id` is its A2UI `surface_id`; the owner turn before it is
  `<surface_id>:owner`. So the stream of any agent turn is `/api/a2ui/stream/{turn_id}`, which is
  how a reply still in flight after a reload (`in_flight_turn_id`) is followed again.
- The legacy stream replays every envelope from seq 0 (`Last-Event-ID` aside) as `event: a2ui`,
  then `event: end`. `streamTurn` keeps only increasing `envelope_seq`, and also passes the
  contract's `event: turn` frames (a whole `TurnView`, `shared/events.schema.json`) straight
  through, finishing on `status` done or error. The backend emits them since #220 (one on open,
  one per step change, then done or error just before `end`; `floorplan-asks-220.md`).
- `POST /api/a2ui/turn` answers 202 `{conversation_id, surface_id, stream_url}` with an agent
  configured, else 200 with the finished envelope (no stream). Both map to `SentTurn`.
- The panel sends the view's `conversation_id`. With the main agent (#206) the backend ignores
  it; with the legacy orchestrator it keeps every turn in the one thread `GET /api/conversation`
  shows (null would mint a new `conv_<hex>` per turn and hide the history).
- Agent replies are a root `Card` whose `title` is the prompt (Agent Bricks) or "CoDAF Planner"
  (orchestrator). `TurnList` drops a title that only repeats the owner's words.

## Merging the conversation
- Every read of the newest page merges by `turn_id` (known turns replaced in place, new ones
  appended), so a page that slid forward never drops or doubles a turn. The older cursor comes
  from the first read only; later reads slide forward and the loaded older pages sit before them.
- Local turns (the optimistic owner turn, the streaming reply) override the server's copy until
  that copy is finished **and** the local stream has ended. A dropped stream therefore keeps its
  "Lost the connection to this reply." error while the server still says "streaming" (otherwise
  the panel showed a dead "streaming" turn and stayed busy).
- **Drops are checked, not assumed.** `streamTurn` lets the browser's own EventSource reconnect
  (readyState CONNECTING, `Last-Event-ID` resumes) twice before calling it a drop. Then the hook
  reads the conversation: still in flight means open the stream again (at most three opens per
  reply), finished means take the server's copy, and only otherwise the error with Try again.
  Offering a re-send while the server still ran the turn could duplicate a run proposal.
- Only the newest of overlapping reloads commits (a read counter), and `mergeNewer` never moves
  a finished turn back to "streaming"; either alone stops a stale read wedging the composer.
- The 202's `conversation_id` is used for the next turn at once (a quick second message after a
  sync reply minted a second legacy thread). A different newest conversation (the old
  workstation's legacy orchestrator, until #206) resets the panel instead of interleaving.
- A streamed `turn` frame is untrusted like any reply: only `status` (enum), `activity`,
  `error`, `started_at`, string-array `approval_ids`/`run_ids` and an `envelopeOf`-valid
  `surface` are applied. A frame never sets `role`, `text` or `turn_id`, and a non-array
  `approval_ids` cannot crash the list.
- A reply that names approvals or runs calls `session.refreshAll()` when it ends, so its card
  and bay show at once rather than at the next 15 s poll.
- Mounted cap: `TurnList` mounts the newest 120 turns; "Show earlier messages" (or scrolling to
  the top) mounts older loaded turns 50 at a time, then asks for the next page and mounts it
  when it lands. The owner's next message trims back to the newest 120. Scroll stays pinned to
  the bottom unless the owner scrolled up, and stays on the same turn when older ones mount.

## Sizes and stretch
- `panelReducer`: a "wide" reply stretches Dock to Wide (never the pill); it returns to Dock only
  when a *later* reply (a different turn id) is done and narrow; a manual resize (buttons, edge,
  ⌘.) sets `auto: false` until `close` (✕ or ⌘J). Only replies that arrive while the panel is up
  count: the history it loads with never stretches it (a dimmed, inert Floor at page load would
  hide the runs).
- Opening size: the old Chat hash (`agentDock`) docks it; else the owner's last open/closed
  choice (`localStorage["pf-agent-panel"]`, "dock" or "pill"); else Dock at 1180 px and up, the
  pill below. Wide and Full are never restored.
- The dock is `position: fixed` with `right: max(24px, (100% - 1168px) / 2)`: a fixed element's
  `%` resolves against the viewport less its scrollbar, the same width the centred
  720 + 48 + 400 stage grid sits in, so the panel lands exactly in the gutter at every width.
  The pill does not: it rests in the window's own corner (`--fp-pill-inset`) and floats (#265,
  `floating-composer-265.md`).
- Wide, Full and the phone sheet set `inert` and `data-agent-cover` on the sibling `.fp-stage`
  from a layout effect (FloorShell stays at one import and one mount). The top bar stays live.
- **`inert` takes focus away.** Chrome moves focus to `<body>` when the focused element becomes
  inert, so a wide reply does not stretch the panel while focus is on the Floor (spec: focus
  never moves because of a stretch). Stepping out of the Floor's way (a run chip, the rail,
  Review) is the `uncover` event: back to the dock with automatic stretching still on.
- A follow-up button in a reply (`run_genie_followup`) fills the composer for the owner to read
  and send; it is agent-written, so one click must never speak for the owner. The factory
  actions and the ticket preview do nothing on the Floor and say so.
- The stretch reveal: the panel is laid out at the new width at once, then GSAP tweens
  `clip-path: inset(0 0 0 <growth>px)` to 0 (420 ms, `expo.out` ≈ `--ease-out`); narrowing and
  reduced motion are instant. The panel calls `loadGsap()` on mount (the Floor did not before).
- jsdom has no `matchMedia`: `useMedia` falls back to desktop (roomy, not a phone).

## Styling pitfalls
- **A slice sheet must load after `floor.css`.** `.fp-shell :where(button)` (0,1,0) sets
  `padding: 0`; a component rule like `.fp-run-chip { padding: 0 12px }` is also (0,1,0), so the
  later sheet wins. `FloorShell` imports its children before `./floor.css`, so a child's sheet
  landed first and lost. `AgentPanel.tsx` imports `./floor.css` before `./agentPanel.styles.css`.
- Name a Floor slice's sheet `floor/<area>.styles.css`: vitest only reads sheets matching
  `vite.config.ts` `css.include`, and `styles.test.ts` now checks every rendered `fp-*` class
  against `floor.css` plus every `floor/*.styles.css`.
- A CSS custom property named `--fp-…` in a `.tsx` file is caught by that class scan (`\bfp-`
  matches after `--`): the drag width is `--agent-drag-w`.
- The workstation's `.btn-primary` (Lava) inside an A2UI reply loses to the Floor's reset (same
  specificity, later sheet): replies never put a second Lava fill on the Floor.

## The fake (`api/fake/conversation.fake.ts`)
- Ahead of the backend (allowed only in `api/fake/`): the turn stream sends contract `turn`
  frames with `activity`; agent turns carry `run_ids` and `approval_ids`.
- Replies stream in steps that land on `advance(ms)` (dev: `autoAdvance` every second). The
  prompt picks the script: "table"/"compare"/"status" a five-column table, "diff" a
  `DiffPreview`, `validate org/repo: what` a real `proposed_run` (approving it links the new run
  ids onto the turn), anything else two Markdown chunks.
- `prShipped` seeds 31 exchanges (one page of 25 plus 6 older) for paging.

## Verifying
- `npm run dev:fake -- --port 5199`, then `#floor?fake=runsInFlight` (send "compare the runs as
  a table" to see the stretch), `needsApproval` (the proposal card), `prShipped` (paging),
  `firstRun` (empty).
- **CSP-safe waits.** `page.wait_for_function("<expression>")` passes its first check through
  CDP and then polls with an in-page `eval`, which the strict CSP rejects: it fails only when
  the condition is not already true. Always pass `"() => …"`.
- A CUJ server shared by the theme passes keeps the conversation: the second pass must not wait
  for the empty state or use strict single-match locators on turn text.
