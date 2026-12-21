# New conversation: an optional fresh start; earlier conversations read-only (#303)

Owner ask (2026-12-21): a small option to clear the agent's context or start a new thread. Not a
thread list: there is still one current conversation, and starting a fresh one is optional
(GOALS.md non-goal is now "a thread list"). Builds on `one-conversation-206.md` and
`floorplan-asks-220.md`.

## The model (migration 187)
- `codaf.conversations.started_at` / `ended_at`. A row started with New conversation has
  `started_at`; the #206 `conv_owner_<hex>` row and the threads before it have none.
  `ended_at` is set when a newer one replaced it. Partial unique index
  `conversations_one_current_per_owner (launched_by) WHERE started_at IS NOT NULL AND ended_at
  IS NULL`: the current pointer, enforced by the database.
- No pointer row means the #206 conversation is still current, so the change is additive: no
  data migration, and an install that never clicks New conversation behaves exactly as before.
- `current_conversation_id(conn, owner=)` in `memory/conversation.py` is the one resolver; the
  turn route, `ensure_owner_conversation` (the agent), `GET /api/conversation` and the memory
  reset all use it.
- **What is keyed per conversation:** the Agent Bricks session
  (`agentbricks.store.conversation_session_id(owner, conversation_id)`; the #206 conversation
  maps to the old `owner_session_id(owner)`, so its transcript carries on), the rolling summary
  (`codaf.conversation_summaries` already had `conversation_id` as its key), the Genie One
  conversation (a column on the row), and the agent's in-process summary-refresh task and
  backoff maps (they were keyed by owner, so a fresh conversation's first turn would have
  waited up to 10 s for the old one's refresh). **Per owner:** preferences (`PreferenceStore`),
  matching the Agent Bricks split (session = one thread; memory = the actor, across threads).
- The id is `conv_<uuid4 hex>` (32 hex), never derived: it cannot collide with a #206 id
  (`conv_owner_`) or a pre-#206 thread id (`conv_<12 hex>`).

## The timeline before the first fresh start
- `GET /api/conversation` concatenated every chat surface of the owner (#206). After the first
  New conversation that whole timeline (the #206 conversation plus the pre-#206 threads) is
  **one** earlier conversation, under the #206 id: its scope is "surfaces whose conversation was
  not started with New conversation" (`ConversationScope.before_first_fresh_start`, a constant
  `NOT EXISTS` fragment). A pre-#206 thread id on its own is not an earlier conversation (404).
- Its `ended_at` is computed (`MIN(started_at)` of the started rows), not stored: the
  transaction that ends a conversation and starts the next uses one `NOW()`, so they line up.

## Routes
- `POST /api/conversation/new` → `ConversationView` (same as the `GET` right after). A current
  conversation with no surfaces is already fresh: nothing changes and no empty conversation is
  filed (a double click starts one, not two). Audited as `conversation_started`.
- **409 while a reply is in flight.** Otherwise the reply would land in a conversation that had
  just ended. `api/a2ui.py` has `conversation_lock(app)` and `main_agent_turns_in_flight(app)`:
  the turn route reads the pointer and adds its surface id under the lock; New conversation
  checks the set and moves the pointer under it. The id leaves the set in a task done-callback,
  not a `finally`, because a task cancelled before its first step never runs its body. One
  process, one owner (AGENTS.md invariant 3), so a process-local lock is the whole answer.
- `GET /api/conversation/earlier` → `EarlierConversationsView` (newest first, at most 50,
  `total`; each has `title` = the owner's first message cut to 120 characters, `started_at` =
  its first turn, `ended_at`, `turn_count`). Conversations with no surfaces are not listed.
- `GET /api/conversation/earlier/{conversation_id}` → `ConversationView` (`?before=` pages like
  the current one). 404 for the current conversation, another owner's, or an unknown id.
- Run links, approvals and receipts on old turns resolve unchanged: `turn_links` is keyed by
  the turn (surface id), `/api/approvals/{id}` by the approval. A proposal raised before New
  conversation stays pending and approvable in Needs you (tested end to end).
- The page reader is one function (`floorplan._conversation_page`) for both; the SQL takes the
  scope as a constant fragment plus parameters (`# noqa: S608`). While no conversation was ever
  started (no pointer), the current scope's condition is `TRUE`, so `GET /api/conversation` is
  the exact pre-#303 query on index 184 (the review measured the anti-join on that hot path at
  41 ms vs 19 ms, 50k rows). Measured (throwaway EXPLAIN ANALYZE, pgserver 16.2, one owner,
  12,000 envelope rows over 21 conversations): a started conversation's page aggregate is a
  bitmap scan of index 187 (0.5 ms); the timeline before the first fresh start, read as an
  earlier conversation, is a seq scan with a hash anti join on the started rows (3.4 ms). That
  timeline stops growing at the first New conversation, so it was left at that.
- `earlier_conversations` takes each conversation's first prompt with a `LATERAL ... LIMIT 1`:
  `(array_agg(prompt ORDER BY ...))[1]` sorted every prompt (an 11 MB external merge sort at
  50k rows, review).
- The `run_genie_followup` A2UI event runs a turn inline (not through the turn route), so it
  adds its own marker to `main_agent_turns_in_flight` under the lock too (review). The no-agent
  path of `/api/a2ui/turn` (tests, builds without the runtime) still uses client or minted ids
  and ignores the pointer; production always has the agent (#257).

## Reset conversation memory: folded into New conversation
- New conversation does everything the reset does (the new conversation has no summary, and
  the old summary is never read again) and also clears the replay, which the reset could not
  (`floorplan-asks-220.md`: the agent kept seeing its latest turns verbatim). Two near-identical
  menu items are the clutter GOALS.md calls an anti-goal, so the Floor offers only New
  conversation (frontend PR).
- `POST /api/conversation/memory/reset` stays (removing a route is a breaking contract change),
  now on the current conversation. A contract PR can drop it once the Floor no longer calls it.

## Pitfalls
- `start_new_conversation` checks emptiness on `codaf.a2ui_surfaces` (what the views read), not
  `codaf.turns`. `AgentBricksMainAgent.stream_turn` alone persists no surface (the route's live
  sink does), so a test driving the agent directly must use `run_turn`, which persists the
  final card, or New conversation sees an empty conversation and does nothing.

## Frontend (fe PR)
- **One state for both places:** `state/useEarlierConversations.ts` (FloorShell calls it once)
  holds `startNew()`, the list, the opened conversation and `started`, a counter of starts.
  The agent panel reads its conversation again whenever `started` changes, and
  `useConversation` already starts over when `conversation_id` changes. So a start from the
  Agent sheet empties the panel behind it, with no event bus. The panel's own
  `useConversation` isn't a live-sync slice, so `refreshAll` would not have reached it.
- **The panel's menu** (`floor/AgentMenu.tsx`): a ⋯ "More" menu button. Its menu
  ("Conversation") has New conversation… and Earlier conversations.
  - Keyboard follows the plain menu-button rules.
  - Escape calls `stopPropagation`, so it closes the menu without stepping the panel down.
  - Earlier conversations opens the sheet. The sheet appears after an async `hashchange`, so
    `focusWhenShown` retries for up to 30 frames before it focuses the section heading.
- **The question** (`NewConversationAsk`, `floor/NewConversation.tsx`) sits under the panel
  header, or in the sheet's Memory section, which now holds New conversation in place of
  "Reset conversation memory" (`MemoryReset.tsx` deleted). The 409 becomes
  `agentActions.STILL_REPLYING`, shown in the question's alert.
  - The start button is ink, not Lava (it isn't the Floor's next action), and not `--err`
    (nothing is lost).
- **The read-only viewer** (`floor/EarlierConversations.tsx`):
  - It reuses `TurnList` with `readOnly`, so a failed last turn offers no "Try again".
  - A card action says "Earlier conversations are read-only…" instead of acting.
  - `TurnApproval`, moved out of `AgentPanel.tsx` into its own file, gives the receipt or the
    card.
  - A run chip closes the sheet and focuses the bay.
- **Contract regen pitfall:** `npm run api:gen` brings in every additive field the backend
  has landed since the last fe- regen, not just this issue's. Here those were #290's and #302's
  required nullable fields. `satisfies` breaks the build until the fakes fill them, so a slice
  that regenerates first fills them with `null`, and on rebase it takes the slice's real
  values (#307 landed while this PR was open).
  - In Playwright, `get_by_role(name=re.compile(re.escape(s)))` breaks on a `/` in `s` (the
    selector parser reads it as the end of the regex). Use the plain-string name, which is a
    substring match.
