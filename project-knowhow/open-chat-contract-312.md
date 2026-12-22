# Open chats, Message the worker, shared Sandbox, status chart: the contract (#312)

The contract PR for `docs/superpowers/specs/2026-12-22-open-chat-shared-sandbox-design.md`.
Everything is additive (`scripts/check_contract_compat.py` passes against `main`), so the `be-`
and `fe-` PRs can build on it in parallel.

## What is in the contract
- **`RunView.chat: ChatView | null`.** `state` is `none | open | closing | closed`. `closing`
  goes beyond the issue's three states: the final push and stopping the worker take time, and
  the close reply has to say something. `worker_busy` was added too: Close asks for
  confirmation only while the worker is mid-reply, so the UI needs to know when it is.
  `latest_message` lets a reloaded bubble show the owner's last message and how far it got.
  `follow_up_prs` lists the PRs opened after `pr` merged while the chat was open.
- **`RunView.updates: UpdateSummary[] | null`**, newest first. `done` and `you` are untrusted
  (the worker's `summary.json`). `matters[]` holds `{kind, text}` items, computed by the app
  from the bundle it pushed; an empty list means "Nothing risky."
- **Routes.** `POST /api/runs/{run_id}/close` takes no body or `CloseRunRequest {stop_turn?:
  bool}` and returns `CloseRunReply {run_id, chat}`. `POST /api/runs/{run_id}/messages` takes
  `WorkerMessageRequest {text}`, 1 to 8000 characters with at least one that is not whitespace
  (`pattern` `\S`: a JSON Schema pattern is a search, not a full match), and returns `WorkerMessageView {message_id, run_id,
  text, sent_at, state: sent|delivered|failed, reason}`. The id is `message_id`, like
  `run_id` and `turn_id`. An Idempotency-Key header needs no contract change: no route
  declares it (`extract_idempotency_key` reads it).
- **The Sandbox switch is `SandboxSettingsView.mode`.** "Prefer same Sandbox when available"
  on is `reuse` (with `sandbox_name`); off is `new_each_run`. The design says the switch
  replaces the two-way choice, so it is the same stored setting with a new meaning for `reuse`.
  A separate boolean would be a second source of truth that could disagree with `mode`, and
  `mode` cannot be removed without a breaking change. Only the description moved, and
  descriptions are prose to the check. `ReusableSandboxView.active_runs` and `capacity` (4)
  are new, nullable fields.
- **The status chart is `GET /api/floor/stats` → `FloorStatsView`**, not part of the run
  list. `/api/floor` lists the unfinished runs, the newest 50 stopped runs and a 20-run page
  of Shipped, and leaves archived runs out, so it does not have 7 days of ended runs.
  - The route reads the same `_BASE_SQL` rows and `_group` as the Floor, so the two always
    agree. It is composed here, not stubbed: it needs only existing data.
  - "Done" means shipped (in_review or done with a PR), counted on its `ended_at`. The
    worker's in_review step sets `ended_at` when it opens the PR.
  - Archived runs still count as done, so archiving does not rewrite history, but they are
    in no section now. Deleted runs are gone.
  - `?utc_offset_minutes=` (from -840 to 840, default 0) sets the clock the days are on. It
    is an offset, not a zone name, because `tzdata` reaches the lock only through
    `python-dateutil` and the Apps image may have no `/usr/share/zoneinfo`. The offset is in
    minutes east of UTC, the opposite sign of JavaScript's `getTimezoneOffset()`, so a browser
    sends `-new Date().getTimezoneOffset()`. A fixed offset is an hour off for the days before
    a DST change in the window (accepted).
  - The `be-` PR must leave `runs.ended_at` alone when a chat closes, or a run moves from the
    day it shipped to the day it closed.
- **Frames** `pr_updated` (`{run_id, at, pr, update}`), `chat_closed` (`{run_id, at,
  reason}`), `worker_message` (`WorkerMessageView`) and `worker_reply` (`{run_id, text, at}`)
  are appended to `EventFrame`. `GET /api/floor/runs/{run_id}/stream` declares them in its
  yield type.
- **The run stream's lifecycle changes (found by the review).** `tail_run_events` sends
  `run_end` and stops at every `TERMINAL_STREAM_STATES` state, `in_review` included, and the
  Floor closes its `EventSource` on `run_end` (`useRunEvents.ts`). A chat opens only after the
  run ships, so on today's stream no chat frame could ever arrive. The contract therefore says:
  - while `chat.state` is `open` or `closing`, the stream stays open past the run's terminal
    state, carrying the worker's activity and the chat frames;
  - `run_end` comes only after `chat_closed`;
  - each chat frame is a `codaf.events` row, so its SSE id is `<event_id>`, resumable with
    `Last-Event-ID`.

  The `be-` PR sends the frames and changes when `run_end` fires. One stream rather than a
  separate chat stream: the open chat's activity (the worker editing again) belongs in the
  same feed. An old page keeps listening until the chat closes and ignores the frames it does
  not know.

## Choices to know before building on it
- **How routes declared ahead of their behaviour answer.** No earlier contract PR added a
  route without its first composition (#198 composed its six routes from existing data), so
  these routes are not stubs that fake success. Each returns 404 for a run that is not the
  owner's and 409 for one that is ("This run has no open chat.", "Messages to the worker
  aren't available yet."). This matches the views, which say `chat: null`. The `be-` PR
  replaces the handler bodies; bodies are not contract.
- **Nulls until the backend fills them:** `RunView.chat`, `RunView.updates`,
  `ReusableSandboxView.active_runs` and `capacity` (AGENTS.md rule 11: never invent a value).
  `capacity` is not filled with today's 1: it would change meaning when sharing lands.
- **New frames must go at the end of the union.** Pydantic keeps the declared order. A frame
  inserted in the middle would move the existing members, and the check would report it as
  breaking.
- **`schema.ts` stays stale in this PR.** `frontend/**` is the fe lane's. Running
  `npm run api:gen` against this contract and building gives TS2739 errors in three fakes only
  (`runView.fake.ts`, `views.fake.ts`, `sandboxes.fake.ts`). They lack `chat`, `updates`,
  `active_runs` and `capacity`, which the `fe-` follow-up sets to null. Until then,
  `schema.test.ts` tolerates the moved contract, as it did for #242, #246 and #257.

## The compat rule this needed
Before #312 a new frame was breaking: the events root `oneOf` (and the run stream's
`contentSchema.anyOf`) grew, and lists of different lengths counted as "changed". Now one case
is additive. It must be a frame position (`_frames`): the events schema's root, or anywhere
under a `text/event-stream` media type. The old list must be an exact prefix of the new one.
Every member, old and new, must be a bare `{"$ref": ...}` (`_appended_refs`).
- **Why it is safe there.** A live frame reaches only the `EventSource` listeners of its
  `event` name, and the Floor listens for `run_event` and `run_end` only (`useRunEvents.ts`),
  so an old page never sees a new frame.
- **Not elsewhere (narrowed after review).** In an ordinary response field, the same append
  would hand an old frontend a member it has no type for, so it stays breaking there.
- **Everything else is breaking too:** a member inserted, removed or reordered, and a union
  holding a type or `null`.
- **Tests.** The fixtures in `tests/fixtures/contract-compat/` cover one stream that gains a
  frame at its end and three cases that stay breaking: a frame put first, a `null` member
  appended, and a field outside any stream. The events root has its own test.
