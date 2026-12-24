# Open worker chats on the Floor: the row, Message the worker, the update summaries (#316, #317, #319)

The frontend for `docs/superpowers/specs/2026-12-22-open-chat-shared-sandbox-design.md`, on the
contract of `open-chat-contract-312.md`. Today's backend sends `chat: null` and `updates: null`
and answers both routes 409, so everything here is drawn from the `chatOpen` fake and is absent
on a live install until the `be-` PR fills the fields.

## Where things are (`frontend/src/floor/`)
- `chatModel.ts` (pure): `chatLive` (open or closing), `chatWord` ("Shipped · chat open", "No
  changes · chat open", "… · closing the chat"), `chatLink` ("Chat in Omni" while live, "Open in
  Omni" once closed; only an allowed https URL), `bubbleOf` (where the bubble is and why it is
  off), `latestMessage` / `latestReply` / `updatesOf` (the view merged with the run stream).
- `OpenChat.tsx`: `ChatLinks` (the row's chat, PR, follow-up PRs, "PR updated hh:mm", a held
  push), `CloseChat`, `ChatFacts` (the open bay's "Chat" line). `WorkerBubble.tsx`: the bubble
  and the row's `BubbleToggle`. `UpdateSummaries.tsx`: the Done / You / Matters card.
  `chat.styles.css` is the one sheet for all three.
- `rowModel.runRow`: an open chat overrides the section's slots (its word as the state, `chat`
  links, `message` and `close` actions, `open` density); a closed one adds `chat` to Shipped's
  links (the read-only transcript). Archived rows never get chat slots.
- `floorModel`: an open chat with no PR stays under **Working** (its worker is up; Stopped is
  folded away). One with a PR stays under Shipped. An open chat whose worker is not replying
  (`idleChat`) is drawn there but not counted as working: `chatting` comes off the Next line's
  and Home's count, and the Working header says "1 chat open" beside its count.
- `useRunEvents` listens for `pr_updated`, `chat_closed`, `worker_message` and `worker_reply`
  (`runEvents.readChatFrame` reads them as untrusted input). A push and the close are feed lines
  (`data-chat`, their word kept on a phone as a guardrail's is); the message and the reply go to
  the bubble, each push's summary to the card.
- Writes: `api.runs.closeChat(runId, csrf, stopTurn)` and `api.runs.messageWorker`, through
  `useBayActions.closeChat` / `.message`. Archive calls close first.

## Decisions
- **Close asks only when `worker_busy === true`** ("Keep chatting" has focus; "Stop and close"
  sends `stop_turn: true`). Null (not known) does not ask: the backend answers 409 without
  `stop_turn` if it is busy after all, and that refusal is shown.
- **A refused close is said beside Close, which stays enabled** (today every close is 409 "This
  run has no open chat."); the chat link stays too, so it is never a dead end. Archive with an
  open chat is "Close chat and archive" and asks the same question mid-reply; a refused close
  archives nothing and the Floor's notice says why.
- **The glyph says what the run left, not the chat word** (`StateMark` repeats its word for
  screen readers, so the chat word twice read twice): the working mark while the worker replies
  ("Worker replying"), Shipped's square, or the hollow ring for no changes.
- **The bubble is absent while `chat` is null**, and on a working run only while a worker is up
  (dispatched, running, publishing). `can_message: false` keeps it, disabled, with the
  backend's reason. The row's toggle reads "Message" (its name "Message the worker: run NN"), so
  a working row keeps its two lines where it can.
- **Sent / delivered**: the contract has no `delivered_at`, so delivered reads "Delivered · sent
  14:02". The newest message wins across the view, the send's own reply and the stream; for one
  message the furthest state wins (a poll can lag a frame).
- **Close, then archive.** If the close is taken but the archive is refused, the notice says
  both ("Closing run 44's chat, but it wasn't archived: …") and the Floor reads the run again,
  so its row stops offering Close. Whether archive accepts a `closing` chat is the be- PR's.
- **Escape never throws a draft away**: with text in the bubble it closes neither the bubble
  nor the bay; with the field empty it folds the row's bubble (or closes the bay).
- **The message reply is read like its frame** (`readChatFrame("worker_message", …)`); a body
  that is not a `WorkerMessageView` is a failed send, not a crash. Chat frames are de-duplicated
  on event, id and payload: an id-less frame inherits the EventSource's last id.
- **"PR updated hh:mm"** is on the row (`chat.last_push_at`) and each push is a feed line ("PR
  updated · PR #44 · <done>"). The track caption of a done run with no PR still says "Shipped"
  (`trackOf`, unchanged); the row and the focused status say "No changes · chat open".

## jsdom: component sheets are blank in tests now (`vite.config.ts`)
- Injecting `chat.styles.css` made the Floor tests 3–4x slower (an Archive test 1.1 s to 4 s,
  timing out under load). Each half of the sheet alone was fast; the whole was slow.
- Cause: jsdom's `getComputedStyle` (every `getByRole` visibility check) matches every rule of
  every sheet through nwsapi, whose compiled-selector cache is an LRU of **1,000** entries
  (`CACHE_LIMIT`, not configurable). The Floor's sheets passed ~1,000 distinct selectors, so a
  pass over the rules evicted each one before its next use and recompiled them all.
- Fix: `test.css.include` keeps only the `?raw` reads (`/styles\.css\?raw$/`,
  `/floor\.css\?raw$/`), which the style guards need; a sheet a component imports stays blank.
  No test asserted a computed style. The whole suite went from 57 s to 35 s of test time.
- **#327 re-measured (2026-12-24, 1,205 distinct selectors under `src/`).** Floor.test.tsx /
  Archive.test.tsx test time, median of 3, load ~10 on 8 cores: pre-#329 include 18.6 s / 25.2 s
  with 3-5 of the 13 tests timing out per run; main 1.5 s / 1.7 s; main plus 1,000 extra selectors
  appended to `runs.styles.css` 1.5 s / 1.8 s. CSS growth no longer costs test time.
- **Guard:** `styles.test.ts` "stylesheets in jsdom (#327)" eagerly imports every `src/**/*.css`
  the way a component does and expects `document.styleSheets` to hold no rules (1,141 under the
  old include). A test that needs real CSS reads the sheet `?raw`; don't widen `css.include`.
- To measure a config without editing `vite.config.ts`: a copy in `frontend/.factory/` (ignored)
  with `root` set to `frontend/`, run with `npx vitest --run --config .factory/<file>`.

## The CUJ (`_check_open_chat_316`, in the first-session CUJ before the archive step)
- Live, the shipped run has no chat: no `.fp-chat-*`, no toggle, no chat link.
- `page.route` on the Floor's reads (`/api/floor`, `/api/floor/runs/<id>`, not the stream)
  hands the page the chat block the `be-` PR will send. Close and Send go to the real routes,
  which answer 409; Chrome logs one console error per refused write, which the check expects
  and clears.

## Backend asks (for the be- PR)
- Give every chat frame its own SSE id (a `codaf.events` row), as the contract says.
- Say whether `POST /api/runs/{id}/archive` takes a chat that is `closing` (the UI closes first,
  then archives at once).
- Fill `RunView.chat` and `updates`; keep `close_blocked_reason` and `message_blocked_reason`
  in plain words: the UI shows them verbatim.
- A `delivered_at` on `WorkerMessageView` would let the bubble say when it was delivered.
