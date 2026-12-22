# Message the worker, backend (#314)

The backend for the "Message the worker" bubble (design
`docs/superpowers/specs/2026-12-22-open-chat-shared-sandbox-design.md`, goal 6; contract #312).
It follows the #311 spike: Omnigent takes a message (202, queued while busy, delivered once), but it
cannot say "delivered" or give the reply here, so both come from the run's Claude transcript in the
Sandbox.

## The pieces
- **Route** `POST /api/runs/{run_id}/messages` (`api/run_chat.py`). The flow:
  1. The run must be the owner's (404).
  2. An `Idempotency-Key` that already sent a message returns that message and posts nothing (422
     if the text differs).
  3. DB gating gives 409 with the reason.
  4. The audit row is written first (`accepted` NULL).
  5. A fresh `GET /v1/sessions/<id>`, then the post, both outside the DB connection.
  6. The answer is recorded, with a `worker_message` event (source `human`).

  A post that fails is a recorded `failed` message with the reason (HTTP 200), not a 409. That
  covers a 403 on the sign-in, the runner offline, `blocked_on` set, and a working run between turns.
  - **Outcome unknown.** When Omni does not answer the post itself (a timeout or a 5xx),
    `accepted` stays NULL and the reason says to wait. The transcript can still mark it delivered.
  - **Nothing sent.** Every other failure sets `accepted` FALSE.
  - **Length.** The posted text, prefix included, must fit Omnigent's 8,000-character paste cap,
    or the route answers 422.
- **The session** is only ever the one this install recorded for the run's newest attempt
  (`sandbox_attempts.omni_session_id`). Both ids are checked with `fullmatch`
  (`OmniSessions._session_call`: nothing is sent otherwise). For a chat, the attempt must be the
  chat's own, and no other run's attempt may hold the same session id (an index in migration 194
  keeps that check cheap). The status read must name the run's own host.
- **`codaf.worker_messages`** (migration 194, in the open-chat block after 193). One row per message:
  `sent_by`, run, `text`, `sent_at`, `state` (`sent|delivered|failed`), `reason`, `accepted`,
  `delivered_at`, the session, and the key. `ON DELETE CASCADE` from runs. No token.
- **`MessageWatcher`** (`worker/messaging.py`, ticked by the worker after `ChatKeeper`). Every
  15 s for each live omni run it does two things:
  - It reads the session's status, which feeds `ChatView.message_blocked_reason`. That reach is
    in memory and goes stale after 2 min. It is fine to lose it on a restart.
  - While a message waits, or its reply may still change, it reads the transcript. That means the
    newest message is under 30 min old, the run is still on its first task, or the chat's
    `worker_busy` is set.

  The transcript read sets these:
  - `delivered`;
  - `failed`, "not picked up after 10 minutes". This happens whether or not the transcript could be
    read, and the message is still promoted to delivered if it shows up within the hour;
  - a `worker_reply` event when the reply changed.

  A run whose worker is gone (stopped, chat closed, headless, unknown session) fails every waiting
  message, however old, with "The worker stopped before PartyFact saw the message arrive." It never
  reads the Sandbox then. Writes are single fenced statements, because the worker's pool connection is shared
  by concurrent tasks.

## The transcript read (`TRANSCRIPT_PY`)
- **How it runs.** `/usr/bin/python3 -I -S -c <script> pf-messages <projects root> <repo> (id,
  sent epoch, posted text)…`, exec'd as the Sandbox user. The run's Sandbox is checked RUNNING first,
  because an exec starts a stopped one.
- **Verified live on 9cefok (2026-12-22, `pf-spike-314-*`, deleted).** Python 3.12.3. With `-I -S`,
  `sys.path[0]` is the stdlib zip, so nothing from the cwd or the home is imported. A 148 KB argv
  (20 messages of about 8000 characters) went through the SDK exec in 0.26 s.
- **What it reads.** The newest 4 `*.jsonl` files (a relaunched runner starts another), each
  file's last 4 MiB, through `lstat` and `O_NOFOLLOW`. The project dir is `claude_project_dir` of
  the repo's realpath, computed inside the Sandbox.
- **Prompts** are `user` records (string content or text blocks, not `isMeta`, not tool results)
  and `queued_command` attachments with `commandMode: "prompt"`. The match is on whitespace-folded
  text, either equal or (16+ characters) contained.
- **Order.** Messages are matched in the order they were sent, each to a prompt recorded no earlier
  than 30 s before it was sent. Each prompt answers one message, so two "yes" messages need two
  prompts.
- **The reply** is the last assistant text (2000 characters in the Sandbox). The app then drops
  control characters, folds whitespace and clips it to 240 (`…`). Its time is kept unless it is more
  than 5 min in the future. Dedupe is on (text, time), so a clamped time must not change every read.

## Choices to know
- **Messages that Claude would read as a command go as plain text.** Claude's interactive input reads
  a first `/`, `!` or `#` as a slash command, bash mode or a memory note, which could bypass the
  guardrails or clear the conversation. Such a message is posted as `Message from the owner: <text>`
  (`posted_text`). The row keeps the owner's text, and matching uses the posted text.
- **A working run takes messages only while its turn runs.** Omnigent's status must be `running`
  or `waiting`. `launching` does not count, although the wrapper counts it as busy: before the task
  is posted, a message would become the worker's first prompt.
- **A session with `blocked_on` takes no message.** It is parked on a terminal prompt, and a pasted
  message would answer that prompt without the owner seeing it.
  During `publishing` the bubble is disabled until the chat opens.
- **Runner offline disables the bubble.** The spike found the next message relaunches the runner,
  but with a fresh conversation, and `chat_loop` ends the chat on two offline reads anyway.
- **Untrusted.** The `worker_reply` event carries `"untrusted": true` for Path A readers. The reply
  is never sent to a model, the Gate or a route as an instruction. A forged "delivered" (the
  transcript is agent-writable) only misleads about the worker's own input.

## Limits (accepted)
- **The contract's wording of `failed`.** `WorkerMessageView.state` says `failed` means "it never
  reached the session". Here `failed` also covers "Omni took it but the worker didn't pick it up",
  "the worker stopped first" and "Omni didn't answer", and such a message can still turn delivered.
  The reason always says which. Fixing the description is a `contract-` change.
- **The latest reply can be mid-turn narration.** It is the last assistant text, so during a turn
  it can read "Let me look at…". Its `at` is when that text was written, not when the turn ended.
- A message sent in the last ~15 s before a chat closes can read as failed ("stopped before
  PartyFact saw it arrive") although it arrived.
- A short message (under 16 characters) that only arrives wrapped by Omnigent would not match, and
  would read as not picked up. No wrapping was seen in #311.
- **Not live end to end.** The route, the Omni post and the transcript read were not run against a
  real Omni session. The mechanics are #311's live findings, and the exec path above is
  live-verified. Still to check live: that a long or multi-line message lands in the transcript as
  one prompt with its full text (Claude collapses large pastes in its input). If not, such messages
  read as not picked up.
