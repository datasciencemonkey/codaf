---
description: Chat thread integrity (#100). One persisted surface per prompt (the live sink owns persistence), conversation mode that follows the latest turn, in-flight turns bound to their own thread (view counter + request token), last-click-wins History loads, and the auto-growing textarea composer.
---

# Chat Thread Integrity Know-How

Verified while fixing issue #100 (`backend/codaf/llm/orchestrator.py`, `frontend/src/App.tsx`,
`.codaf-chat-composer` in `styles.css`) with `tests/test_conversation_integrity.py` (real pgserver),
`frontend/src/App.chatThreads.test.tsx`, and the live `DualListenerServer` in headless Chrome with
`A2UIEngine(db=pool)` on a real `AsyncConnectionPool`.

## One prompt, one persisted surface
- `GET /api/a2ui/conversations/{id}` returns one turn per distinct `surface_id`
  (`DISTINCT ON (surface_id) ... ORDER BY envelope_seq DESC`). Two writers for one card make two turns.
- The async 202 path re-binds every card onto the stream's surface (`push_existing_envelope`) and
  `_push_live` persists it there. The orchestrator also persisted the final card under the card's own
  `surface_id`, so each prompt was saved twice (2 prompts -> 4 turns).
- Rule: when `run_turn` gets an `on_envelope` sink, the sink owns persistence
  (`_persist_final_envelope` returns early). Without a sink (Path A `/path-a/ask`, the
  `run_genie_followup` event branch), the orchestrator persists, with `mode` and `prompt` on every
  outcome, including the refusal, error and auth-required cards.
- The persisted surface is now the stream's `surface_id`, so the id the browser streamed is the id
  it gets back on reload. The frontend merges a live card into a reloaded thread by that id.
- Ephemeral progress frames (`_push_ephemeral`) take `envelope_seq` numbers but are never persisted,
  so persisted seqs have gaps. `DISTINCT ON` does not care. `get_surface_async` after a restart
  derives `current_seq` from the row count, so it can trail the last seq (this was already true).

## Conversation mode follows the latest turn
- Direct Genie (`a2ui.py`) upserted `mode = EXCLUDED.mode`; the orchestrator upsert only bumped
  `updated_at`. A Genie thread continued in Plan Coding kept `ask_genie`. Both now set the mode.
- The browser restores the composer mode from the last turn's `mode`, falling back to the
  conversation's. Rows written before the fix still carry the first mode, and each surface row has
  its own `mode`.

## Binding an in-flight turn to its thread (App.tsx)
- Shown thread = `{conversationId, view}`. `view` bumps on every switch (History load, New Thread,
  404 fallback). The live turn records the `{conversationId, view}` it was sent from, plus a request
  token. `isTurnOnScreen`: same `view` (never left), or same non-null `conversationId` (reopened).
- Stream handlers outlive renders, so both live in state (for render) and refs (read synchronously
  by SSE handlers). Update them together (`setShown`, `setLiveTurn`) or a frame landing between
  `setState` and the re-render reads a stale thread.
- A fresh thread has no conversation id until the 202. It adopts that id only if it is still on
  screen. Otherwise a late 202 renames whatever thread the user switched to.
- Off-screen frames only refresh `liveTurn.lastEnvelope`. History refreshes on a turn's first
  frame (by then the conversation row exists, so a new thread can be reopened mid-flight) and again
  when the stream ends. Reopening the thread merges `lastEnvelope` into the server's turns
  (`upsertStreamedTurn` by `surface_id`), because the server saves the turn only when it ends.
  The last finished turn is merged too: a GET whose SELECT ran just before the final persist can
  arrive after the SSE `end`.
- One turn at a time across all threads. Submit stays disabled (with a tooltip) while another
  thread's turn finishes, but the textarea stays editable there. `New Thread` no longer closes the
  `EventSource`: closing it never fires `end` or `error`, so the old submit promise hung forever.
- Last click wins: `detailReqRef` is bumped by every History load and New Thread, and a stale
  response is dropped. Without it, a slow load of thread A replaced thread B after B was clicked.
  A submit does not bump it. A reload restore still in flight lands and merges the live card, so a
  reply sent before the restore keeps the thread's history.
- A turn that never ends locks Submit in every thread until reload. That was already true (New
  Thread used to be disabled mid-flight). Server-side timeouts bound it: Genie polls are capped and
  the gateway client has timeouts.

## Textarea composer
- `<input type=text>` strips newlines from its value (HTML value sanitization, and jsdom does the
  same). A test that types `"a\nb"` into the composer proves it is a textarea.
- Enter: `e.preventDefault(); form.requestSubmit()`. Skip on `shiftKey`, `nativeEvent.isComposing`,
  or `keyCode === 229` (Safari's IME confirming Enter has `isComposing` already false).
  `requestSubmit()` ignores a disabled submit button, so guard it yourself. jsdom implements
  `requestSubmit`, and `fireEvent.keyDown(...)` returns `false` when the handler called
  `preventDefault()`.
- Auto-grow in `useEffect([prompt, tab])`. React 18+ flushes effects from discrete input
  synchronously, so there is no one-frame scroll. Height is `scrollHeight + (offsetHeight -
  clientHeight)` under `border-box`. An empty box resets to the CSS height, because a wrapped
  placeholder counts toward `scrollHeight` in Chrome.
- `::placeholder` honours `white-space: nowrap` in Chrome but not `text-overflow: ellipsis`. The
  placeholder clips at the edge like an input's.
- Picker, one-row textarea and Submit share `height: 34px` (textarea `line-height: 18px`, 7px padding,
  1px border). `align-items: flex-end` keeps the picker and Submit level with the last line as it grows.
- Sent prompts render their newlines with `<br>` (`promptLines`). No CSS change outside the composer.

## QA harness notes
- Visual QA: `PYTHONPATH=$PWD/backend:/tmp/codaf-visual-qa/pylib` and an ephemeral port. Wire
  `app.state.db_pool` plus `A2UIEngine/AnthropicOrchestrator/GenieOneClient(conn=pool)`. Give
  `GenieOneClient` the broker, or the direct-Genie turn fails with "Turn Failed" (no OBO token in
  dev mode).
- A mocked gateway that sleeps on a `SLOW` marker reproduces mid-flight switching. Wait for
  "turn finished" on `button[type=submit]:not(:disabled)`, not on its label: the label follows the
  shown thread, so it reads "Submit" in another thread while a turn still runs.
- `tests/test_e2e_playwright_cuj.py` is skipped unless Playwright is importable. Run it with
  `PYTHONPATH=/tmp/codaf-visual-qa/pylib` after `npm run build`.
- Stopping the harness with SIGTERM skips the `finally` that stops pgserver. Kill the orphaned
  `postgres -D /tmp/...` by pid, and match it with an anchored `pgrep -f '^\S*pginstall/bin/postgres'`
  pattern: an unanchored pattern also matches the shell running `pgrep`.
